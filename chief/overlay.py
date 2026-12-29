"""CHIEF 4.0 Phase 6 — Click-Through Win32 Desktop Annotation Overlay (Teach / Do / Confirm Modes).

Implements §10 & A10:
- Visualizes grounded UI targets directly on screen using crisp non-destructive primitives:
    - `box`: corner-bracket UIA bounding box highlight
    - `circle`: pulsing target reticle around click/focus center
    - `arrow`: directional vector arrow guiding the user from step K to step K+1
    - `badge`: numbered step pill (`1`, `2`, ...) with secret-redacted caption
- Three explicit overlay modes:
    - `teach`: Guided non-mutating visual walkthrough (`A10` — shows where to click/act without taking control)
    - `do`: Live pointer-target highlight while `InputBroker` owns actuation
    - `confirm`: Amber `[CONFIRM REQUIRED]` target callout while awaiting parameter-bound approval
- Win32 click-through window helper applies `WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE`
  plus `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` so clicks pass straight through, focus is never stolen,
  and Chief's own screenshots never capture overlay ink.
"""

from __future__ import annotations

import ctypes
import math
import os
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageDraw

from .storage import redact_secrets

if TYPE_CHECKING:
    from .perception import PerceptionService
    from .planner import TaskGraph
    from .session import SessionManager

# Win32 extended window styles for click-through, non-activating, capture-excluded overlay
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

CLICK_THROUGH_EXSTYLE: int = (
    WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
)

MODE_COLORS: dict[str, str] = {
    "do": "#ff2a1f",       # Ultron Crimson
    "teach": "#3ee6ff",    # Arc Cyan
    "confirm": "#ffc247",  # Warning Amber
}


def _hex_to_rgba(hex_color: str, alpha: int = 235) -> tuple[int, int, int, int]:
    s = str(hex_color or "#ff2a1f").strip().lstrip("#")
    if len(s) != 6:
        return (255, 42, 31, alpha)
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), alpha)
    except ValueError:
        return (255, 42, 31, alpha)


@dataclass(frozen=True)
class OverlayShape:
    kind: str  # "box" | "circle" | "arrow" | "badge"
    bounds: tuple[int, int, int, int]  # (x1, y1, x2, y2); for arrow: (from_x, from_y, to_x, to_y)
    label: str = ""
    step_number: int = 0
    mode: str = "teach"  # "teach" | "do" | "confirm"
    color: str = ""
    created_at: float = field(default_factory=time.monotonic)
    ttl_s: float = 8.0

    def is_expired(self, now: float | None = None) -> bool:
        if self.ttl_s <= 0:
            return False
        ts = time.monotonic() if now is None else float(now)
        return (ts - self.created_at) > self.ttl_s

    @property
    def resolved_color(self) -> str:
        return self.color or MODE_COLORS.get(self.mode, "#3ee6ff")

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "bounds": list(self.bounds),
            "label": redact_secrets(self.label)[:120],
            "step_number": self.step_number,
            "mode": self.mode,
            "color": self.resolved_color,
        }


def apply_win32_click_through(hwnd: int) -> bool:
    """Apply click-through, non-activating, capture-excluded Win32 styles to `hwnd`."""
    if os.name != "nt" or not hwnd:
        return False
    try:
        u32 = ctypes.windll.user32
        get_long = getattr(u32, "GetWindowLongPtrW", u32.GetWindowLongW)
        set_long = getattr(u32, "SetWindowLongPtrW", u32.SetWindowLongW)
        cur = int(get_long(int(hwnd), GWL_EXSTYLE))
        set_long(int(hwnd), GWL_EXSTYLE, cur | CLICK_THROUGH_EXSTYLE)
        u32.SetWindowDisplayAffinity(int(hwnd), WDA_EXCLUDEFROMCAPTURE)
        return True
    except Exception:
        return False


def render_overlay_frame(
    shapes: list[OverlayShape],
    size: tuple[int, int] = (1920, 1080),
) -> Image.Image:
    """Render active `OverlayShape` primitives onto a transparent RGBA canvas."""
    w = max(64, int(size[0]))
    h = max(64, int(size[1]))
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    if not shapes:
        return canvas

    draw = ImageDraw.Draw(canvas)
    for sh in shapes:
        col = _hex_to_rgba(sh.resolved_color, 235)
        glow = _hex_to_rgba(sh.resolved_color, 75)
        x1, y1, x2, y2 = (int(v) for v in sh.bounds)
        clean_lbl = redact_secrets(sh.label).strip()[:72]

        if sh.kind == "box":
            bx1, bx2 = sorted((x1, x2))
            by1, by2 = sorted((y1, y2))
            draw.rectangle((bx1 - 2, by1 - 2, bx2 + 2, by2 + 2), outline=glow, width=4)
            draw.rectangle((bx1, by1, bx2, by2), outline=col, width=2)
            # Corner brackets
            arm = min(14, max(5, (bx2 - bx1) // 4, (by2 - by1) // 4))
            for cx, cy, dx, dy in ((bx1, by1, 1, 1), (bx2, by1, -1, 1), (bx1, by2, 1, -1), (bx2, by2, -1, -1)):
                draw.line((cx, cy, cx + dx * arm, cy), fill=col, width=3)
                draw.line((cx, cy, cx, cy + dy * arm), fill=col, width=3)

        elif sh.kind == "highlight":
            bx1, bx2 = sorted((x1, x2))
            by1, by2 = sorted((y1, y2))
            fill_rgba = _hex_to_rgba(sh.resolved_color, 46)
            draw.rounded_rectangle((bx1, by1, bx2, by2), radius=8, fill=fill_rgba, outline=col, width=2)

        elif sh.kind == "circle":
            cx = (x1 + x2) // 2
            cy = (y1 + y2) // 2
            rad = max(16, min(72, max(abs(x2 - x1), abs(y2 - y1)) // 2 or 26))
            draw.ellipse((cx - rad - 4, cy - rad - 4, cx + rad + 4, cy + rad + 4), outline=glow, width=5)
            draw.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), outline=col, width=3)
            draw.ellipse((cx - 4, cy - 4, cx + 4, cy + 4), fill=col)

        elif sh.kind == "arrow":
            draw.line((x1, y1, x2, y2), fill=glow, width=6)
            draw.line((x1, y1, x2, y2), fill=col, width=3)
            ang = math.atan2(y2 - y1, x2 - x1)
            head_len = 15.0
            wing = 0.48
            lx = int(round(x2 - head_len * math.cos(ang - wing)))
            ly = int(round(y2 - head_len * math.sin(ang - wing)))
            rx = int(round(x2 - head_len * math.cos(ang + wing)))
            ry = int(round(y2 - head_len * math.sin(ang + wing)))
            draw.polygon([(x2, y2), (lx, ly), (rx, ry)], fill=col)

        if sh.kind == "badge" or sh.step_number > 0 or clean_lbl:
            bx = min(max(8, x1), w - 210)
            by = max(8, y1 - 30 if sh.kind in ("box", "circle") else y1)
            tag = f"{sh.step_number}. {clean_lbl}".strip(". ") if sh.step_number > 0 else clean_lbl
            if tag:
                pill_w = min(w - bx - 6, max(36, len(tag) * 7 + 18))
                draw.rounded_rectangle((bx, by, bx + pill_w, by + 24), radius=7, fill=(14, 4, 6, 224), outline=col, width=2)
                draw.text((bx + 8, by + 5), tag, fill=(255, 238, 234, 255))

    return canvas


class DesktopOverlayManager:
    """Thread-safe controller for Teach / Do / Confirm screen annotations synced with `EventBus`."""

    def __init__(self, session_mgr: SessionManager) -> None:
        self.session_mgr = session_mgr
        self._lock = threading.Lock()
        self._shapes: list[OverlayShape] = []
        self._mode: str = "do"
        self.enabled: bool = True

        bus = self.session_mgr.bus
        bus.subscribe("pointer_ownership", self._on_pointer_ownership)
        bus.subscribe("approval_required", self._on_approval_required)
        bus.subscribe("approval_resolved", lambda _t, _d: self.clear(mode_filter="confirm"))
        bus.subscribe("emergency_stop", lambda _t, _d: self.clear())
        bus.subscribe("user_takeover", lambda _t, _d: self.clear())

    def _purge_expired_locked(self, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else float(now)
        self._shapes = [s for s in self._shapes if not s.is_expired(ts)]

    def set_shapes(self, shapes: list[OverlayShape], *, mode: str = "teach") -> None:
        with self._lock:
            self._mode = mode
            self._shapes = list(shapes) if self.enabled else []
        self._publish()

    def add_shape(self, shape: OverlayShape) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._purge_expired_locked()
            self._shapes.append(shape)
            del self._shapes[:-32]
        self._publish()

    def clear(self, *, mode_filter: str = "") -> None:
        with self._lock:
            if mode_filter:
                self._shapes = [s for s in self._shapes if s.mode != mode_filter]
            else:
                self._shapes.clear()
        self._publish()

    def active_shapes(self, *, now: float | None = None) -> list[OverlayShape]:
        with self._lock:
            self._purge_expired_locked(now)
            return list(self._shapes)

    def snapshot(self, *, now: float | None = None) -> dict[str, Any]:
        items = self.active_shapes(now=now)
        return {
            "enabled": self.enabled,
            "mode": self._mode,
            "count": len(items),
            "shapes": [s.to_public_dict() for s in items],
        }

    def render_image(self, size: tuple[int, int] = (1920, 1080), *, now: float | None = None) -> Image.Image:
        return render_overlay_frame(self.active_shapes(now=now), size=size)

    def build_teach_walkthrough(
        self,
        graph: TaskGraph,
        perception: PerceptionService,
        *,
        screen_size: tuple[int, int] = (1920, 1080),
        ttl_s: float = 20.0,
    ) -> list[OverlayShape]:
        """Ground a `TaskGraph` and populate a non-mutating visual step-by-step Teach Mode walkthrough (A10)."""
        sw, sh = max(100, int(screen_size[0])), max(100, int(screen_size[1]))
        shapes: list[OverlayShape] = []
        centers: list[tuple[int, int]] = []

        _UI_GROUNDED_TOOLS = frozenset({"click_element", "invoke_uia", "set_value", "toggle_uia", "select_uia_item"})
        for idx, node in enumerate(graph.nodes, start=1):
            p = node.parameters or {}
            q_name = str(p.get("target") or p.get("name") or "")
            aid = str(p.get("automation_id") or "")
            role = str(p.get("role") or "")
            tref = None
            if node.tool_name in _UI_GROUNDED_TOOLS and (aid or q_name):
                tref = perception.ground_target(q_name, role=role, automation_id=aid)

            if tref is not None and tref.bounding_box != (0, 0, 0, 0):
                bounds = tref.bounding_box
                center = tref.center
                shapes.append(
                    OverlayShape(
                        kind="box",
                        bounds=bounds,
                        label=node.description,
                        step_number=idx,
                        mode="teach",
                        ttl_s=ttl_s,
                    )
                )
            else:
                nx = float(p.get("x", 180 + (idx - 1) * 180))
                ny = float(p.get("y", 260 + ((idx - 1) % 3) * 140))
                cx = int(nx / 1000.0 * (sw - 1)) if nx <= 1000 and "x" in p else min(sw - 80, max(80, int(nx)))
                cy = int(ny / 1000.0 * (sh - 1)) if ny <= 1000 and "y" in p else min(sh - 80, max(80, int(ny)))
                center = (cx, cy)
                shapes.append(
                    OverlayShape(
                        kind="circle",
                        bounds=(cx - 28, cy - 28, cx + 28, cy + 28),
                        label=node.description,
                        step_number=idx,
                        mode="teach",
                        ttl_s=ttl_s,
                    )
                )

            if centers:
                px, py = centers[-1]
                if math.hypot(center[0] - px, center[1] - py) >= 36:
                    shapes.append(
                        OverlayShape(
                            kind="arrow",
                            bounds=(px, py, center[0], center[1]),
                            mode="teach",
                            ttl_s=ttl_s,
                        )
                    )
            centers.append(center)

        self.set_shapes(shapes, mode="teach")
        return shapes

    def explain_control_before_acting(self, label: str, bounds: tuple[int, int, int, int], *, reason: str = "") -> OverlayShape:
        """Highlight and emit a guided explanation bubble before interacting with a control (Phase 6)."""
        caption = f"{label}: {reason}".strip(": ") if reason else label
        sh = OverlayShape(kind="highlight", bounds=bounds, label=caption, mode="teach", ttl_s=4.5)
        self.add_shape(sh)
        self.session_mgr.bus.publish("guided_explanation", {"label": redact_secrets(label)[:80], "reason": redact_secrets(reason)[:160], "bounds": list(bounds)})
        return sh

    def _on_pointer_ownership(self, _topic: str, data: dict[str, Any]) -> None:
        if not self.enabled:
            return
        if data.get("owns_pointer") and data.get("target"):
            tx, ty = int(data["target"][0]), int(data["target"][1])
            self.set_shapes(
                [
                    OverlayShape(
                        kind="circle",
                        bounds=(tx - 24, ty - 24, tx + 24, ty + 24),
                        label="Chief Pointer",
                        mode="do",
                        ttl_s=2.5,
                    )
                ],
                mode="do",
            )
        else:
            self.clear(mode_filter="do")

    def _on_approval_required(self, _topic: str, data: dict[str, Any]) -> None:
        if not self.enabled:
            return
        op = str(data.get("operation") or "action")
        dest = str(data.get("destination") or data.get("target_app") or "")
        self.add_shape(
            OverlayShape(
                kind="badge",
                bounds=(48, 48, 360, 82),
                label=f"CONFIRM REQUIRED: {op} {dest}".strip(),
                mode="confirm",
                ttl_s=60.0,
            )
        )

    def _publish(self) -> None:
        self.session_mgr.bus.publish("overlay_updated", self.snapshot())

    def set_interaction_mode(self, mode: str) -> str:
        """Switch explicitly between `do_it_for_me`, `teach_me`, and `watch_with_me`."""
        allowed = {"do_it_for_me": "do", "teach_me": "teach", "watch_with_me": "watch", "do": "do", "teach": "teach", "watch": "watch"}
        norm = allowed.get(str(mode or "do_it_for_me").strip().lower(), "do")
        self.active_mode = norm
        self.session_mgr.bus.publish("overlay_mode_changed", {"mode": norm})
        return norm

    def watch_and_suggest(self, observation: str, suggestion: str, bounds: tuple[int, int, int, int] = (48, 48, 460, 108)) -> OverlayShape:
        """Non-controlling `WATCH WITH ME` guidance card without taking mouse/keyboard control."""
        self.active_mode = "watch"
        sh = OverlayShape(
            kind="badge",
            bounds=bounds,
            label=f"WATCH: {observation} — {suggestion}".strip()[:140],
            mode="watch",
            ttl_s=8.0,
        )
        self.add_shape(sh)
        return sh

    def draw_text_note(self, text: str, bounds: tuple[int, int, int, int], *, mode: str = "teach") -> OverlayShape:
        sh = OverlayShape(kind="badge", bounds=bounds, label=redact_secrets(text)[:140], mode=mode, ttl_s=10.0)
        self.add_shape(sh)
        return sh
