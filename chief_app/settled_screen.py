"""Pillar 3 — Change-Gated 20 Hz Settled-Wait & 45s Vision Frame Cache.

Replaces blind `time.sleep(...)` + redundant screenshot uploads with:
- Fast native capture (`mss` -> `PIL.ImageGrab.grab` -> `pyautogui.screenshot`)
- 20 Hz frame diffing via `FrameGate` until the screen stops changing for `settle_ms`
- 45-second `VisionFrameCache` that omits identical screenshots to cut vision tokens
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from typing import Any, Callable

from PIL import Image, ImageGrab

from .frame_gate import FrameGate


def fast_capture_screen() -> Image.Image:
    """Capture the primary screen using the fastest available local backend."""
    try:
        import mss  # type: ignore

        with mss.mss() as sct:
            mon = sct.monitors[1]
            raw = sct.grab(mon)
            return Image.frombytes("RGB", raw.size, raw.rgb)
    except Exception:
        pass
    try:
        return ImageGrab.grab().convert("RGB")
    except Exception:
        import pyautogui

        return pyautogui.screenshot().convert("RGB")


@dataclass(frozen=True)
class SettledResult:
    frame: Image.Image
    changed_from_before: bool
    changed_rect: tuple[int, int, int, int] | None
    settled_in_ms: float
    frames_checked: int


class SettledScreenMonitor:
    """Poll frames at 20 Hz until screen content stabilizes (settled-computer pattern)."""

    def __init__(
        self,
        capture_fn: Callable[[], Image.Image] | None = None,
        *,
        poll_hz: float = 20.0,
        settle_ms: float = 250.0,
        max_wait_ms: float = 2200.0,
        luma_threshold: int = 6,
    ) -> None:
        self.capture_fn = capture_fn or fast_capture_screen
        self.poll_interval_s = 1.0 / max(1.0, float(poll_hz))
        self.settle_s = max(0.05, float(settle_ms) / 1000.0)
        self.max_wait_s = max(self.settle_s, float(max_wait_ms) / 1000.0)
        self.luma_threshold = int(luma_threshold)

    def wait_until_settled(
        self,
        before_frame: Image.Image | None = None,
        *,
        abort_event: Any = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> SettledResult:
        """Wait at 20 Hz until frames stop changing for `settle_ms` or `max_wait_ms` expires."""
        start = clock_fn()
        step_gate = FrameGate(grid_w=256, grid_h=160, luma_threshold=self.luma_threshold, busy_repeat_limit=99)

        current = self.capture_fn()
        step_gate.check(current)
        last_change_at = start
        frames_checked = 1

        while (clock_fn() - start) < self.max_wait_s:
            if abort_event is not None and abort_event.is_set():
                break
            sleep_fn(self.poll_interval_s)
            nxt = self.capture_fn()
            frames_checked += 1
            res = step_gate.check(nxt)
            now = clock_fn()
            current = nxt
            if res.changed:
                last_change_at = now
            elif (now - last_change_at) >= self.settle_s:
                break

        changed_from_before = False
        changed_rect: tuple[int, int, int, int] | None = None
        if before_frame is not None:
            cmp_gate = FrameGate(grid_w=256, grid_h=160, luma_threshold=self.luma_threshold, busy_repeat_limit=99)
            cmp_gate.check(before_frame)
            cmp_res = cmp_gate.check(current)
            changed_from_before = cmp_res.changed
            changed_rect = cmp_res.changed_rect
        else:
            changed_from_before = True
            changed_rect = (0, 0, current.width, current.height)

        elapsed_ms = max(0.0, (clock_fn() - start) * 1000.0)
        return SettledResult(
            frame=current,
            changed_from_before=changed_from_before,
            changed_rect=changed_rect,
            settled_in_ms=elapsed_ms,
            frames_checked=frames_checked,
        )


class VisionFrameCache:
    """Skip re-sending unchanged screenshots to vision models within `ttl_s` (default 45s)."""

    def __init__(self, ttl_s: float = 45.0) -> None:
        self.ttl_s = float(ttl_s)
        self._last_digest: str | None = None
        self._last_sent_at: float | None = None

    @staticmethod
    def _digest(img: Image.Image) -> str:
        thumb = img.convert("L").resize((128, 80))
        return hashlib.sha1(thumb.tobytes()).hexdigest()

    def should_send_image(self, img: Image.Image, now: float | None = None) -> tuple[bool, float]:
        """Return `(should_send, age_seconds)`."""
        ts = time.monotonic() if now is None else float(now)
        digest = self._digest(img)
        if self._last_digest == digest and self._last_sent_at is not None:
            age = ts - self._last_sent_at
            if 0.0 <= age < self.ttl_s:
                return False, age
        self._last_digest = digest
        self._last_sent_at = ts
        return True, 0.0

    def reset(self) -> None:
        self._last_digest = None
        self._last_sent_at = None
