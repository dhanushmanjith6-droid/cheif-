"""CHIEF 5.0 Phase 6 — Microsoft Office Installation & COM Availability Manager."""

from __future__ import annotations

from typing import Any

from ..digital_twin import detect_office_progids
from .com_worker import OfficeCOMWorker, com_available, get_office_com_worker


class OfficeManager:
    """Detects installed Word, Excel, PowerPoint, Outlook & verifies COM availability cleanly."""

    def __init__(self, *, worker: OfficeCOMWorker | None = None) -> None:
        self.worker = worker or get_office_com_worker()

    def status(self, *, probe_versions: bool = False) -> dict[str, Any]:
        progids = detect_office_progids()
        has_pywin32 = com_available()
        apps: dict[str, dict[str, Any]] = {}
        for name, info in progids.items():
            entry = {
                "installed": bool(info["installed"]),
                "progid": info["progid"],
                "clsid": info["clsid"],
                "com_ready": bool(info["installed"] and has_pywin32),
                "version": "",
            }
            if probe_versions and entry["com_ready"] and name in ("word", "excel", "powerpoint"):
                try:
                    entry["version"] = self._probe_version(info["progid"])
                except Exception as exc:
                    entry["probe_error"] = str(exc)[:120]
            apps[name] = entry
        return {
            "pywin32_installed": has_pywin32,
            "any_office_ready": any(a["com_ready"] for a in apps.values()),
            "apps": apps,
        }

    def _probe_version(self, progid: str) -> str:
        def _job() -> str:
            import win32com.client  # type: ignore

            app = None
            try:
                app = win32com.client.DispatchEx(progid)
                if hasattr(app, "Visible"):
                    try:
                        app.Visible = False
                    except Exception:
                        pass
                return str(getattr(app, "Version", ""))
            finally:
                if app is not None:
                    try:
                        app.Quit()
                    except Exception:
                        pass

        return self.worker.run(_job, timeout_s=30.0)
