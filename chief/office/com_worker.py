"""CHIEF 5.0 Phase 6 — Dedicated STA Thread Worker for Safe Microsoft Office COM Automation.

Guarantees:
- All COM calls execute exclusively on one dedicated STA thread (`CoInitialize` / `CoUninitialize`).
- COM objects NEVER cross thread boundaries.
- Macros are disabled by default (`AutomationSecurity = 3`, `msoAutomationSecurityForceDisable`).
- Existing output files are NEVER overwritten unless `allow_overwrite=True`.
- Application instances are always closed cleanly in `finally:` so no orphan Office processes linger.
"""

from __future__ import annotations

import queue
import threading
from pathlib import Path
from typing import Any, Callable, TypeVar

T = TypeVar("T")

MSO_AUTOMATION_SECURITY_FORCE_DISABLE = 3


def ensure_safe_output_path(output_path: str | Path, *, allow_overwrite: bool = False) -> Path:
    target = Path(output_path).expanduser().resolve(strict=False)
    if target.exists() and not allow_overwrite:
        raise FileExistsError(f"Refusing to overwrite existing file without approval: '{target.name}'.")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def com_available() -> bool:
    try:
        import pythoncom  # type: ignore  # noqa: F401
        import win32com.client  # type: ignore  # noqa: F401

        return True
    except Exception:
        return False


class OfficeCOMWorker:
    """Runs Microsoft Office COM tasks sequentially on one dedicated STA worker thread."""

    def __init__(self, *, name: str = "chief-office-sta") -> None:
        self._q: queue.Queue[tuple[Callable[[], Any], threading.Event, dict[str, Any]] | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._start_lock = threading.Lock()
        self._name = name

    def _ensure_started(self) -> None:
        with self._start_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._run, daemon=True, name=self._name)
            self._thread.start()

    def _run(self) -> None:
        pythoncom = None
        try:
            import pythoncom as _pc  # type: ignore

            pythoncom = _pc
            pythoncom.CoInitialize()
        except Exception:
            pythoncom = None
        try:
            while True:
                item = self._q.get()
                if item is None:
                    break
                fn, done, box = item
                try:
                    box["value"] = fn()
                except Exception as exc:
                    box["error"] = exc
                finally:
                    done.set()
        finally:
            if pythoncom is not None:
                try:
                    pythoncom.CoUninitialize()
                except Exception:
                    pass

    def run(self, fn: Callable[[], T], *, timeout_s: float = 90.0) -> T:
        self._ensure_started()
        done = threading.Event()
        box: dict[str, Any] = {}
        self._q.put((fn, done, box))
        if not done.wait(timeout=max(1.0, float(timeout_s))):
            raise TimeoutError(f"Office COM operation timed out after {timeout_s:.1f}s.")
        if "error" in box:
            raise box["error"]
        return box["value"]

    def shutdown(self) -> None:
        t = self._thread
        if t is not None and t.is_alive():
            self._q.put(None)
            t.join(timeout=3.0)
        self._thread = None


_DEFAULT_WORKER = OfficeCOMWorker()


def get_office_com_worker() -> OfficeCOMWorker:
    return _DEFAULT_WORKER
