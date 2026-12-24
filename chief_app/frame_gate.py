"""Dense 256x160 luma FrameGate modeled after Freefall's FrameGate.swift.

Samples cell centers on a 256x160 grayscale grid, reports changed bounding
rectangles in original image pixel coordinates, retains its baseline until a
change is emitted (so tiny single-character edits are never missed), and
suppresses busy-screen churn (e.g. a blinking cursor or progress spinner) when
repeated changes stay inside the same region while the element table is
unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PIL import Image


@dataclass(frozen=True)
class FrameGateResult:
    changed: bool
    changed_rect: tuple[int, int, int, int] | None
    changed_cells: int
    suppressed_busy: bool


class FrameGate:
    """Detect meaningful screen changes on a dense grayscale luma grid."""

    def __init__(
        self,
        grid_w: int = 256,
        grid_h: int = 160,
        luma_threshold: int = 6,
        busy_repeat_limit: int = 3,
    ) -> None:
        if grid_w <= 0 or grid_h <= 0:
            raise ValueError("grid dimensions must be positive")
        self.grid_w = int(grid_w)
        self.grid_h = int(grid_h)
        self.luma_threshold = int(luma_threshold)
        self.busy_repeat_limit = max(1, int(busy_repeat_limit))

        self._baseline: bytes | None = None
        self._baseline_size: tuple[int, int] | None = None
        self._last_rect: tuple[int, int, int, int] | None = None
        self._last_elements_sig: Any = None
        self._busy_streak: int = 0

    def reset(self) -> None:
        """Clear baseline and busy-region tracking."""
        self._baseline = None
        self._baseline_size = None
        self._last_rect = None
        self._last_elements_sig = None
        self._busy_streak = 0

    def _sample_grid(self, img: Image.Image) -> bytes:
        gray = img.convert("L")
        w, h = gray.size
        px = gray.load()
        gw, gh = self.grid_w, self.grid_h
        buf = bytearray(gw * gh)
        idx = 0
        # Sample exact cell centers so 1-char edits landing near a center register.
        for gy in range(gh):
            sy = min(h - 1, int((gy + 0.5) * h / gh))
            for gx in range(gw):
                sx = min(w - 1, int((gx + 0.5) * w / gw))
                buf[idx] = int(px[sx, sy])
                idx += 1
        return bytes(buf)

    def _cell_bounds_to_pixels(
        self,
        min_gx: int,
        min_gy: int,
        max_gx: int,
        max_gy: int,
        img_w: int,
        img_h: int,
    ) -> tuple[int, int, int, int]:
        x0 = int(min_gx * img_w / self.grid_w)
        y0 = int(min_gy * img_h / self.grid_h)
        x1 = min(img_w, int((max_gx + 1) * img_w / self.grid_w + 0.999999))
        y1 = min(img_h, int((max_gy + 1) * img_h / self.grid_h + 0.999999))
        return (x0, y0, max(1, x1 - x0), max(1, y1 - y0))

    @staticmethod
    def _rect_inside(inner: tuple[int, int, int, int], outer: tuple[int, int, int, int]) -> bool:
        ix, iy, iw, ih = inner
        ox, oy, ow, oh = outer
        return ix >= ox and iy >= oy and (ix + iw) <= (ox + ow) and (iy + ih) <= (oy + oh)

    def check(
        self,
        img: Image.Image,
        *,
        elements_signature: Any = None,
        force_heartbeat: bool = False,
    ) -> FrameGateResult:
        """Compare `img` against the retained baseline and return a FrameGateResult."""
        size = img.size
        if size[0] <= 0 or size[1] <= 0:
            return FrameGateResult(changed=False, changed_rect=None, changed_cells=0, suppressed_busy=False)

        sample = self._sample_grid(img)

        if self._baseline is None or self._baseline_size != size:
            self._baseline = sample
            self._baseline_size = size
            self._last_rect = None
            self._last_elements_sig = elements_signature
            self._busy_streak = 0
            return FrameGateResult(
                changed=True,
                changed_rect=(0, 0, size[0], size[1]),
                changed_cells=self.grid_w * self.grid_h,
                suppressed_busy=False,
            )

        base = self._baseline
        thresh = self.luma_threshold
        gw, gh = self.grid_w, self.grid_h

        changed_cells = 0
        min_gx = gw
        min_gy = gh
        max_gx = -1
        max_gy = -1

        for i in range(gw * gh):
            if abs(sample[i] - base[i]) >= thresh:
                changed_cells += 1
                gy, gx = divmod(i, gw)
                if gx < min_gx:
                    min_gx = gx
                if gx > max_gx:
                    max_gx = gx
                if gy < min_gy:
                    min_gy = gy
                if gy > max_gy:
                    max_gy = gy

        if changed_cells == 0:
            # Retain baseline until a change is reported so gradual edits accumulate.
            if force_heartbeat:
                return FrameGateResult(changed=True, changed_rect=None, changed_cells=0, suppressed_busy=False)
            return FrameGateResult(changed=False, changed_rect=None, changed_cells=0, suppressed_busy=False)

        rect = self._cell_bounds_to_pixels(min_gx, min_gy, max_gx, max_gy, size[0], size[1])

        same_region = self._last_rect is not None and self._rect_inside(rect, self._last_rect)
        same_elements = elements_signature is not None and elements_signature == self._last_elements_sig

        if same_region and same_elements:
            self._busy_streak += 1
        else:
            self._busy_streak = 1

        # Update baseline only when a change is emitted, or when heartbeat forces emit.
        if (
            same_region
            and same_elements
            and self._busy_streak >= self.busy_repeat_limit
            and not force_heartbeat
        ):
            self._baseline = sample
            return FrameGateResult(
                changed=False,
                changed_rect=rect,
                changed_cells=changed_cells,
                suppressed_busy=True,
            )

        self._baseline = sample
        self._last_rect = rect
        self._last_elements_sig = elements_signature
        return FrameGateResult(
            changed=True,
            changed_rect=rect,
            changed_cells=changed_cells,
            suppressed_busy=False,
        )
