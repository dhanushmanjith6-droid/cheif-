"""Privacy Shield: password manager masking, private one-app mode, secure field guards,
and first-run data-sharing consent modeled after Freefall v0.3.x.
"""

from __future__ import annotations

import ctypes
import io
import json
import os
import tempfile
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from PIL import Image, ImageDraw

from freefall.privacy import MAX_LIT_OUTSIDE, lit_outside_rects

PASSWORD_MANAGER_KEYWORDS: tuple[str, ...] = (
    "1password",
    "bitwarden",
    "keepassxc",
    "keepass",
    "dashlane",
    "lastpass",
    "proton pass",
    "credential manager",
)

_SENSITIVE_KEYS = frozenset({"return", "enter", "space"})


def _enum_visible_windows() -> list[tuple[str, tuple[int, int, int, int]]]:
    """Return [(window_title, (x, y, w, h)), ...] for visible top-level Win32 windows."""
    if os.name != "nt":
        return []
    try:
        user32 = ctypes.windll.user32
        results: list[tuple[str, tuple[int, int, int, int]]] = []
        enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.strip()
                if not title:
                    return True
                rect = wintypes.RECT()
                if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    return True
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                if w > 0 and h > 0:
                    results.append((title, (rect.left, rect.top, w, h)))
            except Exception:
                return True
            return True

        user32.EnumWindows(enum_proc(callback), 0)
        return results
    except Exception:
        return []


def detect_password_manager_rects(
    keywords: Iterable[str] = PASSWORD_MANAGER_KEYWORDS,
) -> list[tuple[int, int, int, int]]:
    """Find visible desktop window rects matching password manager titles."""
    needles = tuple(k.lower() for k in keywords if k)
    rects: list[tuple[int, int, int, int]] = []
    for title, rect in _enum_visible_windows():
        low = title.lower()
        if any(n in low for n in needles):
            rects.append(rect)
    return rects


def detect_app_window_rects(app_name: str) -> list[tuple[int, int, int, int]]:
    """Find visible window rects whose title contains `app_name` (case-insensitive)."""
    needle = (app_name or "").strip().lower()
    if not needle:
        return []
    return [rect for title, rect in _enum_visible_windows() if needle in title.lower()]


def mask_rects_black(
    img: Image.Image,
    rects: Iterable[tuple[int, int, int, int]],
) -> Image.Image:
    """Return a copy of `img` with each (x, y, w, h) rectangle filled solid black."""
    out = img.copy().convert("RGB")
    draw = ImageDraw.Draw(out)
    iw, ih = out.size
    for x, y, w, h in rects:
        if w <= 0 or h <= 0:
            continue
        x0 = max(0, int(x))
        y0 = max(0, int(y))
        x1 = min(iw - 1, int(x + w - 1))
        y1 = min(ih - 1, int(y + h - 1))
        if x1 >= x0 and y1 >= y0:
            draw.rectangle((x0, y0, x1, y1), fill=(0, 0, 0))
    return out


def mask_outside_app(
    img: Image.Image,
    app_rects: Iterable[tuple[int, int, int, int]],
) -> Image.Image:
    """Private One-App Mode: black out everything outside `app_rects`.

    Fails closed: if `app_rects` is empty (or has no positive-size rects), the
    returned frame is completely black.
    """
    src = img.convert("RGB")
    iw, ih = src.size
    valid = [
        (int(x), int(y), int(w), int(h))
        for x, y, w, h in app_rects
        if w > 0 and h > 0
    ]
    black = Image.new("RGB", (iw, ih), (0, 0, 0))
    if not valid:
        return black
    for x, y, w, h in valid:
        x0 = max(0, x)
        y0 = max(0, y)
        x1 = min(iw, x + w)
        y1 = min(ih, y + h)
        if x1 > x0 and y1 > y0:
            black.paste(src.crop((x0, y0, x1, y1)), (x0, y0))
    return black


def verify_private_frame(
    img: Image.Image,
    app_rects: Iterable[tuple[int, int, int, int]],
    *,
    pad: int = 6,
    max_lit: float = MAX_LIT_OUTSIDE,
) -> tuple[bool, float]:
    """Check a Private One-App frame via `freefall.privacy.lit_outside_rects`."""
    rect_list = [[int(x), int(y), int(w), int(h)] for x, y, w, h in app_rects if w > 0 and h > 0]
    if not rect_list:
        # Fail closed when no target window rects exist.
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=85)
        frac = lit_outside_rects(buf.getvalue(), [[0, 0, 0, 0]], pad=0)
        return frac <= max_lit, frac
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=85)
    frac = lit_outside_rects(buf.getvalue(), rect_list, pad=pad)
    return frac <= max_lit, frac


def is_point_inside_rects(
    x: int,
    y: int,
    rects: Iterable[tuple[int, int, int, int]],
) -> bool:
    """Return True if point (x, y) lies inside at least one (rx, ry, rw, rh) rect."""
    for rx, ry, rw, rh in rects:
        if rw > 0 and rh > 0 and rx <= x < rx + rw and ry <= y < ry + rh:
            return True
    return False


def check_secure_field_action(
    action: dict,
    focused_is_password: bool | None,
    *,
    strict: bool = False,
) -> tuple[bool, str]:
    """Guard against typing or pressing Return/Space into password/secure fields.

    Fail-closed when `focused_is_password` is True, or when `strict=True` and
    focus role could not be determined (`None`).
    """
    do = str(action.get("do", "")).lower()
    is_sensitive = do == "type"
    if do == "key":
        keys = {str(k).lower() for k in (action.get("keys") or [])}
        if keys & _SENSITIVE_KEYS:
            is_sensitive = True
    if not is_sensitive:
        return True, ""
    if focused_is_password is True:
        return False, "Focused control is a password/secure field; explicit confirmation required."
    if strict and focused_is_password is None:
        return False, "Could not verify whether focused control is a password field; confirmation required."
    return True, ""


class ShareConsentStore:
    """Persists first-run disclosure acceptance per sorted recipient set."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()

    @staticmethod
    def _normalize(recipients: Iterable[str]) -> list[str]:
        return sorted({str(r).strip() for r in recipients if str(r).strip()})

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, ensure_ascii=False)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def is_accepted(self, recipients: Iterable[str]) -> bool:
        norm = self._normalize(recipients)
        if not norm:
            return True
        data = self._read()
        return data.get("accepted") is True and self._normalize(data.get("recipients") or []) == norm

    def accept(self, recipients: Iterable[str]) -> None:
        norm = self._normalize(recipients)
        self._write(
            {
                "version": 1,
                "accepted": True,
                "recipients": norm,
                "accepted_at": datetime.now(timezone.utc).isoformat(),
            }
        )

    def revoke(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


def virtual_screen_bounds() -> tuple[int, int, int, int]:
    """Return `(left, top, width, height)` of the multi-monitor virtual desktop."""
    if os.name == "nt":
        try:
            u32 = ctypes.windll.user32
            left = int(u32.GetSystemMetrics(76))   # SM_XVIRTUALSCREEN
            top = int(u32.GetSystemMetrics(77))    # SM_YVIRTUALSCREEN
            width = int(u32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
            height = int(u32.GetSystemMetrics(79)) # SM_CYVIRTUALSCREEN
            if width > 0 and height > 0:
                return (left, top, width, height)
        except Exception:
            pass
    return (0, 0, 1920, 1080)


def detect_excluded_app_rects(exclude_apps: Iterable[str]) -> list[tuple[int, int, int, int]]:
    """Find visible desktop window rects matching user-configured `--exclude-app` names."""
    needles = tuple(str(a).strip().lower() for a in (exclude_apps or ()) if str(a).strip())
    if not needles:
        return []
    rects: list[tuple[int, int, int, int]] = []
    for title, rect in _enum_visible_windows():
        low = title.lower()
        if any(n in low for n in needles):
            rects.append(rect)
    return rects


def apply_privacy_masks(
    img: Image.Image,
    *,
    mask_passwords: bool = True,
    exclude_apps: Iterable[str] = (),
    private_app: str = "",
    pw_rects_override: list[tuple[int, int, int, int]] | None = None,
    exclude_rects_override: list[tuple[int, int, int, int]] | None = None,
    app_rects_override: list[tuple[int, int, int, int]] | None = None,
) -> tuple[Image.Image, list[tuple[int, int, int, int]] | None]:
    """Apply password-manager masking, `--exclude-app` masking, and Private One-App masking."""
    out = img.convert("RGB")
    blackout: list[tuple[int, int, int, int]] = []
    if mask_passwords:
        blackout.extend(pw_rects_override if pw_rects_override is not None else detect_password_manager_rects())
    excl = exclude_rects_override if exclude_rects_override is not None else detect_excluded_app_rects(exclude_apps)
    blackout.extend(excl)
    if blackout:
        out = mask_rects_black(out, blackout)

    app_rects: list[tuple[int, int, int, int]] | None = None
    if private_app and private_app.strip():
        app_rects = (
            app_rects_override
            if app_rects_override is not None
            else detect_app_window_rects(private_app.strip())
        )
        out = mask_outside_app(out, app_rects)
    return out, app_rects
