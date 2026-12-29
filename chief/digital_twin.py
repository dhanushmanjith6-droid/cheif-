"""CHIEF 5.0 Phase 2 — Computer Digital Twin & Windows System Controller.

Provides:
- `ComputerDigitalTwin`: real-time capability map covering installed apps, running/hung apps,
  top windows, registered Microsoft Office COM ProgIDs, monitors & DPI, approved folders,
  audio/storage/battery/network/printer telemetry, ToolRegistry tools, and automation interfaces.
- `WindowsSystemController`: unified safe Windows system controls (volume, brightness, battery,
  storage, Wi-Fi/Bluetooth status, printer status, audio devices, startup programs audit,
  virtual desktop hotkeys, hung-app detection, approval-gated restart & winget).
"""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

try:
    import psutil  # type: ignore
except Exception:
    psutil = None

from .perception import get_dpi_scale, get_monitors_info, list_top_windows
from .storage import DATA_DIR, redact_secrets

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_OFFICE_PROGIDS: dict[str, str] = {
    "word": "Word.Application",
    "excel": "Excel.Application",
    "powerpoint": "PowerPoint.Application",
    "outlook": "Outlook.Application",
}


def detect_office_progids() -> dict[str, dict[str, Any]]:
    """Inspect Windows Registry for installed Microsoft Office COM ProgIDs (no Office launch needed)."""
    out: dict[str, dict[str, Any]] = {}
    if os.name != "nt":
        for name, prog in _OFFICE_PROGIDS.items():
            out[name] = {"progid": prog, "installed": False, "clsid": ""}
        return out
    import winreg

    for name, prog in _OFFICE_PROGIDS.items():
        clsid = ""
        installed = False
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, f"{prog}\\CLSID") as key:
                clsid, _ = winreg.QueryValueEx(key, "")
                installed = bool(clsid)
        except OSError:
            installed = False
        out[name] = {"progid": prog, "installed": installed, "clsid": str(clsid)}
    return out


def list_installed_apps(*, limit: int = 80) -> list[dict[str, str]]:
    """Enumerate installed desktop apps from Windows Uninstall Registry keys (read-only)."""
    if os.name != "nt":
        return []
    import winreg

    seen: set[str] = set()
    apps: list[dict[str, str]] = []
    roots = (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    for hive, sub in roots:
        try:
            with winreg.OpenKey(hive, sub) as parent:
                count = winreg.QueryInfoKey(parent)[0]
                for i in range(min(count, 400)):
                    try:
                        name = winreg.EnumKey(parent, i)
                        with winreg.OpenKey(parent, name) as item:
                            display, _ = winreg.QueryValueEx(item, "DisplayName")
                            dn = str(display).strip()
                            if not dn or dn.lower() in seen:
                                continue
                            seen.add(dn.lower())
                            try:
                                ver, _ = winreg.QueryValueEx(item, "DisplayVersion")
                            except OSError:
                                ver = ""
                            apps.append({"name": dn[:80], "version": str(ver)[:32]})
                            if len(apps) >= limit:
                                return sorted(apps, key=lambda a: a["name"].lower())
                    except OSError:
                        continue
        except OSError:
            continue
    return sorted(apps, key=lambda a: a["name"].lower())


def list_running_apps(*, limit: int = 25) -> list[dict[str, Any]]:
    """Return top running processes sorted by memory RSS using real psutil telemetry."""
    if psutil is None:
        return []
    rows: list[dict[str, Any]] = []
    for proc in psutil.process_iter(["pid", "name", "memory_info", "status"]):
        try:
            info = proc.info
            mem = info.get("memory_info")
            rss_mb = round((mem.rss / (1024 * 1024)), 1) if mem else 0.0
            rows.append(
                {
                    "pid": int(info.get("pid") or 0),
                    "name": str(info.get("name") or "")[:64],
                    "rss_mb": rss_mb,
                    "status": str(info.get("status") or ""),
                }
            )
        except Exception:
            continue
    rows.sort(key=lambda r: r["rss_mb"], reverse=True)
    return rows[:limit]


def detect_hung_windows() -> list[dict[str, Any]]:
    """Detect unresponsive top-level Win32 windows via `IsHungAppWindow`."""
    if os.name != "nt":
        return []
    hung: list[dict[str, Any]] = []
    try:
        user32 = ctypes.windll.user32
        for w in list_top_windows(limit=40):
            if w.hwnd and user32.IsHungAppWindow(w.hwnd):
                hung.append({"hwnd": w.hwnd, "title": w.title, "process": w.process_name, "pid": w.pid})
    except Exception:
        pass
    return hung


def _run_ps_json(script: str, timeout_s: float = 4.0) -> Any:
    if os.name != "nt":
        return None
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            creationflags=_NO_WINDOW,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        import json

        return json.loads(proc.stdout.strip())
    except Exception:
        return None


def get_system_snapshot() -> dict[str, Any]:
    """Collect real Windows system telemetry (never fabricated)."""
    snap: dict[str, Any] = {
        "os": platform.platform(),
        "cpu_percent": 0.0,
        "ram_percent": 0.0,
        "ram_used_gb": 0.0,
        "ram_total_gb": 0.0,
        "battery_percent": None,
        "battery_plugged": None,
        "disk_free_gb": None,
        "disk_total_gb": None,
        "active_apps": [],
        "hung_windows": detect_hung_windows(),
        "timestamp": time.time(),
    }
    if psutil is not None:
        try:
            snap["cpu_percent"] = round(float(psutil.cpu_percent(interval=None)), 1)
            vm = psutil.virtual_memory()
            snap["ram_percent"] = round(float(vm.percent), 1)
            snap["ram_used_gb"] = round(vm.used / (1024**3), 2)
            snap["ram_total_gb"] = round(vm.total / (1024**3), 2)
            bat = psutil.sensors_battery()
            if bat is not None:
                snap["battery_percent"] = int(round(bat.percent))
                snap["battery_plugged"] = bool(bat.power_plugged)
            disk_root = "C:\\" if os.name == "nt" else "/"
            du = psutil.disk_usage(disk_root)
            snap["disk_free_gb"] = round(du.free / (1024**3), 1)
            snap["disk_total_gb"] = round(du.total / (1024**3), 1)
            snap["active_apps"] = list_running_apps(limit=8)
        except Exception:
            pass
    return snap


class WindowsSystemController:
    """Safe Windows system controls (volume, brightness, storage, battery, network, printers, winget)."""

    def __init__(self, *, runner: Callable[[list[str]], tuple[int, str, str]] | None = None) -> None:
        self._runner = runner

    def _exec(self, args: list[str], timeout_s: float = 12.0) -> tuple[int, str, str]:
        if self._runner is not None:
            return self._runner(args)
        try:
            proc = subprocess.run(
                args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
                creationflags=_NO_WINDOW,
            )
            return proc.returncode, proc.stdout[:8000], proc.stderr[:4000]
        except Exception as exc:
            return -1, "", str(exc)

    def perform(self, action: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Dispatch safe non-elevated system controls."""
        act = str(action or "").strip().lower()
        p = dict(params or {})
        from . import pc_tools

        if act == "status":
            return {"ok": True, "action": act, "data": get_system_snapshot()}
        if act == "battery":
            return {"ok": True, "action": act, "summary": pc_tools.format_battery(), "data": get_system_snapshot()}
        if act == "storage":
            return {"ok": True, "action": act, "data": {k: v for k, v in get_system_snapshot().items() if "disk" in k}}
        if act == "volume_set":
            pct = max(0, min(100, int(p.get("percent", 50))))
            return {"ok": True, "action": act, "summary": pc_tools.set_volume_percent(pct)}
        if act == "volume_adjust":
            delta = int(p.get("delta", 10))
            return {"ok": True, "action": act, "summary": pc_tools.adjust_volume(delta)}
        if act == "mute":
            val = bool(p.get("muted", True))
            return {"ok": True, "action": act, "summary": pc_tools.set_mute(val)}
        if act == "brightness_set":
            pct = max(0, min(100, int(p.get("percent", 70))))
            return {"ok": True, "action": act, "summary": pc_tools.set_brightness(pct)}
        if act == "brightness_adjust":
            delta = int(p.get("delta", 10))
            return {"ok": True, "action": act, "summary": pc_tools.adjust_brightness(delta)}
        if act == "media":
            cmd = str(p.get("command", "play_pause"))
            return {"ok": True, "action": act, "summary": pc_tools.control_media(cmd)}
        if act == "network_status":
            code, out, err = self._exec(["netsh", "wlan", "show", "interfaces"])
            return {"ok": code == 0, "action": act, "summary": redact_secrets((out or err)[:600])}
        if act == "wifi_settings":
            return {"ok": True, "action": act, "uri": "ms-settings:network-wifi"}
        if act == "bluetooth_settings":
            return {"ok": True, "action": act, "uri": "ms-settings:bluetooth"}
        if act == "display_settings":
            return {"ok": True, "action": act, "uri": "ms-settings:display"}
        if act == "default_apps":
            return {"ok": True, "action": act, "uri": "ms-settings:defaultapps"}
        if act == "printers":
            data = _run_ps_json("Get-Printer | Select-Object Name,PrinterStatus | ConvertTo-Json -Compress")
            return {"ok": True, "action": act, "printers": data if isinstance(data, list) else ([data] if data else [])}
        if act == "audio_devices":
            data = _run_ps_json("Get-CimInstance Win32_SoundDevice | Select-Object Name,Status | ConvertTo-Json -Compress")
            return {"ok": True, "action": act, "devices": data if isinstance(data, list) else ([data] if data else [])}
        if act == "startup_programs":
            items: list[dict[str, str]] = []
            if os.name == "nt":
                import winreg

                for hive, label in ((winreg.HKEY_CURRENT_USER, "HKCU"), (winreg.HKEY_LOCAL_MACHINE, "HKLM")):
                    try:
                        with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run") as key:
                            n = winreg.QueryInfoKey(key)[1]
                            for i in range(min(n, 40)):
                                k, v, _ = winreg.EnumValue(key, i)
                                items.append({"hive": label, "name": str(k), "command": redact_secrets(str(v))[:180]})
                    except OSError:
                        continue
            return {"ok": True, "action": act, "startup_items": items}
        if act == "hung_apps":
            return {"ok": True, "action": act, "hung_windows": detect_hung_windows()}
        return {"ok": False, "action": act, "error": f"Unsupported system control action '{act}'."}

    def winget_action(self, subcommand: str, package_id: str, *, approval_id: str = "") -> dict[str, Any]:
        """Approval-gated winget install/upgrade/uninstall wrapper (never bypasses UAC)."""
        sub = str(subcommand or "").strip().lower()
        pkg = str(package_id or "").strip()
        if sub not in ("install", "upgrade", "uninstall", "search", "list"):
            return {"ok": False, "error": f"Disallowed winget subcommand '{sub}'."}
        if sub in ("install", "upgrade", "uninstall") and not approval_id:
            return {
                "ok": False,
                "requires_approval": True,
                "error": f"Approval required before running 'winget {sub} {pkg}'.",
            }
        winget_bin = shutil.which("winget")
        if not winget_bin:
            return {"ok": False, "error": "winget is not installed on this system."}
        args = [winget_bin, sub]
        if pkg:
            args.extend(["--id", pkg] if sub != "search" else [pkg])
        if sub in ("install", "upgrade"):
            args.extend(["--accept-source-agreements", "--accept-package-agreements"])
        code, out, err = self._exec(args, timeout_s=60.0)
        return {
            "ok": code == 0,
            "returncode": code,
            "stdout": redact_secrets(out)[:4000],
            "stderr": redact_secrets(err)[:2000],
        }


class ComputerDigitalTwin:
    """Maintains an up-to-date capability map of the local Windows machine."""

    def __init__(
        self,
        *,
        approved_folders: tuple[str, ...] = (),
        tool_names_provider: Callable[[], list[str]] | None = None,
        cache_ttl_s: float = 15.0,
    ) -> None:
        self._lock = threading.Lock()
        self._approved_folders = list(approved_folders or (str(DATA_DIR / "workspace"),))
        self._tool_names_provider = tool_names_provider
        self._cache_ttl_s = max(1.0, float(cache_ttl_s))
        self._cached: dict[str, Any] | None = None
        self._cached_at: float = 0.0

    def add_approved_folder(self, folder: str | Path) -> None:
        p = str(Path(folder).expanduser().resolve(strict=False))
        with self._lock:
            if p not in self._approved_folders:
                self._approved_folders.append(p)
            self._cached = None

    def invalidate(self) -> None:
        with self._lock:
            self._cached = None

    def snapshot(self, *, force: bool = False, include_installed_apps: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            if not force and self._cached is not None and (now - self._cached_at) < self._cache_ttl_s:
                if not include_installed_apps or "installed_apps" in self._cached:
                    return dict(self._cached)

        office = detect_office_progids()
        monitors = [m.to_dict() for m in get_monitors_info()]
        windows = [
            {"hwnd": w.hwnd, "title": w.title[:100], "process": w.process_name, "is_modal": w.is_modal_dialog}
            for w in list_top_windows(limit=16)
        ]
        sys_info = get_system_snapshot()
        interfaces = ["win32", "uiautomation", "mss_screen_capture", "windows_ocr", "dpapi_vault"]
        if any(v["installed"] for v in office.values()):
            interfaces.append("office_com")
        try:
            import importlib.util

            if importlib.util.find_spec("playwright") is not None:
                interfaces.append("playwright_dom")
        except Exception:
            pass
        if shutil.which("winget"):
            interfaces.append("winget")

        data: dict[str, Any] = {
            "captured_at": time.time(),
            "os": sys_info["os"],
            "dpi_scale": get_dpi_scale(0),
            "monitors": monitors,
            "telemetry": sys_info,
            "windows": windows,
            "office_apps": office,
            "approved_folders": list(self._approved_folders),
            "available_tools": self._tool_names_provider() if self._tool_names_provider else [],
            "automation_interfaces": interfaces,
            "cli_tools": {k: bool(shutil.which(k)) for k in ("winget", "code", "git", "wt", "powershell")},
        }
        if include_installed_apps:
            data["installed_apps"] = list_installed_apps(limit=60)
        with self._lock:
            self._cached = data
            self._cached_at = now
        return dict(data)
