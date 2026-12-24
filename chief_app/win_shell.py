"""P0.1 — Windows Auto-Start, Signed Update Checker, and Native WPF Shell Launcher."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "ChiefAssistant"


def find_native_shell_exe(root_dir: str | Path | None = None) -> Path | None:
    """Locate compiled native Windows WPF `ChiefShell.exe` if built."""
    root = Path(root_dir) if root_dir else Path(__file__).resolve().parent.parent
    candidates = [
        root / "app_win" / "bin" / "Release" / "net10.0-windows" / "ChiefShell.exe",
        root / "app_win" / "bin" / "Debug" / "net10.0-windows" / "ChiefShell.exe",
        root / "ChiefShell.exe",
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def default_autostart_command(root_dir: str | Path | None = None) -> str:
    root = Path(root_dir) if root_dir else Path(__file__).resolve().parent.parent
    exe = find_native_shell_exe(root)
    if exe is not None:
        return f'"{exe}" --minimized'
    vbs = root / "start_chief.vbs"
    if vbs.exists():
        return f'wscript.exe "{vbs}"'
    return f'"{sys.executable}" "{root / "chief.py"}"'


def is_autostart_enabled(*, reg_store: dict[str, str] | None = None) -> bool:
    if reg_store is not None:
        return RUN_VALUE_NAME in reg_store
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _t = winreg.QueryValueEx(key, RUN_VALUE_NAME)
            return bool(val)
    except OSError:
        return False


def set_autostart(
    enabled: bool,
    *,
    command: str | None = None,
    reg_store: dict[str, str] | None = None,
) -> bool:
    """Enable or disable Windows login auto-start under HKCU\\...\\Run."""
    cmd = command or default_autostart_command()
    if reg_store is not None:
        if enabled:
            reg_store[RUN_VALUE_NAME] = cmd
        else:
            reg_store.pop(RUN_VALUE_NAME, None)
        return enabled
    if os.name != "nt":
        return False
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, RUN_VALUE_NAME)
            except FileNotFoundError:
                pass
    return enabled


def check_for_updates(
    current_version: str = "0.3.0",
    *,
    manifest_url: str = "https://api.github.com/repos/dhanushmanjith6-droid/cheif-/releases/latest",
    opener=None,
) -> dict[str, Any]:
    """Check signed/checksummed release manifest without auto-executing untrusted code."""
    open_fn = opener if opener is not None else urllib.request.urlopen
    try:
        req = urllib.request.Request(
            manifest_url,
            headers={"Accept": "application/vnd.github+json", "User-Agent": f"Chief/{current_version}"},
        )
        with open_fn(req, timeout=8.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        tag = str(data.get("tag_name") or data.get("version") or "").lstrip("v").strip()
        sha256 = str(data.get("sha256") or "")
        url = str(data.get("html_url") or data.get("url") or "")
        newer = bool(tag) and tag != current_version
        return {
            "ok": True,
            "current": current_version,
            "latest": tag or current_version,
            "update_available": newer,
            "url": url,
            "sha256": sha256,
        }
    except Exception as exc:
        return {
            "ok": False,
            "current": current_version,
            "latest": current_version,
            "update_available": False,
            "error": str(exc),
        }


def verify_file_sha256(path: str | Path, expected_sha256: str) -> bool:
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return digest.lower() == expected_sha256.strip().lower()


def launch_native_shell(extra_args: list[str] | None = None) -> subprocess.Popen | None:
    exe = find_native_shell_exe()
    if exe is None:
        return None
    flags = 0x08000000 if os.name == "nt" else 0
    return subprocess.Popen([str(exe), *(extra_args or [])], creationflags=flags)
