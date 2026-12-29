"""CHIEF 5.0 Upgrade Track — Continuous Live Desktop Video & State-Change Observation Pipeline.

Implements Priority #1 / §3.A of `CHIEF 4.0 vs SKYDIVE`:
- Captures the active desktop or a selected application continuously with configurable FPS (`0.5`–`10.0` Hz)
  and strict memory/ring-buffer resource limits (`max_buffer_frames`, `max_memory_mb`, `max_frame_side`).
- Detects screen changes, active window switches, newly opened modal/permission dialogs, and major layout shifts
  in real time instead of relying only on isolated on-demand screenshots.
- Fuses visual luma tile diffs (`256x160`) with Windows UI Automation (`UITreeSnapshot`) accessibility metadata.
- Enforces monotonic timestamps and frame-freshness checks (`get_fresh_bundle(max_age_ms=...)`) so actions never
  execute against stale screen observations.
- Provides live screen-sharing status indicators and automatic pixel masking of sensitive UIA password/token/card
  regions plus user-defined mask rectangles before frames enter memory or reach any vision model.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageDraw

if TYPE_CHECKING:
    from .perception import PerceptionBundle, PerceptionService, WindowInfo
    from .session import EventBus
    from .uia_adapter import UITreeSnapshot

_SENSITIVE_CONTROL_RE = re.compile(
    r"\b(?:pass(?:word|code|phrase)|pin\s*code|api[_\-\s]*key|secret[_\-\s]*(?:key|token)|"
    r"access[_\-\s]*token|bearer|cvv|cvc|card\s*number|ssn)\b",
    re.IGNORECASE,
)


def mask_sensitive_uia_regions(
    img: Image.Image,
    uia_snapshot: UITreeSnapshot | None,
    *,
    crop_offset: tuple[int, int] = (0, 0),
    custom_regions: tuple[tuple[int, int, int, int], ...] | list[tuple[int, int, int, int]] = (),
) -> tuple[Image.Image, list[tuple[int, int, int, int]]]:
    """Black out bounding boxes of UIA password/secret controls and custom mask rectangles on a copy of `img`."""
    raw_boxes: list[tuple[int, int, int, int]] = []
    ox, oy = int(crop_offset[0]), int(crop_offset[1])

    if uia_snapshot is not None:
        for node in uia_snapshot.nodes:
            b = node.bounds
            if b == (0, 0, 0, 0) or b[2] <= b[0] or b[3] <= b[1]:
                continue
            combined_label = f"{node.name or ''} {node.automation_id or ''}".strip()
            is_sensitive = bool(node.is_password) or bool(combined_label and _SENSITIVE_CONTROL_RE.search(combined_label))
            if is_sensitive:
                raw_boxes.append((b[0] - ox, b[1] - oy, b[2] - ox, b[3] - oy))

    for cb in custom_regions or ():
        if len(cb) == 4 and cb[2] > cb[0] and cb[3] > cb[1]:
            raw_boxes.append((int(cb[0]) - ox, int(cb[1]) - oy, int(cb[2]) - ox, int(cb[3]) - oy))

    if not raw_boxes:
        return img, []

    w, h = img.size
    applied: list[tuple[int, int, int, int]] = []
    out = img.copy()
    draw = ImageDraw.Draw(out)
    for x1, y1, x2, y2 in raw_boxes:
        cx1 = max(0, min(w - 1, int(x1) - 2))
        cy1 = max(0, min(h - 1, int(y1) - 2))
        cx2 = max(cx1 + 1, min(w, int(x2) + 2))
        cy2 = max(cy1 + 1, min(h, int(y2) + 2))
        if cx2 > cx1 and cy2 > cy1:
            draw.rectangle((cx1, cy1, cx2, cy2), fill=(8, 8, 8), outline=(96, 20, 20), width=1)
            applied.append((cx1, cy1, cx2, cy2))

    return (out if applied else img), applied


@dataclass(frozen=True)
class LiveVisionEvent:
    kind: str  # "window_changed" | "dialog_opened" | "layout_changed" | "secure_desktop_paused" | "selected_app_unfocused"
    seq: int
    timestamp: float
    window_title: str
    process_name: str
    diff_ratio: float = 0.0
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "seq": self.seq,
            "timestamp": round(self.timestamp, 3),
            "window_title": self.window_title[:120],
            "process_name": self.process_name[:64],
            "diff_ratio": round(self.diff_ratio, 4),
            "detail": self.detail[:180],
        }


@dataclass
class StreamFrameRecord:
    seq: int
    captured_at: float
    captured_at_utc: str
    window_identity: str
    window_hwnd: int
    window_title: str
    process_name: str
    is_modal_dialog: bool
    diff_ratio: float
    changed_regions: list[tuple[int, int, int, int]]
    masked_boxes: list[tuple[int, int, int, int]]
    approx_bytes: int
    bundle: PerceptionBundle

    def age_ms(self, now: float | None = None) -> float:
        ts = time.monotonic() if now is None else float(now)
        return max(0.0, (ts - self.captured_at) * 1000.0)

    def is_fresh(self, max_age_ms: float = 1200.0, *, now: float | None = None) -> bool:
        return self.age_ms(now) <= max(50.0, float(max_age_ms))


class ContinuousDesktopVideoStream:
    """Resource-bounded continuous live desktop / single-app observation pipeline (§3.A)."""

    def __init__(
        self,
        perception: PerceptionService,
        *,
        bus: EventBus | None = None,
        target_fps: float = 2.0,
        max_buffer_frames: int = 10,
        max_memory_mb: float = 32.0,
        max_frame_side: int = 1280,
        selected_app: str = "",
        crop_to_window: bool = False,
        mask_sensitive_regions: bool = True,
        custom_mask_regions: list[tuple[int, int, int, int]] | None = None,
    ) -> None:
        self.perception = perception
        self.bus = bus
        self.target_fps = min(10.0, max(0.5, float(target_fps)))
        self.max_buffer_frames = max(2, int(max_buffer_frames))
        self.max_memory_bytes = max(1024 * 1024, int(float(max_memory_mb) * 1024 * 1024))
        self.max_frame_side = max(320, int(max_frame_side))
        self.selected_app = str(selected_app or "").strip()
        self.crop_to_window = bool(crop_to_window)
        self.mask_sensitive_regions = bool(mask_sensitive_regions)
        self.custom_mask_regions: list[tuple[int, int, int, int]] = list(custom_mask_regions or [])

        self._lock = threading.Lock()
        self._buffer: deque[StreamFrameRecord] = deque()
        self._events: deque[LiveVisionEvent] = deque(maxlen=40)
        self._seq: int = 0
        self._buffered_bytes: int = 0
        self._prev_win_identity: str = ""
        self._prev_dialog_key: str = ""
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        t = self._thread
        return t is not None and t.is_alive() and not self._stop_ev.is_set()

    def configure(
        self,
        *,
        target_fps: float | None = None,
        selected_app: str | None = None,
        crop_to_window: bool | None = None,
        mask_sensitive_regions: bool | None = None,
        custom_mask_regions: list[tuple[int, int, int, int]] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if target_fps is not None:
                self.target_fps = min(10.0, max(0.5, float(target_fps)))
            if selected_app is not None:
                self.selected_app = str(selected_app).strip()
            if crop_to_window is not None:
                self.crop_to_window = bool(crop_to_window)
            if mask_sensitive_regions is not None:
                self.mask_sensitive_regions = bool(mask_sensitive_regions)
            if custom_mask_regions is not None:
                self.custom_mask_regions = [tuple(int(x) for x in r[:4]) for r in custom_mask_regions if len(r) >= 4]  # type: ignore[misc]
        return self.status_snapshot()

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_ev.clear()
        t = threading.Thread(target=self._loop, name="ChiefLiveVisionStream", daemon=True)
        self._thread = t
        t.start()
        if self.bus is not None:
            self.bus.publish("stream_status", {"running": True, "target_fps": self.target_fps, "selected_app": self.selected_app})

    def stop(self, *, join_timeout_s: float = 1.5) -> None:
        self._stop_ev.set()
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=max(0.1, float(join_timeout_s)))
        self._thread = None
        if self.bus is not None:
            self.bus.publish("stream_status", {"running": False, "target_fps": self.target_fps, "selected_app": self.selected_app})

    def _loop(self) -> None:
        while not self._stop_ev.is_set():
            t0 = time.monotonic()
            try:
                self.step_once()
            except Exception:
                pass
            interval = 1.0 / max(0.5, self.target_fps)
            elapsed = time.monotonic() - t0
            wait_s = max(0.02, interval - elapsed)
            self._stop_ev.wait(timeout=wait_s)

    def _emit_event(self, ev: LiveVisionEvent) -> None:
        with self._lock:
            self._events.append(ev)
        if self.bus is not None:
            self.bus.publish("live_vision_event", ev.to_dict())

    def _matches_selected_app(self, win: WindowInfo) -> bool:
        if not self.selected_app:
            return True
        want = self.selected_app.lower()
        return want in (win.process_name or "").lower() or want in (win.title or "").lower()

    def step_once(self) -> StreamFrameRecord | None:
        """Capture and fuse one live observation frame into the bounded stream buffer."""
        if self.perception.is_paused:
            return None

        live_win = self.perception._window_fn()
        if not self._matches_selected_app(live_win):
            with self._lock:
                seq_now = self._seq
            self._emit_event(
                LiveVisionEvent(
                    kind="selected_app_unfocused",
                    seq=seq_now,
                    timestamp=time.monotonic(),
                    window_title=live_win.title,
                    process_name=live_win.process_name,
                    detail=f"Selected app '{self.selected_app}' is not foreground; skipped capture.",
                )
            )
            return None

        bundle = self.perception.observe(
            include_screenshot=True,
            include_uia=True,
            run_ocr="never",
            mask_passwords=self.mask_sensitive_regions,
            private_app=self.selected_app,
            crop_to_window=self.crop_to_window or bool(self.selected_app),
            custom_mask_regions=tuple(self.custom_mask_regions),
        )
        now_mono = bundle.state.timestamp
        if bundle.paused_secure_desktop or bundle.frame is None:
            with self._lock:
                seq_now = self._seq + 1
                self._seq = seq_now
            self._emit_event(
                LiveVisionEvent(
                    kind="secure_desktop_paused",
                    seq=seq_now,
                    timestamp=now_mono,
                    window_title=bundle.window.title,
                    process_name=bundle.window.process_name,
                    detail="Capture paused on secure desktop / privacy lock.",
                )
            )
            return None

        frm = bundle.frame
        img = frm.image
        if max(img.width, img.height) > self.max_frame_side:
            scale = self.max_frame_side / float(max(img.width, img.height))
            nw = max(64, int(round(img.width * scale)))
            nh = max(64, int(round(img.height * scale)))
            img = img.resize((nw, nh), Image.Resampling.BILINEAR)
            frm.image = img
            frm.width = nw
            frm.height = nh

        approx_bytes = max(1024, img.width * img.height * len(img.getbands()))
        win = bundle.window
        win_key = win.identity_key
        dlg_key = win_key if win.is_modal_dialog else ""

        events_to_fire: list[LiveVisionEvent] = []
        with self._lock:
            self._seq += 1
            seq = self._seq
            prev_win = self._prev_win_identity
            prev_dlg = self._prev_dialog_key
            self._prev_win_identity = win_key
            self._prev_dialog_key = dlg_key

            if prev_win and win_key != prev_win:
                events_to_fire.append(
                    LiveVisionEvent(
                        kind="window_changed",
                        seq=seq,
                        timestamp=now_mono,
                        window_title=win.title,
                        process_name=win.process_name,
                        diff_ratio=frm.diff_ratio,
                        detail=f"Foreground changed to '{win.title}' ({win.process_name})",
                    )
                )
            if win.is_modal_dialog and dlg_key != prev_dlg:
                events_to_fire.append(
                    LiveVisionEvent(
                        kind="dialog_opened",
                        seq=seq,
                        timestamp=now_mono,
                        window_title=win.title,
                        process_name=win.process_name,
                        diff_ratio=frm.diff_ratio,
                        detail=f"Modal/confirmation dialog detected: '{win.title}'",
                    )
                )
            if seq > 1 and frm.diff_ratio >= 0.02:
                events_to_fire.append(
                    LiveVisionEvent(
                        kind="layout_changed",
                        seq=seq,
                        timestamp=now_mono,
                        window_title=win.title,
                        process_name=win.process_name,
                        diff_ratio=frm.diff_ratio,
                        detail=f"Screen changed ({frm.diff_ratio * 100:.1f}%, {len(frm.changed_regions)} tile(s))",
                    )
                )

            rec = StreamFrameRecord(
                seq=seq,
                captured_at=now_mono,
                captured_at_utc=datetime.now(timezone.utc).isoformat(),
                window_identity=win_key,
                window_hwnd=win.hwnd,
                window_title=win.title,
                process_name=win.process_name,
                is_modal_dialog=win.is_modal_dialog,
                diff_ratio=frm.diff_ratio,
                changed_regions=list(frm.changed_regions),
                masked_boxes=list(getattr(frm, "masked_regions", ())),
                approx_bytes=approx_bytes,
                bundle=bundle,
            )
            self._buffer.append(rec)
            self._buffered_bytes += approx_bytes
            while len(self._buffer) > self.max_buffer_frames or (len(self._buffer) > 1 and self._buffered_bytes > self.max_memory_bytes):
                evicted = self._buffer.popleft()
                self._buffered_bytes = max(0, self._buffered_bytes - evicted.approx_bytes)

        for ev in events_to_fire:
            self._emit_event(ev)
        return rec

    def latest_record(self) -> StreamFrameRecord | None:
        with self._lock:
            return self._buffer[-1] if self._buffer else None

    def get_fresh_bundle(self, *, max_age_ms: float = 1200.0) -> PerceptionBundle:
        """Return a verified fresh observation, re-sampling immediately if buffered frame is stale or window shifted."""
        rec = self.latest_record()
        live_win = self.perception._window_fn()
        if (
            rec is not None
            and rec.is_fresh(max_age_ms=max_age_ms)
            and rec.window_identity == live_win.identity_key
            and not rec.bundle.paused_secure_desktop
        ):
            return rec.bundle

        fresh_rec = self.step_once()
        if fresh_rec is not None:
            return fresh_rec.bundle
        return self.perception.observe(
            include_screenshot=True,
            include_uia=True,
            run_ocr="auto",
            mask_passwords=self.mask_sensitive_regions,
            private_app=self.selected_app,
            crop_to_window=self.crop_to_window or bool(self.selected_app),
            custom_mask_regions=tuple(self.custom_mask_regions),
        )

    def recent_events(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            return [e.to_dict() for e in list(self._events)[-max(1, int(limit)) :]]

    def status_snapshot(self) -> dict[str, Any]:
        with self._lock:
            latest = self._buffer[-1] if self._buffer else None
            buf_len = len(self._buffer)
            mem_mb = round(self._buffered_bytes / (1024.0 * 1024.0), 3)
            seq = self._seq
            evs = [e.to_dict() for e in list(self._events)[-8:]]
        running = self.is_running
        age_ms = round(latest.age_ms(), 1) if latest is not None else None
        return {
            "running": running,
            "target_fps": self.target_fps,
            "effective_fps": round(getattr(self, "_effective_fps", self.target_fps), 2),
            "effective_max_side": int(getattr(self, "_effective_max_side", self.max_frame_side)),
            "selected_app": self.selected_app,
            "crop_to_window": self.crop_to_window,
            "mask_sensitive_regions": self.mask_sensitive_regions,
            "frames_captured": seq,
            "buffered_frames": buf_len,
            "memory_mb": mem_mb,
            "max_memory_mb": round(self.max_memory_bytes / (1024.0 * 1024.0), 1),
            "latest_frame_age_ms": age_ms,
            "screen_sharing_active": running or self.perception.screen_sharing_active,
            "recent_events": evs,
        }

    def adapt_backpressure(self, capture_ms: float) -> tuple[float, int]:
        """Throttle effective FPS and resolution under capture load (Phase 3 adaptive pipeline)."""
        ms = max(0.0, float(capture_ms))
        if ms > 160.0:
            self._effective_fps = max(0.5, self.target_fps * 0.5)
            self._effective_max_side = max(800, int(self.max_frame_side * 0.7))
        elif ms > 80.0:
            self._effective_fps = max(0.8, self.target_fps * 0.75)
            self._effective_max_side = max(960, int(self.max_frame_side * 0.85))
        else:
            self._effective_fps = self.target_fps
            self._effective_max_side = self.max_frame_side
        return (self._effective_fps, self._effective_max_side)


# ---------------------------------------------------------------------------
# Phase 3 — Display Topology Reconnect Tracker & Visual Transition Explainer
# ---------------------------------------------------------------------------
class DisplayTopologyTracker:
    """Detects monitor connect/disconnect, resolution, or DPI scaling changes."""

    def __init__(self, monitors_fn=None) -> None:
        self._monitors_fn = monitors_fn
        self._last_sig: tuple[tuple[Any, ...], ...] | None = None

    def _signature(self) -> tuple[tuple[Any, ...], ...]:
        if self._monitors_fn is not None:
            mons = self._monitors_fn()
        else:
            from .perception import get_monitors_info

            mons = get_monitors_info()
        sig: list[tuple[Any, ...]] = []
        for m in mons:
            if isinstance(m, dict):
                sig.append((m.get("display_id"), m.get("width"), m.get("height"), m.get("dpi_scale")))
            else:
                sig.append((getattr(m, "display_id", 0), getattr(m, "width", 0), getattr(m, "height", 0), getattr(m, "dpi_scale", 1.0)))
        return tuple(sorted(sig))

    def check_changed(self, *, perception: PerceptionService | None = None, bus: EventBus | None = None) -> tuple[bool, tuple[tuple[Any, ...], ...]]:
        cur = self._signature()
        if self._last_sig is None:
            self._last_sig = cur
            return False, cur
        changed = cur != self._last_sig
        if changed:
            prev = self._last_sig
            self._last_sig = cur
            if perception is not None:
                perception.invalidate_cache()
            if bus is not None:
                bus.publish("display_topology_changed", {"previous": [list(x) for x in prev], "current": [list(x) for x in cur]})
        return changed, cur


@dataclass(frozen=True)
class VisualTransition:
    kind: str  # "no_visible_change" | "modal_dialog" | "navigation" | "layout_shift" | "loading"
    diff_ratio: float
    explanation: str


def explain_visual_transition(prev_bundle: PerceptionBundle | None, cur_bundle: PerceptionBundle) -> VisualTransition:
    """Classify and explain what visually changed between two observations (Phase 3)."""
    diff = float(cur_bundle.frame.diff_ratio) if cur_bundle.frame is not None else 0.0
    if cur_bundle.window.is_modal_dialog and (prev_bundle is None or cur_bundle.window.identity_key != prev_bundle.window.identity_key):
        return VisualTransition("modal_dialog", diff, f"New modal/confirmation dialog opened: '{cur_bundle.window.title}'.")
    if prev_bundle is not None and cur_bundle.window.identity_key != prev_bundle.window.identity_key:
        return VisualTransition("navigation", diff, f"Switched foreground from '{prev_bundle.window.title}' to '{cur_bundle.window.title}'.")
    if diff >= 0.15:
        return VisualTransition("layout_shift", diff, f"Major layout shift detected ({diff * 100:.1f}% changed).")
    if diff >= 0.005:
        vis_low = (cur_bundle.state.visible_text or "").lower()
        if any(tok in vis_low for tok in ("loading", "please wait", "spinner", "connecting")):
            return VisualTransition("loading", diff, "Screen appears to be loading updated content.")
        return VisualTransition("layout_shift", diff, f"Partial UI update ({diff * 100:.1f}% changed).")
    return VisualTransition("no_visible_change", diff, "No meaningful visual change detected.")


class TemporalScreenTracker:
    """Tracks a sequence of observations to detect loading states, popups, app errors & causal transitions."""

    _ERROR_WORDS = ("not responding", "stopped working", "exception", "fatal error", "failed to", "error code")
    _LOADING_WORDS = ("loading", "please wait", "installing", "buffering", "connecting", "working on it")

    def __init__(self, *, maxlen: int = 12) -> None:
        self._history: deque[PerceptionBundle] = deque(maxlen=max(3, int(maxlen)))
        self._events: deque[dict[str, Any]] = deque(maxlen=40)

    def push(self, bundle: PerceptionBundle, *, last_action: str = "") -> dict[str, Any]:
        prev = self._history[-1] if self._history else None
        self._history.append(bundle)
        tr = explain_visual_transition(prev, bundle)
        vis_low = (bundle.window.title + " " + (bundle.state.visible_text or "")[:1200]).lower()
        is_error = any(w in vis_low for w in self._ERROR_WORDS)
        is_loading = any(w in vis_low for w in self._LOADING_WORDS) or (tr.kind == "loading")
        is_popup = bool(bundle.window.is_modal_dialog)
        entry = {
            "transition": tr.kind,
            "diff_ratio": tr.diff_ratio,
            "explanation": tr.explanation,
            "caused_by": last_action or "external_event",
            "is_loading": is_loading,
            "is_popup": is_popup,
            "is_app_error": is_error,
            "window": bundle.window.title,
            "timestamp": time.time(),
        }
        self._events.append(entry)
        return entry

    def recent_events(self, limit: int = 10) -> list[dict[str, Any]]:
        return list(self._events)[-max(1, int(limit)) :]
