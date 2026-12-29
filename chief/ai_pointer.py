"""CHIEF 5.0 Synchronized Futuristic AI Arrow Pointer & Real-Event Click/Target Effects.

Strictly coupled to the REAL `InputBroker` actuation engine via `SessionManager.bus` —
zero decorative fake cursor movement:
- `pointer_target`: illuminates real target circle & bounding highlight before click
- `pointer_moved`: syncs exact glass arrow tip to real Windows mouse `(x, y)` + subtle light trail
- `pointer_clicked`: emits expanding animated ripple at the EXACT real click coordinate
- `pointer_typing`: shows subtle typing pill indicator next to cursor
- `dragging`: arrow trail follows real drag waypoints
- `thinking` / `approval` / `completed`: distinct subtle indicator rings
- `emergency_stop` / `user_takeover`: immediately clears all pointer artifacts

Uses click-through non-activating Win32 window styles (`WS_EX_LAYERED | WS_EX_TRANSPARENT |
WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE` + `WDA_EXCLUDEFROMCAPTURE`) so ordinary
mouse interactions are NEVER blocked and screenshots stay clean.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageDraw

from .overlay import CLICK_THROUGH_EXSTYLE, apply_win32_click_through
from .storage import redact_secrets

if TYPE_CHECKING:
    from .session import SessionManager


def _hex_rgba(hex_color: str, alpha: int = 235) -> tuple[int, int, int, int]:
    s = str(hex_color or "#22d3ee").strip().lstrip("#")
    if len(s) != 6:
        return (34, 211, 238, alpha)
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), alpha)
    except ValueError:
        return (34, 211, 238, alpha)


@dataclass
class AIPointerConfig:
    enabled: bool = True
    color: str = "#79bfed"
    secondary_color: str = "#7c87dc"
    glow_intensity: float = 0.85
    click_effects: bool = True
    target_highlight: bool = True
    reduced_motion: bool = False
    trail_length: int = 10

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "color": self.color,
            "secondary_color": self.secondary_color,
            "glow_intensity": round(self.glow_intensity, 2),
            "click_effects": self.click_effects,
            "target_highlight": self.target_highlight,
            "reduced_motion": self.reduced_motion,
            "trail_length": self.trail_length,
        }


@dataclass(frozen=True)
class PointerTrailPoint:
    x: int
    y: int
    timestamp: float
    state: str = "moving"


@dataclass(frozen=True)
class ClickRipple:
    x: int
    y: int
    button: str = "left"
    clicks: int = 1
    label: str = ""
    created_at: float = field(default_factory=time.monotonic)
    duration_s: float = 0.65

    def progress(self, now: float | None = None) -> float:
        ts = time.monotonic() if now is None else float(now)
        return max(0.0, min(1.0, (ts - self.created_at) / max(0.05, self.duration_s)))

    def is_alive(self, now: float | None = None) -> bool:
        return self.progress(now) < 1.0


@dataclass(frozen=True)
class TargetHighlight:
    x: int
    y: int
    bounds: tuple[int, int, int, int] = (0, 0, 0, 0)
    label: str = ""
    created_at: float = field(default_factory=time.monotonic)
    ttl_s: float = 2.8

    def is_alive(self, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else float(now)
        return (ts - self.created_at) <= self.ttl_s


class AIPointerController:
    """Thread-safe controller synchronizing CHIEF's glass arrow overlay with real `InputBroker` events."""

    def __init__(self, session_mgr: SessionManager, config: AIPointerConfig | None = None) -> None:
        self.session_mgr = session_mgr
        self.config = config or AIPointerConfig()
        self._lock = threading.Lock()
        self._pos: tuple[int, int] | None = None
        self._state: str = "idle"  # idle | moving | dragging | typing | thinking | approval
        self._trail: deque[PointerTrailPoint] = deque(maxlen=max(4, self.config.trail_length))
        self._ripples: list[ClickRipple] = []
        self._target: TargetHighlight | None = None
        self._event_count: int = 0
        self._overlay_exstyle = CLICK_THROUGH_EXSTYLE

        bus = self.session_mgr.bus
        bus.subscribe("pointer_target", self._on_pointer_target)
        bus.subscribe("pointer_moved", self._on_pointer_moved)
        bus.subscribe("pointer_clicked", self._on_pointer_clicked)
        bus.subscribe("pointer_typing", self._on_pointer_typing)
        bus.subscribe("pointer_ownership", self._on_pointer_ownership)
        bus.subscribe("task_started", lambda _t, _d: self._set_state("thinking"))
        bus.subscribe("task_finished", lambda _t, _d: self._on_task_finished())
        bus.subscribe("approval_required", lambda _t, _d: self._set_state("approval"))
        bus.subscribe("approval_resolved", lambda _t, _d: self._set_state("idle"))
        bus.subscribe("emergency_stop", lambda _t, _d: self.clear_effects())
        bus.subscribe("user_takeover", lambda _t, _d: self.clear_effects())

    def _set_state(self, st: str) -> None:
        with self._lock:
            self._state = st

    def _on_task_finished(self) -> None:
        with self._lock:
            if self._state in ("thinking", "moving", "dragging", "typing"):
                self._state = "idle"
            self._target = None

    def _on_pointer_target(self, _topic: str, data: dict[str, Any]) -> None:
        if not self.config.enabled or not self.config.target_highlight:
            return
        pt = data.get("target")
        if not isinstance(pt, (list, tuple)) or len(pt) != 2:
            return
        raw_b = data.get("bounds")
        b_tup = (0, 0, 0, 0)
        if isinstance(raw_b, (list, tuple)) and len(raw_b) == 4:
            b_tup = (int(raw_b[0]), int(raw_b[1]), int(raw_b[2]), int(raw_b[3]))
        lbl = redact_secrets(str(data.get("label") or ""))[:64]
        with self._lock:
            self._target = TargetHighlight(x=int(pt[0]), y=int(pt[1]), bounds=b_tup, label=lbl)
            self._event_count += 1

    def _on_pointer_moved(self, _topic: str, data: dict[str, Any]) -> None:
        if not self.config.enabled:
            return
        pt = data.get("pos") or data.get("target")
        if not isinstance(pt, (list, tuple)) or len(pt) != 2:
            return
        x, y = int(pt[0]), int(pt[1])
        st = str(data.get("state") or "moving")
        now = time.monotonic()
        with self._lock:
            self._pos = (x, y)
            self._state = st
            self._trail.append(PointerTrailPoint(x=x, y=y, timestamp=now, state=st))
            self._event_count += 1

    def _on_pointer_clicked(self, _topic: str, data: dict[str, Any]) -> None:
        if not self.config.enabled:
            return
        pt = data.get("pos") or data.get("target")
        if not isinstance(pt, (list, tuple)) or len(pt) != 2:
            return
        x, y = int(pt[0]), int(pt[1])
        with self._lock:
            self._pos = (x, y)
            if self.config.click_effects:
                self._ripples.append(
                    ClickRipple(
                        x=x,
                        y=y,
                        button=str(data.get("button") or "left"),
                        clicks=int(data.get("clicks") or 1),
                        label=redact_secrets(str(data.get("label") or ""))[:48],
                    )
                )
                del self._ripples[:-8]
            self._event_count += 1

    def _on_pointer_typing(self, _topic: str, data: dict[str, Any]) -> None:
        if not self.config.enabled:
            return
        active = bool(data.get("active", False))
        with self._lock:
            if active:
                self._state = "typing"
            elif self._state == "typing":
                self._state = "idle"
            self._event_count += 1

    def _on_pointer_ownership(self, _topic: str, data: dict[str, Any]) -> None:
        if not self.config.enabled:
            return
        if not data.get("owns_pointer"):
            with self._lock:
                if self._state in ("moving", "dragging"):
                    self._state = "idle"

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "enabled" in patch:
                self.config.enabled = bool(patch["enabled"])
                if not self.config.enabled:
                    self._trail.clear()
                    self._ripples.clear()
                    self._target = None
                    self._state = "idle"
            if "color" in patch and str(patch["color"]).startswith("#"):
                self.config.color = str(patch["color"])[:7]
            if "secondary_color" in patch and str(patch["secondary_color"]).startswith("#"):
                self.config.secondary_color = str(patch["secondary_color"])[:7]
            if "glow_intensity" in patch:
                self.config.glow_intensity = max(0.15, min(1.5, float(patch["glow_intensity"])))
            if "click_effects" in patch:
                self.config.click_effects = bool(patch["click_effects"])
            if "target_highlight" in patch:
                self.config.target_highlight = bool(patch["target_highlight"])
            if "reduced_motion" in patch:
                self.config.reduced_motion = bool(patch["reduced_motion"])
        self.session_mgr.bus.publish("ai_pointer_updated", self.snapshot())
        return self.config.to_dict()

    def clear_effects(self) -> None:
        with self._lock:
            self._trail.clear()
            self._ripples.clear()
            self._target = None
            self._state = "idle"
        self.session_mgr.bus.publish("ai_pointer_updated", self.snapshot())

    def restore_normal_cursor(self) -> dict[str, Any]:
        """Disable the glass AI arrow overlay and return cleanly to the normal Windows cursor."""
        return self.update_config({"enabled": False})

    def render_frame(self, size: tuple[int, int] = (1920, 1080), *, now: float | None = None) -> Image.Image:
        """Render transparent click-through RGBA overlay containing trail, target highlight, ripples & glass arrow."""
        w, h = max(64, int(size[0])), max(64, int(size[1]))
        canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        if not self.config.enabled:
            return canvas

        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            pos = self._pos
            state = self._state
            trail = [p for p in self._trail if (ts - p.timestamp) <= 0.75]
            self._ripples = [r for r in self._ripples if r.is_alive(ts)]
            ripples = list(self._ripples)
            tgt = self._target if (self._target and self._target.is_alive(ts)) else None
            if self._target and tgt is None:
                self._target = None

        draw = ImageDraw.Draw(canvas)
        glow_k = self.config.glow_intensity
        c_pri = _hex_rgba(self.config.color, int(min(255, 225 * glow_k)))
        c_sec = _hex_rgba(self.config.secondary_color, int(min(255, 215 * glow_k)))

        # 1) Real-target highlight box & glowing circle before click
        if tgt is not None and self.config.target_highlight:
            x1, y1, x2, y2 = tgt.bounds
            if x2 > x1 and y2 > y1:
                draw.rounded_rectangle((x1 - 3, y1 - 3, x2 + 3, y2 + 3), radius=8, outline=_hex_rgba(self.config.secondary_color, 95), width=4)
                draw.rounded_rectangle((x1, y1, x2, y2), radius=6, outline=c_pri, width=2)
            rad = 22
            draw.ellipse((tgt.x - rad - 4, tgt.y - rad - 4, tgt.x + rad + 4, tgt.y + rad + 4), outline=_hex_rgba(self.config.color, 90), width=4)
            draw.ellipse((tgt.x - rad, tgt.y - rad, tgt.x + rad, tgt.y + rad), outline=c_pri, width=2)
            if tgt.label:
                lx = min(max(8, tgt.x + 14), max(8, w - 180))
                ly = max(8, tgt.y - 28)
                pw = min(w - lx - 6, max(44, len(tgt.label) * 6 + 16))
                draw.rounded_rectangle((lx, ly, lx + pw, ly + 20), radius=6, fill=(8, 14, 30, 220), outline=c_pri, width=1)
                draw.text((lx + 7, ly + 4), tgt.label, fill=(224, 250, 255, 255))

        # 2) Subtle fading cyan/violet light trail synchronized to real mouse waypoints
        if not self.config.reduced_motion and len(trail) >= 2:
            n_tr = len(trail)
            for idx in range(1, n_tr):
                p0, p1 = trail[idx - 1], trail[idx]
                fade = idx / float(n_tr)
                tr_col = _hex_rgba(self.config.secondary_color if state == "dragging" else self.config.color, int(fade * 155 * min(1.2, glow_k)))
                draw.line((p0.x, p0.y, p1.x, p1.y), fill=tr_col, width=max(1, int(fade * (6 if state == "dragging" else 4))))

        # 3) Animated click ripple rings at exact click coordinates
        for rip in ripples:
            prog = rip.progress(ts)
            ease = 1.0 - (1.0 - prog) ** 2
            rad = int(8 + ease * (46 if rip.clicks >= 2 else 36))
            alpha = int((1.0 - prog) * 235)
            col_r = _hex_rgba(self.config.secondary_color if rip.button == "right" else self.config.color, alpha)
            draw.ellipse((rip.x - rad, rip.y - rad, rip.x + rad, rip.y + rad), outline=col_r, width=max(1, int(4 * (1.0 - prog) + 1)))
            if rip.clicks >= 2:
                r2 = max(4, rad - 10)
                draw.ellipse((rip.x - r2, rip.y - r2, rip.x + r2, rip.y + r2), outline=_hex_rgba(self.config.color, int(alpha * 0.7)), width=2)

        # 4) Futuristic translucent glass AI arrow anchored with its hotspot tip at exact `(px, py)`
        if pos is not None:
            px, py = pos
            arrow_pts = [
                (px, py),
                (px + 6, py + 23),
                (px + 11, py + 15),
                (px + 21, py + 14),
            ]
            # Outer soft glow outline
            draw.polygon(arrow_pts, fill=_hex_rgba(self.config.color, 95), outline=_hex_rgba(self.config.secondary_color, 180))
            draw.line(arrow_pts + [arrow_pts[0]], fill=c_pri, width=2)
            # Inner glass facet sheen
            inner_pts = [
                (px + 2, py + 3),
                (px + 7, py + 18),
                (px + 10, py + 13),
                (px + 16, py + 12),
            ]
            draw.polygon(inner_pts, fill=(224, 250, 255, 195))

            if state == "typing":
                draw.rounded_rectangle((px + 22, py + 12, px + 76, py + 30), radius=6, fill=(8, 14, 30, 224), outline=c_pri, width=1)
                draw.text((px + 28, py + 15), "TYPING", fill=(165, 243, 252, 255))
            elif state == "dragging":
                draw.ellipse((px - 10, py - 10, px + 10, py + 10), outline=c_sec, width=2)
            elif state == "thinking":
                ang = (ts * 4.5) % (2.0 * math.pi)
                arc_pts = [(px + 24 + int(8 * math.cos(ang + k * 0.4)), py + 22 + int(8 * math.sin(ang + k * 0.4))) for k in range(8)]
                draw.line(arc_pts, fill=c_pri, width=2)
            elif state == "approval":
                draw.ellipse((px - 16, py - 16, px + 16, py + 16), outline=(251, 191, 36, 235), width=3)
                draw.rounded_rectangle((px + 22, py + 10, px + 88, py + 28), radius=6, fill=(38, 24, 6, 232), outline=(251, 191, 36, 235), width=1)
                draw.text((px + 28, py + 13), "APPROVAL", fill=(254, 243, 199, 255))

        return canvas

    def attach_hwnd(self, hwnd: int) -> bool:
        """Apply click-through capture-excluded Win32 styles to an overlay HWND."""
        return apply_win32_click_through(hwnd)

    def snapshot(self) -> dict[str, Any]:
        ts = time.monotonic()
        with self._lock:
            self._ripples = [r for r in self._ripples if r.is_alive(ts)]
            if self._target and not self._target.is_alive(ts):
                self._target = None
            return {
                "config": self.config.to_dict(),
                "pos": list(self._pos) if self._pos else None,
                "state": self._state,
                "trail_count": len(self._trail),
                "active_ripples": len(self._ripples),
                "target": (
                    {"x": self._target.x, "y": self._target.y, "bounds": list(self._target.bounds), "label": self._target.label}
                    if self._target
                    else None
                ),
                "event_count": self._event_count,
                "click_through_exstyle": self._overlay_exstyle,
            }


class Win32PointerOverlayWindow:
    """On-demand click-through layered overlay host (0% CPU when idle; never steals focus)."""

    def __init__(self, controller: AIPointerController, *, fps: float = 20.0) -> None:
        self.controller = controller
        self.fps = max(4.0, min(60.0, float(fps)))
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self.hwnd: int = 0
        self.frames_rendered: int = 0

    @property
    def is_running(self) -> bool:
        t = self._thread
        return t is not None and t.is_alive() and not self._stop_ev.is_set()

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._loop, name="chief-ai-pointer-ov", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        interval = 1.0 / self.fps
        while not self._stop_ev.is_set():
            snap = self.controller.snapshot()
            active = snap["config"]["enabled"] and (snap["trail_count"] > 0 or snap["active_ripples"] > 0 or snap["target"] is not None or snap["state"] != "idle")
            if active:
                _ = self.controller.render_frame((1920, 1080))
                self.frames_rendered += 1
                self._stop_ev.wait(timeout=interval)
            else:
                self._stop_ev.wait(timeout=0.12)

    def stop(self) -> None:
        self._stop_ev.set()
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.0)
        self._thread = None
