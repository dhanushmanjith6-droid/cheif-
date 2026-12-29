"""CHIEF 4.0 Phase 2 — Live Desktop Perception Service, Rolling Context & Windows OCR Fallback.

Implements §05.1–§05.5:
- Multi-monitor & per-window/system DPI scale awareness (`get_monitors_info`, `get_dpi_scale`).
- Timestamped incremental screen capture with tile-level `changed_regions` detection; avoids
  redundant JPEG re-encoding when the screen has not changed.
- Lock-screen / UAC secure-desktop detection (`is_secure_or_locked_desktop`) — pauses capture safely.
- Active-window identity (`title`, `class_name`, `pid`, `process_name`, `exe_path`, `bounds`,
  `is_modal_dialog`, `is_elevated_or_denied`) + rolling context cache that automatically invalidates
  cached UIA references on window switch, modal dialog, or major layout change.
- Lazy Windows 10/11 built-in WinRT OCR (`Windows.Media.Ocr.OcrEngine`) returning word/line bounding
  boxes with confidence & timestamp when UIA trees are empty, custom-rendered, or access-denied;
  temporary image buffers are deleted unconditionally in `finally:` so frames stay ephemeral.
- Hybrid `ground_target()` resolving `TargetRef` via UIA first and OCR visual grounding second.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from .contracts import DesktopState, TargetRef
from .uia_adapter import UIAAdapter, UITreeSnapshot, _is_chief_title
from .vision import apply_privacy_masks, capture_screen

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

_SECURE_PROCESSES: frozenset[str] = frozenset(
    {"lockapp.exe", "logonui.exe", "consent.exe", "credentialuibroker.exe"}
)

_BROWSER_SUFFIXES: tuple[tuple[str, str], ...] = (
    (" - google chrome", "chrome"),
    (" - microsoft edge", "edge"),
    (" — mozilla firefox", "firefox"),
    (" - mozilla firefox", "firefox"),
    (" - brave", "brave"),
    (" - opera", "opera"),
)


@dataclass(frozen=True)
class MonitorInfo:
    display_id: int
    left: int
    top: int
    width: int
    height: int
    dpi_scale: float = 1.0
    is_primary: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "display_id": self.display_id,
            "left": self.left,
            "top": self.top,
            "width": self.width,
            "height": self.height,
            "dpi_scale": round(self.dpi_scale, 2),
            "is_primary": self.is_primary,
        }


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    class_name: str = ""
    pid: int = 0
    process_name: str = ""
    exe_path: str = ""
    bounds: tuple[int, int, int, int] = (0, 0, 0, 0)
    monitor_id: int = 1
    dpi_scale: float = 1.0
    is_modal_dialog: bool = False
    is_elevated_or_denied: bool = False
    is_minimized: bool = False
    is_chief_window: bool = False

    @property
    def identity_key(self) -> str:
        return f"{self.process_name.lower()}|{self.class_name}|{self.title}|modal={int(self.is_modal_dialog)}"


@dataclass(frozen=True)
class OcrRegion:
    text: str
    bounds: tuple[int, int, int, int]
    confidence: float = 0.88
    observed_at: float = field(default_factory=time.monotonic)

    @property
    def center(self) -> tuple[int, int]:
        x1, y1, x2, y2 = self.bounds
        return ((x1 + x2) // 2, (y1 + y2) // 2)


@dataclass
class CapturedFrame:
    image: Image.Image
    timestamp: float
    display_id: int
    window_hwnd: int
    width: int
    height: int
    dpi_scale: float
    capture_ms: float
    changed: bool
    diff_ratio: float
    changed_regions: list[tuple[int, int, int, int]]
    screenshot_ref: str
    masked_regions: list[tuple[int, int, int, int]] = field(default_factory=list)


@dataclass
class PerceptionBundle:
    state: DesktopState
    window: WindowInfo
    frame: CapturedFrame | None = None
    uia_snapshot: UITreeSnapshot | None = None
    ocr_regions: list[OcrRegion] = field(default_factory=list)
    focus_changed: bool = False
    layout_invalidated: bool = False
    focus_ambiguous: bool = False
    paused_secure_desktop: bool = False


def get_dpi_scale(hwnd: int = 0) -> float:
    """Read Windows 11 per-window or system DPI scale (`1.0`, `1.25`, `1.5`, `2.0`)."""
    if os.name != "nt":
        return 1.0
    u32 = ctypes.windll.user32
    try:
        if hwnd and hasattr(u32, "GetDpiForWindow"):
            dpi = int(u32.GetDpiForWindow(int(hwnd)) or 0)
            if dpi >= 72:
                return round(dpi / 96.0, 3)
        if hasattr(u32, "GetDpiForSystem"):
            dpi = int(u32.GetDpiForSystem() or 96)
            if dpi >= 72:
                return round(dpi / 96.0, 3)
    except Exception:
        pass
    return 1.0


def get_monitors_info() -> list[MonitorInfo]:
    """Enumerate connected displays with bounds, primary flag, and DPI scale."""
    scale = get_dpi_scale(0)
    try:
        import mss

        cls = getattr(mss, "MSS", mss.mss)
        with cls() as sct:
            mons = sct.monitors
            if len(mons) > 1:
                out: list[MonitorInfo] = []
                for idx, m in enumerate(mons[1:], start=1):
                    out.append(
                        MonitorInfo(
                            display_id=idx,
                            left=int(m.get("left", 0)),
                            top=int(m.get("top", 0)),
                            width=int(m.get("width", 1920)),
                            height=int(m.get("height", 1080)),
                            dpi_scale=scale,
                            is_primary=(idx == 1),
                        )
                    )
                return out
    except Exception:
        pass
    return [MonitorInfo(display_id=1, left=0, top=0, width=1920, height=1080, dpi_scale=scale, is_primary=True)]


def get_foreground_window_info() -> WindowInfo:
    """Inspect active foreground window title, class, PID, process name, exe path, bounds, and modal flag."""
    if os.name != "nt":
        return WindowInfo(hwnd=0, title="")
    u32 = ctypes.windll.user32
    hwnd = int(u32.GetForegroundWindow() or 0)
    if not hwnd:
        return WindowInfo(hwnd=0, title="")

    n = int(u32.GetWindowTextLengthW(hwnd) or 0)
    tbuf = ctypes.create_unicode_buffer(n + 1)
    if n > 0:
        u32.GetWindowTextW(hwnd, tbuf, n + 1)
    title = tbuf.value.strip()

    cbuf = ctypes.create_unicode_buffer(128)
    u32.GetClassNameW(hwnd, cbuf, 128)
    cls_name = cbuf.value.strip()

    class _RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    rc = _RECT()
    bounds = (0, 0, 0, 0)
    if u32.GetWindowRect(hwnd, ctypes.byref(rc)):
        bounds = (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))

    minimized = bool(u32.IsIconic(hwnd))
    pid_val = ctypes.c_ulong(0)
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val))
    pid = int(pid_val.value or 0)

    proc_name = ""
    exe_path = ""
    elevated_denied = False
    if pid:
        try:
            import psutil

            p = psutil.Process(pid)
            proc_name = str(p.name() or "")
            try:
                exe_path = str(p.exe() or "")
            except psutil.AccessDenied:
                elevated_denied = True
        except Exception as exc:
            if "accessdenied" in type(exc).__name__.lower():
                elevated_denied = True

    dpi = get_dpi_scale(hwnd)
    owner = int(u32.GetWindow(hwnd, 4) or 0)  # GW_OWNER = 4
    is_modal = cls_name == "#32770" or ("dialog" in cls_name.lower()) or bool(owner and (bounds[2] - bounds[0]) < 960)

    # Match monitor containing window center
    mons = get_monitors_info()
    cx, cy = (bounds[0] + bounds[2]) // 2, (bounds[1] + bounds[3]) // 2
    mon_id = 1
    for m in mons:
        if m.left <= cx < (m.left + m.width) and m.top <= cy < (m.top + m.height):
            mon_id = m.display_id
            break

    return WindowInfo(
        hwnd=hwnd,
        title=title,
        class_name=cls_name,
        pid=pid,
        process_name=proc_name,
        exe_path=exe_path,
        bounds=bounds,
        monitor_id=mon_id,
        dpi_scale=dpi,
        is_modal_dialog=is_modal,
        is_elevated_or_denied=elevated_denied,
        is_minimized=minimized,
        is_chief_window=_is_chief_title(title),
    )


def list_top_windows(*, limit: int = 20) -> list[WindowInfo]:
    """List visible top-level desktop windows (excluding Chief HUD & shell placeholders)."""
    if os.name != "nt":
        return []
    u32 = ctypes.windll.user32
    items: list[WindowInfo] = []

    class _RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    try:
        import psutil
    except Exception:
        psutil = None  # type: ignore[assignment]

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(hwnd, _lp):
        if len(items) >= limit:
            return False
        if not u32.IsWindowVisible(hwnd):
            return True
        n = int(u32.GetWindowTextLengthW(hwnd) or 0)
        if n <= 0:
            return True
        tbuf = ctypes.create_unicode_buffer(n + 1)
        u32.GetWindowTextW(hwnd, tbuf, n + 1)
        title = tbuf.value.strip()
        if not title or _is_chief_title(title):
            return True
        if title.lower() in ("program manager", "windows input experience", "default ime", "msctfime ui"):
            return True
        cbuf = ctypes.create_unicode_buffer(64)
        u32.GetClassNameW(hwnd, cbuf, 64)
        rc = _RECT()
        bounds = (0, 0, 0, 0)
        if u32.GetWindowRect(hwnd, ctypes.byref(rc)):
            bounds = (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
        pid = ctypes.c_ulong(0)
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        pname = ""
        if pid.value and psutil is not None:
            try:
                pname = str(psutil.Process(int(pid.value)).name() or "")
            except Exception:
                pname = ""
        items.append(
            WindowInfo(
                hwnd=int(hwnd),
                title=title,
                class_name=cbuf.value,
                pid=int(pid.value),
                process_name=pname,
                bounds=bounds,
                is_minimized=bool(u32.IsIconic(hwnd)),
            )
        )
        return True

    try:
        u32.EnumWindows(_cb, 0)
    except Exception:
        pass
    return items


def is_secure_or_locked_desktop(fg: WindowInfo | None = None) -> bool:
    """Return True if Windows is on the lock screen or UAC secure prompt (never capture or inject)."""
    win = fg or get_foreground_window_info()
    if win.process_name and win.process_name.lower() in _SECURE_PROCESSES:
        return True
    return False


def extract_active_browser_tab(win: WindowInfo) -> str:
    """Extract clean active browser tab title + browser family from window metadata."""
    t = (win.title or "").strip()
    low = t.lower()
    for suffix, bname in _BROWSER_SUFFIXES:
        if low.endswith(suffix):
            tab = t[: len(t) - len(suffix)].strip()
            return f"{bname}: {tab}"
    return ""


def compute_changed_regions(
    prev_luma: bytes | None,
    img: Image.Image,
    *,
    grid_w: int = 256,
    grid_h: int = 160,
    tiles_x: int = 8,
    tiles_y: int = 5,
    luma_thresh: int = 10,
) -> tuple[bytes, float, list[tuple[int, int, int, int]]]:
    """Vectorized NumPy luma diff ratio and screen-space bounding boxes of changed tiles (§05.1)."""
    cur = img.convert("L").resize((grid_w, grid_h), Image.Resampling.BILINEAR).tobytes()
    w, h = img.size
    if prev_luma is None or len(prev_luma) != len(cur):
        return cur, 1.0, [(0, 0, w, h)]

    import numpy as np

    a = np.frombuffer(cur, dtype=np.uint8).astype(np.int16).reshape((grid_h, grid_w))
    b = np.frombuffer(prev_luma, dtype=np.uint8).astype(np.int16).reshape((grid_h, grid_w))
    mask = np.abs(a - b) >= int(luma_thresh)
    ratio = float(mask.mean())
    if ratio == 0.0:
        return cur, 0.0, []

    tw = grid_w // tiles_x
    th = grid_h // tiles_y
    trimmed = mask[: tiles_y * th, : tiles_x * tw]
    tile_ratios = trimmed.reshape((tiles_y, th, tiles_x, tw)).mean(axis=(1, 3))
    regions: list[tuple[int, int, int, int]] = []
    for ty in range(tiles_y):
        for tx in range(tiles_x):
            if float(tile_ratios[ty, tx]) >= 0.015:
                rx1 = int(round(tx * w / tiles_x))
                ry1 = int(round(ty * h / tiles_y))
                rx2 = int(round((tx + 1) * w / tiles_x))
                ry2 = int(round((ty + 1) * h / tiles_y))
                regions.append((rx1, ry1, rx2, ry2))
    return cur, ratio, regions


def run_windows_ocr(
    img: Image.Image,
    *,
    timeout_s: float = 6.0,
) -> list[OcrRegion]:
    """Run built-in Windows 10/11 `Windows.Media.Ocr.OcrEngine` on an ephemeral temp BMP (auto-deleted)."""
    if os.name != "nt":
        return []
    observed = time.monotonic()
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="chief_ocr_", suffix=".bmp", delete=False) as tf:
            tmp_path = Path(tf.name)
        img.convert("RGB").save(tmp_path, format="BMP")
        esc_path = str(tmp_path).replace("'", "''")

        ps_script = (
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            "$ErrorActionPreference = 'Stop'; "
            "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
            "$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]; "
            "$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime]; "
            "$null = [Windows.Storage.StorageFile, Windows.Foundation, ContentType=WindowsRuntime]; "
            "$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { "
            "$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' "
            "})[0]; "
            "Function Await-WinRT($op, $resType) { "
            "$m = $asTaskGeneric.MakeGenericMethod($resType); "
            "$t = $m.Invoke($null, @($op)); $t.Wait(); return $t.Result "
            "}; "
            f"$file = Await-WinRT ([Windows.Storage.StorageFile]::GetFileFromPathAsync('{esc_path}')) ([Windows.Storage.StorageFile]); "
            "$stream = Await-WinRT ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream]); "
            "$dec = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder]); "
            "$bmp = Await-WinRT ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap]); "
            "$eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages(); "
            "if ($null -eq $eng) { $stream.Dispose(); Write-Output '[]'; exit 0 }; "
            "$res = Await-WinRT ($eng.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult]); "
            "$stream.Dispose(); "
            "$items = @(); "
            "foreach ($ln in $res.Lines) { "
            "  if ($ln.Words.Count -gt 0) { "
            "    $xs = @(); $ys = @(); $x2s = @(); $y2s = @(); "
            "    foreach ($w in $ln.Words) { "
            "      $r = $w.BoundingRect; "
            "      $xs += [int]$r.X; $ys += [int]$r.Y; "
            "      $x2s += [int]($r.X + $r.Width); $y2s += [int]($r.Y + $r.Height); "
            "    }; "
            "    $items += @{ text = $ln.Text; x1 = ($xs | Measure-Object -Minimum).Minimum; "
            "      y1 = ($ys | Measure-Object -Minimum).Minimum; x2 = ($x2s | Measure-Object -Maximum).Maximum; "
            "      y2 = ($y2s | Measure-Object -Maximum).Maximum }; "
            "  } "
            "}; "
            "$items | ConvertTo-Json -Compress"
        )
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            creationflags=_CREATE_NO_WINDOW,
        )
        raw_out = (proc.stdout or "").strip()
        if not raw_out:
            return []
        parsed = json.loads(raw_out)
        if isinstance(parsed, dict):
            parsed = [parsed]
        regions: list[OcrRegion] = []
        for item in parsed or []:
            if not isinstance(item, dict):
                continue
            txt = str(item.get("text") or "").strip()
            if not txt:
                continue
            x1, y1 = int(item.get("x1", 0)), int(item.get("y1", 0))
            x2, y2 = int(item.get("x2", 0)), int(item.get("y2", 0))
            if x2 > x1 and y2 > y1:
                regions.append(OcrRegion(text=txt, bounds=(x1, y1, x2, y2), confidence=0.88, observed_at=observed))
        return regions
    except Exception:
        return []
    finally:
        if tmp_path is not None:
            for _ in range(5):
                try:
                    tmp_path.unlink(missing_ok=True)
                    break
                except Exception:
                    time.sleep(0.05)
        try:
            now_wall = time.time()
            for orphan in Path(tempfile.gettempdir()).glob("chief_ocr_*.bmp"):
                if orphan == tmp_path or (now_wall - orphan.stat().st_mtime) > 10.0:
                    orphan.unlink(missing_ok=True)
        except Exception:
            pass


class PerceptionService:
    """Combines screen frames, active window context, semantic UIA trees, and lazy OCR with freshness rules."""

    def __init__(
        self,
        *,
        session_id: str = "ses_default",
        uia_adapter: UIAAdapter | None = None,
        capture_fn: Callable[[], Image.Image] = capture_screen,
        window_fn: Callable[[], WindowInfo] = get_foreground_window_info,
        ocr_fn: Callable[[Image.Image], list[OcrRegion]] = run_windows_ocr,
        uia_cache_ttl_s: float = 1.2,
        max_fps: float = 0.0,
    ) -> None:
        self.session_id = session_id
        self.uia = uia_adapter or UIAAdapter()
        self._capture_fn = capture_fn
        self._window_fn = window_fn
        self._ocr_fn = ocr_fn
        self.uia_cache_ttl_s = max(0.1, float(uia_cache_ttl_s))
        self.max_fps = max(0.0, float(max_fps))

        self._lock = threading.Lock()
        self._paused: bool = False
        self._last_luma: bytes | None = None
        self._last_frame_ref: str = ""
        self._last_identity: str = ""
        self._cached_uia: UITreeSnapshot | None = None
        self._last_capture_ts: float = 0.0
        self._last_captured_frame: CapturedFrame | None = None
        self.live_stream: Any = None

    def attach_live_stream(self, **kwargs: Any) -> Any:
        from .live_vision import ContinuousDesktopVideoStream

        self.live_stream = ContinuousDesktopVideoStream(self, **kwargs)
        return self.live_stream

    @property
    def screen_sharing_active(self) -> bool:
        """Return True when screen observation is unpaused and streaming or captured recently (§3.A)."""
        if self._paused:
            return False
        if self.live_stream is not None and getattr(self.live_stream, "is_running", False):
            return True
        with self._lock:
            ts = self._last_capture_ts
        return ts > 0.0 and (time.monotonic() - ts) <= 6.0

    @property
    def is_paused(self) -> bool:
        return self._paused

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = bool(paused)
            if paused:
                self._cached_uia = None

    def invalidate_cache(self) -> None:
        with self._lock:
            self._cached_uia = None

    def observe(
        self,
        *,
        include_screenshot: bool = True,
        include_uia: bool = True,
        run_ocr: str = "auto",  # "auto" | "always" | "never"
        mask_passwords: bool = True,
        exclude_apps: tuple[str, ...] = (),
        private_app: str = "",
        crop_to_window: bool = False,
        custom_mask_regions: tuple[tuple[int, int, int, int], ...] = (),
    ) -> PerceptionBundle:
        now = time.monotonic()
        win = self._window_fn()

        # Pause safely on lock screen / UAC secure desktop or explicit user pause (§5.1)
        if self._paused or is_secure_or_locked_desktop(win):
            empty_state = DesktopState(
                session_id=self.session_id,
                timestamp=now,
                foreground_window="" if self._paused else "[SECURE_DESKTOP]",
                exclusions=tuple(exclude_apps),
            )
            return PerceptionBundle(
                state=empty_state,
                window=win,
                paused_secure_desktop=True,
                focus_ambiguous=True,
            )

        with self._lock:
            focus_changed = bool(self._last_identity and win.identity_key != self._last_identity)
            self._last_identity = win.identity_key
            if focus_changed:
                self._cached_uia = None

        focus_ambiguous = (
            win.hwnd == 0
            or win.is_minimized
            or win.is_chief_window
            or win.class_name in ("Progman", "WorkerW", "Shell_TrayWnd")
        )

        # Fetch UIA snapshot ahead of pixel masking so password/secret controls can be masked on-frame
        uia_snap: UITreeSnapshot | None = None
        if include_uia:
            with self._lock:
                cached = self._cached_uia
            if cached is not None and (now - cached.observed_at) <= self.uia_cache_ttl_s and cached.window_hwnd == win.hwnd:
                uia_snap = cached
            else:
                uia_snap = self.uia.snapshot_window(None if win.is_chief_window else (win.hwnd or None), app_id=win.process_name)
                with self._lock:
                    self._cached_uia = uia_snap

        captured: CapturedFrame | None = None
        layout_invalidated = focus_changed
        if include_screenshot:
            min_interval = (1.0 / self.max_fps) if self.max_fps > 0.0 else 0.0
            with self._lock:
                recent_frame = self._last_captured_frame
                since_last = now - self._last_capture_ts
            if min_interval > 0.0 and recent_frame is not None and since_last < min_interval and not focus_changed:
                captured = recent_frame
            else:
                t_cap = time.monotonic()
                raw_img = self._capture_fn()
                crop_offset = (0, 0)
                if crop_to_window and win.bounds != (0, 0, 0, 0):
                    wx1 = max(0, min(raw_img.width - 1, int(win.bounds[0])))
                    wy1 = max(0, min(raw_img.height - 1, int(win.bounds[1])))
                    wx2 = max(wx1 + 1, min(raw_img.width, int(win.bounds[2])))
                    wy2 = max(wy1 + 1, min(raw_img.height, int(win.bounds[3])))
                    raw_img = raw_img.crop((wx1, wy1, wx2, wy2))
                    crop_offset = (wx1, wy1)
                masked_img, _ = apply_privacy_masks(
                    raw_img,
                    mask_passwords=mask_passwords,
                    exclude_apps=exclude_apps,
                    private_app=private_app,
                )
                masked_boxes: list[tuple[int, int, int, int]] = []
                if mask_passwords or custom_mask_regions:
                    from .live_vision import mask_sensitive_uia_regions

                    masked_img, masked_boxes = mask_sensitive_uia_regions(
                        masked_img,
                        uia_snap if mask_passwords else None,
                        crop_offset=crop_offset,
                        custom_regions=custom_mask_regions,
                    )
                cap_ms = (time.monotonic() - t_cap) * 1000.0
                with self._lock:
                    prev_luma = self._last_luma
                new_luma, diff_ratio, regions = compute_changed_regions(prev_luma, masked_img)
                changed = (prev_luma is None) or (diff_ratio >= 0.0025)
                with self._lock:
                    self._last_capture_ts = now
                    if changed:
                        self._last_luma = new_luma
                        digest = hashlib.sha256(new_luma[:4096]).hexdigest()[:12]
                        self._last_frame_ref = f"frm_{int(now * 1000)}_{digest}"
                    frame_ref = self._last_frame_ref
                    # Major layout shift (>= 15% screen change vs previous frame) invalidates cached UIA element IDs (§5.2)
                    if prev_luma is not None and diff_ratio >= 0.15:
                        self._cached_uia = None
                        layout_invalidated = True
                captured = CapturedFrame(
                    image=masked_img,
                    timestamp=now,
                    display_id=win.monitor_id,
                    window_hwnd=win.hwnd,
                    width=masked_img.width,
                    height=masked_img.height,
                    dpi_scale=win.dpi_scale,
                    capture_ms=round(cap_ms, 2),
                    changed=changed,
                    diff_ratio=round(diff_ratio, 4),
                    changed_regions=regions,
                    screenshot_ref=frame_ref,
                    masked_regions=masked_boxes,
                )
                with self._lock:
                    self._last_captured_frame = captured

        # Lazy OCR: run ONLY when requested OR when UIA cannot expose controls (custom/canvas/access-denied/empty)
        ocr_regions: list[OcrRegion] = []
        ocr_mode = str(run_ocr or "auto").lower()
        need_ocr = ocr_mode == "always" or (
            ocr_mode == "auto"
            and captured is not None
            and uia_snap is not None
            and (uia_snap.access_denied or uia_snap.has_unsupported_custom or uia_snap.interactive_count() == 0)
        )
        if need_ocr and captured is not None:
            ocr_regions = self._ocr_fn(captured.image)

        vis_text_parts: list[str] = []
        if uia_snap is not None:
            for n in uia_snap.nodes[:25]:
                if n.name and not n.is_password:
                    vis_text_parts.append(n.name)
        for reg in ocr_regions[:25]:
            if reg.text:
                vis_text_parts.append(reg.text)

        dstate = DesktopState(
            session_id=self.session_id,
            timestamp=now,
            foreground_window=win.title,
            process_name=win.process_name,
            window_hwnd=win.hwnd,
            monitors=[m.to_dict() for m in get_monitors_info()],
            ui_tree_summary=uia_snap.to_summary_dicts() if uia_snap is not None else [],
            visible_text=" | ".join(vis_text_parts)[:600],
            screenshot_ref=captured.screenshot_ref if captured is not None else "",
            active_browser_tab=extract_active_browser_tab(win),
            recent_screen_changes=captured.diff_ratio if captured is not None else 0.0,
            exclusions=tuple(exclude_apps),
        )
        return PerceptionBundle(
            state=dstate,
            window=win,
            frame=captured,
            uia_snapshot=uia_snap,
            ocr_regions=ocr_regions,
            focus_changed=focus_changed,
            layout_invalidated=layout_invalidated,
            focus_ambiguous=focus_ambiguous,
        )

    def ground_target(
        self,
        query: str,
        *,
        role: str = "",
        automation_id: str = "",
        bundle: PerceptionBundle | None = None,
        ttl_s: float = 2.5,
    ) -> TargetRef | None:
        """Ground a target by UIA semantic tree first, falling back to OCR text bounds (§5.3–§5.4)."""
        obs = bundle or self.observe(include_screenshot=True, include_uia=True, run_ocr="auto")
        if obs.paused_secure_desktop:
            return None

        # 1) Semantic UIA grounding first
        if obs.uia_snapshot is not None and not obs.uia_snapshot.access_denied:
            node = obs.uia_snapshot.find_best(automation_id=automation_id, name=query, role=role)
            if node is not None and node.is_enabled and not node.is_password:
                return node.to_target_ref(ttl_s=ttl_s, confidence=0.96)

        # 2) OCR visual grounding fallback (run OCR on demand if not already populated in `obs`)
        regions = list(obs.ocr_regions)
        if not regions and obs.frame is not None:
            regions = self._ocr_fn(obs.frame.image)

        q_clean = " ".join(str(query or "").strip().lower().split())
        if not q_clean or not regions:
            return None

        q_toks = [t for t in re.findall(r"[a-z0-9]+", q_clean) if len(t) >= 2]
        best_reg: OcrRegion | None = None
        best_sc = 0
        for reg in regions:
            r_low = " ".join(reg.text.lower().split())
            sc = 0
            if r_low == q_clean:
                sc = 100
            elif r_low.startswith(q_clean):
                sc = 86
            elif q_clean in r_low:
                sc = 76
            elif q_toks:
                r_toks = set(re.findall(r"[a-z0-9]+", r_low))
                hits = sum(1 for t in q_toks if t in r_toks)
                if hits == len(q_toks):
                    sc = 72
            if sc > best_sc:
                best_sc = sc
                best_reg = reg

        if best_reg is None:
            return None

        return TargetRef(
            name=best_reg.text,
            role=role or "ocr_text",
            app_id=obs.window.process_name,
            window_id=obs.window.hwnd,
            automation_id="",
            bounding_box=best_reg.bounds,
            confidence=round(min(0.90, best_reg.confidence * (best_sc / 100.0)), 2),
            observed_at=best_reg.observed_at,
            ttl_s=ttl_s,
        )
