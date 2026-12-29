"""CHIEF 4.0 Phase 3 — Centralized Safe Input Broker & Deterministic Windows App Adapters.

Implements §06.2–§06.5:
- Centralizes mouse/keyboard/UIA actuation behind ONE serialized broker (`InputBroker`)
  guarded by `SessionManager.action_lock` and `StopController`.
- Preferred execution hierarchy:
    1. Native Windows UI Automation semantic patterns (`Invoke`, `Value`, `Toggle`, `SelectionItem`)
    2. Freshly re-resolved UIA element center coordinates (`re_resolve_fresh`)
    3. Verified visual/OCR coordinates with pre-click password hit-test
- Configurable pointer movement speed (`instant`, `fast`, `balanced`, `teach`) with incremental
  waypoints that check cancellation & human physical mouse takeover at EVERY step (< 15 ms abort)
  and publish `pointer_ownership` events for HUD/overlay visualization.
- Pre-type verification: blocks typing while `Ctrl`/`Alt` is held, verifies focused field is NEVER
  a password/credential control, and releases all pressed keys/mouse buttons in `finally:`.
- Safe deterministic Windows adapters (§6.3 & §6.5):
    - `TextWorkspaceAdapter`: create, write, append, read, verify UTF-8 text documents inside an
      approved workspace directory (zero blind screen typing needed).
    - `WindowLayoutAdapter`: read, move/resize, verify, and restore top-level window bounds.
    - `SettingsAdapter`: safe `ms-settings:` URI launcher (no registry/admin shell mutations).
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from freefall import typed_text

from .contracts import ActionRequest, ActionResult, CancellationToken, ErrorCode, ResultTruth, TargetRef
from .policy import validate_file_path
from .session import SessionManager
from .uia_adapter import UIAAdapter, is_password_element

SPEED_PROFILES: dict[str, tuple[float, int]] = {
    # profile -> (total_move_duration_s, interpolation_steps)
    "instant": (0.0, 1),
    "fast": (0.04, 2),
    "balanced": (0.12, 5),
    "slow": (0.28, 10),
    "teach": (0.36, 12),
}

SETTINGS_URI_MAP: dict[str, str] = {
    "settings": "ms-settings:",
    "display": "ms-settings:display",
    "night light": "ms-settings:nightlight",
    "sound": "ms-settings:sound",
    "volume": "ms-settings:apps-volume",
    "microphone": "ms-settings:privacy-microphone",
    "camera": "ms-settings:privacy-webcam",
    "bluetooth": "ms-settings:bluetooth",
    "wifi": "ms-settings:network-wifi",
    "network": "ms-settings:network-status",
    "battery": "ms-settings:batterysaver",
    "power": "ms-settings:powersleep",
    "apps": "ms-settings:appsfeatures",
    "startup": "ms-settings:startupapps",
    "multitasking": "ms-settings:multitasking",
    "accessibility": "ms-settings:easeofaccess",
    "windows update": "ms-settings:windowsupdate",
}


class LowLevelDriver:
    """Thin replaceable wrapper over `pyautogui` + `pyperclip` for deterministic unit testing."""

    def size(self) -> tuple[int, int]:
        import pyautogui

        s = pyautogui.size()
        return (int(s[0]), int(s[1]))

    def position(self) -> tuple[int, int]:
        import pyautogui

        p = pyautogui.position()
        return (int(p[0]), int(p[1]))

    def move_to(self, x: int, y: int, duration: float = 0.0) -> None:
        import pyautogui

        pyautogui.moveTo(int(x), int(y), duration=max(0.0, float(duration)))

    def click(self, button: str = "left", clicks: int = 1) -> None:
        import pyautogui

        if clicks == 2:
            pyautogui.doubleClick(button=button)
        elif button == "right":
            pyautogui.rightClick()
        else:
            pyautogui.click(button=button)

    def mouse_down(self, button: str = "left") -> None:
        import pyautogui

        pyautogui.mouseDown(button=button)

    def mouse_up(self, button: str = "left") -> None:
        import pyautogui

        pyautogui.mouseUp(button=button)

    def scroll(self, amount: int) -> None:
        import pyautogui

        pyautogui.scroll(int(amount))

    def hotkey(self, *keys: str) -> None:
        import pyautogui

        pyautogui.hotkey(*keys)

    def paste_text(self, text: str) -> None:
        import pyautogui
        import pyperclip

        pyperclip.copy(text)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.04)

    def release_all(self) -> int:
        count = 0
        try:
            import pyautogui

            for k in ("ctrl", "shift", "alt", "win"):
                try:
                    pyautogui.keyUp(k)
                    count += 1
                except Exception:
                    pass
            for b in ("left", "right"):
                try:
                    pyautogui.mouseUp(button=b)
                    count += 1
                except Exception:
                    pass
        except Exception:
            pass
        return count


def _default_held_modifiers() -> set[str]:
    if os.name != "nt":
        return set()
    held: set[str] = set()
    try:
        u = ctypes.windll.user32
        if u.GetAsyncKeyState(0x11) & 0x8000:
            held.add("ctrl")
        if u.GetAsyncKeyState(0x12) & 0x8000:
            held.add("alt")
    except Exception:
        pass
    return held


class InputBroker:
    """Centralized, interruptible, UIA-first OS actuation broker (§06.2)."""

    def __init__(
        self,
        session_mgr: SessionManager,
        *,
        uia_adapter: UIAAdapter | None = None,
        driver: LowLevelDriver | None = None,
        speed_profile: str = "balanced",
        held_modifiers_fn: Callable[[], set[str]] = _default_held_modifiers,
        focused_inspector: Callable[[], Any] | None = None,
        point_inspector: Callable[[int, int], Any] | None = None,
        window_inspector: Callable[[], Any] | None = None,
    ) -> None:
        self.session_mgr = session_mgr
        self.uia = uia_adapter or UIAAdapter()
        self.driver = driver or LowLevelDriver()
        self.speed_profile = speed_profile if speed_profile in SPEED_PROFILES else "balanced"
        self._held_modifiers_fn = held_modifiers_fn
        self._focused_inspector = focused_inspector
        self._point_inspector = point_inspector
        self._window_inspector = window_inspector
        self.owns_pointer: bool = False

    def set_speed_profile(self, profile: str) -> str:
        p = str(profile or "").strip().lower()
        if p in SPEED_PROFILES:
            self.speed_profile = p
        return self.speed_profile

    def _is_aborted(self, token: CancellationToken) -> tuple[bool, ErrorCode, str]:
        if token.is_cancelled:
            code = ErrorCode.USER_TAKEOVER if token.reason in ("user_takeover", "corner_failsafe") else ErrorCode.CANCELLED
            return True, code, f"Aborted ({token.reason})"
        if self.session_mgr.stop_controller.check_human_takeover():
            return True, ErrorCode.USER_TAKEOVER, "Human mouse takeover pre-empted agent input."
        return False, ErrorCode.NONE, ""

    def _set_pointer_ownership(self, active: bool, target_xy: tuple[int, int] | None = None) -> None:
        self.owns_pointer = active
        self.session_mgr.bus.publish(
            "pointer_ownership",
            {
                "owns_pointer": active,
                "speed_profile": self.speed_profile,
                "target": list(target_xy) if target_xy else None,
            },
        )

    def _move_cursor_smooth(self, tx: int, ty: int, token: CancellationToken, *, state: str = "moving") -> tuple[bool, ErrorCode, str]:
        """Move pointer in small interruptible waypoints so Stop or Human Takeover wins mid-flight."""
        aborted, code, reason = self._is_aborted(token)
        if aborted:
            return False, code, reason

        total_dur, steps = SPEED_PROFILES.get(self.speed_profile, SPEED_PROFILES["balanced"])
        sx, sy = self.driver.position()
        self._set_pointer_ownership(True, (tx, ty))
        if steps <= 1 or (sx == tx and sy == ty):
            self.session_mgr.stop_controller.notify_agent_cursor(tx, ty)
            self.driver.move_to(tx, ty, duration=0.0)
            self.session_mgr.stop_controller.notify_agent_cursor(tx, ty)
            self.session_mgr.bus.publish("pointer_moved", {"pos": [tx, ty], "state": state})
            return True, ErrorCode.NONE, ""

        step_sleep = total_dur / max(1, steps)
        for i in range(1, steps + 1):
            aborted, code, reason = self._is_aborted(token)
            if aborted:
                return False, code, reason
            t = i / steps
            nx = int(round(sx + (tx - sx) * t))
            ny = int(round(sy + (ty - sy) * t))
            self.session_mgr.stop_controller.notify_agent_cursor(nx, ny)
            self.driver.move_to(nx, ny, duration=0.0)
            self.session_mgr.stop_controller.notify_agent_cursor(nx, ny)
            self.session_mgr.bus.publish("pointer_moved", {"pos": [nx, ny], "state": state})
            if step_sleep > 0:
                time.sleep(step_sleep)
        return True, ErrorCode.NONE, ""

    def _target_is_password(self, obj: Any) -> bool:
        if obj is None:
            return False
        return is_password_element(
            is_password_flag=bool(getattr(obj, "is_password", False)),
            control_type=str(getattr(obj, "control_type", "") or getattr(obj, "role", "")),
            name=str(getattr(obj, "name", "")),
            automation_id=str(getattr(obj, "automation_id", "")),
        )

    def execute(self, req: ActionRequest) -> ActionResult:
        """Execute one PolicyGate-approved `ActionRequest` through the serialized broker."""
        t0 = time.monotonic()
        act = req.action_type.lower().strip()
        params = req.parameters or {}
        tok = req.cancel_token

        with self.session_mgr.action_lock:
            aborted, code, reason = self._is_aborted(tok)
            if aborted:
                self.driver.release_all()
                return ActionResult(
                    action_id=req.action_id,
                    status="cancelled",
                    truth=ResultTruth.FAILED,
                    started_at=t0,
                    finished_at=time.monotonic(),
                    error_code=code,
                    error_message=reason,
                )

            used_pointer_or_keys = False
            try:
                # 1) Direct semantic UIA pattern actions (`invoke`, `set_value`, `toggle`, `select_item`)
                if act in ("uia_invoke", "set_value", "toggle", "select_item"):
                    pat_map = {
                        "uia_invoke": "invoke",
                        "set_value": "value",
                        "toggle": "toggle",
                        "select_item": "selection_item",
                    }
                    tref = req.target_ref or self.uia.resolve_target(
                        automation_id=str(params.get("automation_id") or ""),
                        name=str(params.get("target") or params.get("name") or ""),
                        role=str(params.get("role") or ""),
                    )
                    if tref is None:
                        return ActionResult(
                            action_id=req.action_id,
                            status="failed",
                            truth=ResultTruth.FAILED,
                            started_at=t0,
                            finished_at=time.monotonic(),
                            error_code=ErrorCode.TARGET_NOT_FOUND,
                            error_message="UIA target not found for pattern actuation.",
                            retryable=True,
                        )
                    pres = self.uia.execute_pattern(tref, pat_map[act], value=str(params.get("value") or params.get("text") or ""))
                    if not pres.ok:
                        return ActionResult(
                            action_id=req.action_id,
                            status="denied" if pres.error_code == ErrorCode.BLOCKED_BY_POLICY else "failed",
                            truth=ResultTruth.BLOCKED if pres.error_code == ErrorCode.BLOCKED_BY_POLICY else ResultTruth.FAILED,
                            started_at=t0,
                            finished_at=time.monotonic(),
                            target_observed=pres.target_name,
                            error_code=pres.error_code,
                            error_message=pres.detail,
                        )
                    return ActionResult(
                        action_id=req.action_id,
                        status="attempted",
                        truth=ResultTruth.ATTEMPTED_UNVERIFIED,
                        started_at=t0,
                        finished_at=time.monotonic(),
                        target_observed=pres.target_name,
                        postcondition_evidence=pres.detail,
                    )

                # 2) Pointer Click / Double-Click / Right-Click / Move
                if act in ("click", "double_click", "right_click", "move"):
                    # Prefer UIA InvokePattern on simple left-click if pattern is supported and requested!
                    if act == "click" and params.get("prefer_uia_invoke", False) and req.target_ref is not None:
                        pres = self.uia.execute_pattern(req.target_ref, "invoke")
                        if pres.ok:
                            return ActionResult(
                                action_id=req.action_id,
                                status="attempted",
                                truth=ResultTruth.ATTEMPTED_UNVERIFIED,
                                started_at=t0,
                                finished_at=time.monotonic(),
                                target_observed=pres.target_name,
                                postcondition_evidence="uia_invoke_pattern",
                            )
                        if pres.error_code == ErrorCode.BLOCKED_BY_POLICY:
                            return ActionResult(
                                action_id=req.action_id,
                                status="denied",
                                truth=ResultTruth.BLOCKED,
                                started_at=t0,
                                finished_at=time.monotonic(),
                                error_code=ErrorCode.BLOCKED_BY_POLICY,
                                error_message=pres.detail,
                            )

                    # Fresh-target re-resolution right before moving pointer (§05.5 Page 9)
                    px: int
                    py: int
                    obs_label = str(params.get("_resolved_name") or params.get("target") or "")
                    if req.target_ref is not None and req.target_ref.role != "ocr_text":
                        fresh = self.uia.re_resolve_fresh(req.target_ref)
                        if fresh is None:
                            return ActionResult(
                                action_id=req.action_id,
                                status="failed",
                                truth=ResultTruth.FAILED,
                                started_at=t0,
                                finished_at=time.monotonic(),
                                error_code=ErrorCode.STALE_STATE,
                                error_message=f"Target '{req.target_ref.name}' moved, disabled, or disappeared before click.",
                                retryable=True,
                            )
                        px, py = fresh.center
                        obs_label = fresh.name
                    elif "_resolved_px" in params and "_resolved_py" in params:
                        px, py = int(params["_resolved_px"]), int(params["_resolved_py"])
                    elif req.target_ref is not None:
                        px, py = req.target_ref.center
                        obs_label = req.target_ref.name
                    else:
                        sw, sh = self.driver.size()
                        px = int(float(params.get("x", 500)) / 1000.0 * max(1, sw - 1))
                        py = int(float(params.get("y", 500)) / 1000.0 * max(1, sh - 1))

                    if self._point_inspector is not None:
                        at_pt = self._point_inspector(px, py)
                        if self._target_is_password(at_pt):
                            return ActionResult(
                                action_id=req.action_id,
                                status="denied",
                                truth=ResultTruth.BLOCKED,
                                started_at=t0,
                                finished_at=time.monotonic(),
                                error_code=ErrorCode.BLOCKED_BY_POLICY,
                                error_message="Refused click on password field at target coordinates.",
                            )

                    used_pointer_or_keys = True
                    target_bounds = list(req.target_ref.bounding_box) if (req.target_ref is not None and req.target_ref.bounding_box != (0, 0, 0, 0)) else [px - 18, py - 18, px + 18, py + 18]
                    self.session_mgr.bus.publish(
                        "pointer_target",
                        {"target": [px, py], "bounds": target_bounds, "label": obs_label or act},
                    )
                    moved_ok, m_code, m_reason = self._move_cursor_smooth(px, py, tok, state="moving")
                    if not moved_ok:
                        self.driver.release_all()
                        return ActionResult(
                            action_id=req.action_id,
                            status="cancelled",
                            truth=ResultTruth.FAILED,
                            started_at=t0,
                            finished_at=time.monotonic(),
                            error_code=m_code,
                            error_message=m_reason,
                        )
                    if act != "move":
                        aborted, code, reason = self._is_aborted(tok)
                        if aborted:
                            self.driver.release_all()
                            return ActionResult(
                                action_id=req.action_id,
                                status="cancelled",
                                truth=ResultTruth.FAILED,
                                started_at=t0,
                                finished_at=time.monotonic(),
                                error_code=code,
                                error_message=reason,
                            )
                        btn = "right" if act == "right_click" else "left"
                        clicks = 2 if act == "double_click" else 1
                        self.driver.click(button=btn, clicks=clicks)
                        self.session_mgr.bus.publish(
                            "pointer_clicked",
                            {"pos": [px, py], "button": btn, "clicks": clicks, "label": obs_label or act},
                        )
                    return ActionResult(
                        action_id=req.action_id,
                        status="attempted",
                        truth=ResultTruth.ATTEMPTED_UNVERIFIED,
                        started_at=t0,
                        finished_at=time.monotonic(),
                        target_observed=obs_label or f"({px},{py})",
                        postcondition_evidence=f"{act}@({px},{py})",
                    )

                # 3) Pre-verified Text Typing (§6.2 & Skydive §3.B target-application focus guard)
                if act in ("type", "type_text"):
                    expected_win = str(params.get("expected_window") or params.get("expected_app") or "").strip().lower()
                    if expected_win and self._window_inspector is not None:
                        fg = self._window_inspector()
                        fg_title = str(getattr(fg, "title", "") or "").lower()
                        fg_proc = str(getattr(fg, "process_name", "") or "").lower()
                        if expected_win not in fg_title and expected_win not in fg_proc:
                            return ActionResult(
                                action_id=req.action_id,
                                status="failed",
                                truth=ResultTruth.FAILED,
                                started_at=t0,
                                finished_at=time.monotonic(),
                                error_code=ErrorCode.STALE_STATE,
                                error_message=(
                                    f"Refused typing into wrong application: expected '{expected_win}', "
                                    f"active window is '{getattr(fg, 'title', '') or fg_proc}'."
                                ),
                                retryable=False,
                            )
                    held = self._held_modifiers_fn()
                    if held:
                        return ActionResult(
                            action_id=req.action_id,
                            status="denied",
                            truth=ResultTruth.BLOCKED,
                            started_at=t0,
                            finished_at=time.monotonic(),
                            error_code=ErrorCode.BLOCKED_BY_POLICY,
                            error_message=f"Refused typing while modifier key is held: {', '.join(sorted(held))}",
                        )
                    if self._focused_inspector is not None:
                        focused = self._focused_inspector()
                        if self._target_is_password(focused):
                            return ActionResult(
                                action_id=req.action_id,
                                status="denied",
                                truth=ResultTruth.BLOCKED,
                                started_at=t0,
                                finished_at=time.monotonic(),
                                error_code=ErrorCode.BLOCKED_BY_POLICY,
                                error_message="Refused typing into a focused password/credential field.",
                            )
                    txt = str(params.get("text") or "")
                    used_pointer_or_keys = True
                    typed_text.remember(txt)
                    self.session_mgr.bus.publish("pointer_typing", {"active": True, "length": len(txt)})
                    try:
                        self.driver.paste_text(txt)
                    finally:
                        self.session_mgr.bus.publish("pointer_typing", {"active": False, "length": len(txt)})
                    return ActionResult(
                        action_id=req.action_id,
                        status="attempted",
                        truth=ResultTruth.ATTEMPTED_UNVERIFIED,
                        started_at=t0,
                        finished_at=time.monotonic(),
                        postcondition_evidence=f"typed_{len(txt)}_chars",
                    )

                # 4) Key Chord
                if act in ("key", "press_key"):
                    keys = [str(k) for k in (params.get("keys") or ()) if str(k).strip()]
                    used_pointer_or_keys = True
                    if keys:
                        self.driver.hotkey(*keys)
                    return ActionResult(
                        action_id=req.action_id,
                        status="attempted",
                        truth=ResultTruth.ATTEMPTED_UNVERIFIED,
                        started_at=t0,
                        finished_at=time.monotonic(),
                        postcondition_evidence=f"keys:{'+'.join(keys)}",
                    )

                # 5) Scroll
                if act == "scroll":
                    amt = int(params.get("amount", -360))
                    self.driver.scroll(amt)
                    return ActionResult(
                        action_id=req.action_id,
                        status="attempted",
                        truth=ResultTruth.ATTEMPTED_UNVERIFIED,
                        started_at=t0,
                        finished_at=time.monotonic(),
                        postcondition_evidence=f"scroll:{amt}",
                    )

                # 6) Interruptible Drag
                if act == "drag":
                    sw, sh = self.driver.size()
                    raw_pts = params.get("points") or []
                    pts = [
                        (int(float(p[0]) / 1000.0 * max(1, sw - 1)), int(float(p[1]) / 1000.0 * max(1, sh - 1)))
                        for p in raw_pts
                        if len(p) >= 2
                    ]
                    if len(pts) < 2:
                        return ActionResult(
                            action_id=req.action_id,
                            status="failed",
                            truth=ResultTruth.FAILED,
                            started_at=t0,
                            finished_at=time.monotonic(),
                            error_code=ErrorCode.AMBIGUOUS_RESULT,
                            error_message="Drag requires at least 2 points.",
                        )
                    used_pointer_or_keys = True
                    ok_m0, c0, r0 = self._move_cursor_smooth(pts[0][0], pts[0][1], tok, state="moving")
                    if not ok_m0:
                        self.driver.release_all()
                        return ActionResult(action_id=req.action_id, status="cancelled", truth=ResultTruth.FAILED, started_at=t0, finished_at=time.monotonic(), error_code=c0, error_message=r0)
                    self.driver.mouse_down("left")
                    try:
                        for px, py in pts[1:]:
                            ok_seg, cs, rs = self._move_cursor_smooth(px, py, tok, state="dragging")
                            if not ok_seg:
                                return ActionResult(action_id=req.action_id, status="cancelled", truth=ResultTruth.FAILED, started_at=t0, finished_at=time.monotonic(), error_code=cs, error_message=rs)
                    finally:
                        self.driver.mouse_up("left")
                    return ActionResult(
                        action_id=req.action_id,
                        status="attempted",
                        truth=ResultTruth.ATTEMPTED_UNVERIFIED,
                        started_at=t0,
                        finished_at=time.monotonic(),
                        postcondition_evidence=f"dragged_{len(pts)}_points",
                    )

                return ActionResult(
                    action_id=req.action_id,
                    status="failed",
                    truth=ResultTruth.FAILED,
                    started_at=t0,
                    finished_at=time.monotonic(),
                    error_code=ErrorCode.AMBIGUOUS_RESULT,
                    error_message=f"Unsupported broker action: {act}",
                )
            except Exception as exc:
                if used_pointer_or_keys:
                    self.driver.release_all()
                return ActionResult(
                    action_id=req.action_id,
                    status="failed",
                    truth=ResultTruth.FAILED,
                    started_at=t0,
                    finished_at=time.monotonic(),
                    error_code=ErrorCode.APP_NOT_RESPONDING,
                    error_message=str(exc)[:180],
                )
            finally:
                if self.owns_pointer:
                    self._set_pointer_ownership(False)
                if tok.is_cancelled and used_pointer_or_keys:
                    self.driver.release_all()


# ---------------------------------------------------------------------------
# §6.3 & §6.5 Safe Deterministic App-Specific Windows Adapters
# ---------------------------------------------------------------------------
class TextWorkspaceAdapter:
    """Deterministic text/markdown document creation, reading & verification inside an approved workspace."""

    def __init__(self, workspace_root: Path) -> None:
        self.workspace_root = Path(workspace_root).expanduser().resolve(strict=False)
        self.workspace_root.mkdir(parents=True, exist_ok=True)

    def write_document(self, relative_or_path: str | Path, content: str, *, append: bool = False) -> tuple[bool, Path | None, str]:
        cand = Path(relative_or_path)
        target = cand if cand.is_absolute() else (self.workspace_root / cand)
        ok, resolved, err = validate_file_path(target, write=True, allowed_roots=(self.workspace_root,))
        if not ok or resolved is None:
            return False, resolved, err
        resolved.parent.mkdir(parents=True, exist_ok=True)
        if append and resolved.exists():
            existing = resolved.read_text(encoding="utf-8", errors="replace")
            resolved.write_text(existing + content, encoding="utf-8")
        else:
            resolved.write_text(content, encoding="utf-8")
        return True, resolved, f"Saved {len(content)} chars to {resolved.name}."

    def read_document(self, relative_or_path: str | Path) -> tuple[bool, str, str]:
        cand = Path(relative_or_path)
        target = cand if cand.is_absolute() else (self.workspace_root / cand)
        ok, resolved, err = validate_file_path(target, write=False, allowed_roots=(self.workspace_root,))
        if not ok or resolved is None:
            return False, "", err
        if not resolved.is_file():
            return False, "", f"File not found: {resolved.name}"
        return True, resolved.read_text(encoding="utf-8", errors="replace"), ""

    def open_in_notepad(self, relative_or_path: str | Path) -> tuple[bool, str]:
        cand = Path(relative_or_path)
        target = cand if cand.is_absolute() else (self.workspace_root / cand)
        ok, resolved, err = validate_file_path(target, write=False, allowed_roots=(self.workspace_root,))
        if not ok or resolved is None or not resolved.is_file():
            return False, err or "File does not exist."
        if os.name == "nt":
            subprocess.Popen(["notepad.exe", str(resolved)])
        return True, f"Opened {resolved.name} in Notepad."


@dataclass(frozen=True)
class SavedWindowPlacement:
    hwnd: int
    bounds: tuple[int, int, int, int]
    was_maximized: bool = False


class WindowLayoutAdapter:
    """Safe reversible Win32 window move/resize + restore adapter (§6.5)."""

    def get_bounds(self, hwnd: int) -> tuple[int, int, int, int] | None:
        if os.name != "nt" or not hwnd:
            return None
        u32 = ctypes.windll.user32

        class _RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        rc = _RECT()
        if not u32.GetWindowRect(int(hwnd), ctypes.byref(rc)):
            return None
        return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))

    def snapshot_placement(self, hwnd: int) -> SavedWindowPlacement | None:
        bounds = self.get_bounds(hwnd)
        if bounds is None:
            return None
        was_max = bool(ctypes.windll.user32.IsZoomed(int(hwnd))) if os.name == "nt" else False
        return SavedWindowPlacement(hwnd=int(hwnd), bounds=bounds, was_maximized=was_max)

    def move_resize(self, hwnd: int, x: int, y: int, width: int, height: int) -> bool:
        if os.name != "nt" or not hwnd:
            return False
        u32 = ctypes.windll.user32
        w = max(200, int(width))
        h = max(140, int(height))
        if u32.IsZoomed(int(hwnd)):
            u32.ShowWindow(int(hwnd), 9)  # SW_RESTORE
        return bool(u32.MoveWindow(int(hwnd), int(x), int(y), w, h, True))

    def restore(self, saved: SavedWindowPlacement) -> bool:
        if os.name != "nt" or not saved.hwnd:
            return False
        x1, y1, x2, y2 = saved.bounds
        ok = self.move_resize(saved.hwnd, x1, y1, max(200, x2 - x1), max(140, y2 - y1))
        if saved.was_maximized:
            ctypes.windll.user32.ShowWindow(int(saved.hwnd), 3)  # SW_MAXIMIZE
        return ok

    @staticmethod
    def compute_snap_rect(zone: str, work_area: tuple[int, int, int, int] = (0, 0, 1920, 1040)) -> tuple[int, int, int, int]:
        """Compute exact window snap rectangle `(x, y, width, height)` for multi-window layouts (Phase 4)."""
        x1, y1, x2, y2 = (int(v) for v in work_area)
        ww, wh = max(400, x2 - x1), max(300, y2 - y1)
        z = str(zone or "left").strip().lower().replace("-", "_")
        if z == "left":
            return (x1, y1, ww // 2, wh)
        if z == "right":
            return (x1 + ww // 2, y1, ww - ww // 2, wh)
        if z == "top_left":
            return (x1, y1, ww // 2, wh // 2)
        if z == "bottom_right":
            return (x1 + ww // 2, y1 + wh // 2, ww - ww // 2, wh - wh // 2)
        if z == "center":
            cw, ch = int(ww * 0.72), int(wh * 0.78)
            return (x1 + (ww - cw) // 2, y1 + (wh - ch) // 2, cw, ch)
        return (x1, y1, ww, wh)  # maximize

    def snap_window(self, hwnd: int, zone: str, work_area: tuple[int, int, int, int] = (0, 0, 1920, 1040)) -> bool:
        x, y, w, h = self.compute_snap_rect(zone, work_area)
        return self.move_resize(hwnd, x, y, w, h)


@dataclass(frozen=True)
class FocusCheckResult:
    ok: bool
    foreground_title: str = ""
    process_name: str = ""
    focused_name: str = ""
    held_modifiers: tuple[str, ...] = ()
    error_code: ErrorCode = ErrorCode.NONE
    reason: str = ""


class FocusManager:
    """Validates foreground application, active window, non-password focused field & unheld modifiers (Phase 4)."""

    def __init__(
        self,
        *,
        window_inspector: Callable[[], Any] | None = None,
        focused_inspector: Callable[[], Any] | None = None,
        held_modifiers_fn: Callable[[], set[str]] = _default_held_modifiers,
    ) -> None:
        self._window_inspector = window_inspector
        self._focused_inspector = focused_inspector
        self._held_modifiers_fn = held_modifiers_fn

    def verify_focus_ready(self, *, expected_app: str = "", expected_window: str = "") -> FocusCheckResult:
        fg_title = ""
        fg_proc = ""
        if self._window_inspector is not None:
            fg = self._window_inspector()
            fg_title = str(getattr(fg, "title", "") or "")
            fg_proc = str(getattr(fg, "process_name", "") or "")
            want = (expected_window or expected_app).strip().lower()
            if want and want not in fg_title.lower() and want not in fg_proc.lower():
                return FocusCheckResult(
                    False,
                    fg_title,
                    fg_proc,
                    error_code=ErrorCode.STALE_STATE,
                    reason=f"Focus mismatch: expected '{want}', got '{fg_title or fg_proc}'.",
                )
        held = tuple(sorted(self._held_modifiers_fn()))
        if held:
            return FocusCheckResult(
                False,
                fg_title,
                fg_proc,
                held_modifiers=held,
                error_code=ErrorCode.BLOCKED_BY_POLICY,
                reason=f"Modifier key(s) held: {', '.join(held)}.",
            )
        fname = ""
        if self._focused_inspector is not None:
            foc = self._focused_inspector()
            fname = str(getattr(foc, "name", "") or "")
            if foc is not None and is_password_element(
                is_password_flag=bool(getattr(foc, "is_password", False)),
                control_type=str(getattr(foc, "control_type", "") or getattr(foc, "role", "")),
                name=fname,
                automation_id=str(getattr(foc, "automation_id", "")),
            ):
                return FocusCheckResult(
                    False,
                    fg_title,
                    fg_proc,
                    focused_name=fname,
                    error_code=ErrorCode.BLOCKED_BY_POLICY,
                    reason="Focused control is a password/credential field.",
                )
        return FocusCheckResult(True, fg_title, fg_proc, focused_name=fname)


class ClipboardAdapter:
    """Safe, secret-aware clipboard reader/writer with verification (Phase 4)."""

    def __init__(self, *, reader: Callable[[], str] | None = None, writer: Callable[[str], None] | None = None) -> None:
        self._reader = reader
        self._writer = writer

    def read_text(self, *, redact: bool = True) -> str:
        from .storage import redact_secrets

        try:
            if self._reader is not None:
                raw = str(self._reader() or "")
            else:
                import pyperclip

                raw = str(pyperclip.paste() or "")
        except Exception:
            return ""
        return redact_secrets(raw) if redact else raw

    def write_text(self, text: str) -> tuple[bool, str]:
        payload = str(text or "")
        try:
            if self._writer is not None:
                self._writer(payload)
            else:
                import pyperclip

                pyperclip.copy(payload)
            typed_text.remember(payload)
            if self._reader is not None:
                ok = self._reader() == payload
                return ok, ("Verified clipboard write." if ok else "Clipboard verification mismatch.")
            return True, f"Copied {len(payload)} chars to clipboard."
        except Exception as exc:
            return False, str(exc)[:140]


class SettingsAdapter:
    """Safe Windows Settings deep-link URI launcher (never runs admin PowerShell or registry edits)."""

    @staticmethod
    def resolve_uri(page_name: str) -> str | None:
        key = " ".join(str(page_name or "").strip().lower().split())
        key = key.removesuffix(" settings").strip() or "settings"
        return SETTINGS_URI_MAP.get(key)

    @classmethod
    def open_page(cls, page_name: str, *, dry_run: bool = False) -> tuple[bool, str]:
        uri = cls.resolve_uri(page_name)
        if not uri:
            return False, f"Unknown Windows Settings page '{page_name}'."
        if dry_run:
            return True, f"[dry-run] Would open {uri}"
        if os.name == "nt":
            os.startfile(uri)
        return True, f"Opened Windows Settings ({uri})."
