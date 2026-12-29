"""CHIEF 5.0 Zero-Terminal Windows App Launcher & Shortcut Installer.

Eliminates any need to open PowerShell or a terminal to start CHIEF:
- Generates a crisp multi-resolution Windows `.ico` icon (`assets/chief.ico`) directly from
  the Selen Cosmic Glass 3D Orb renderer.
- Creates native windowless `.lnk` shortcuts (pointing to `.venv\\Scripts\\pythonw.exe` with
  `chief.py --minimized`) on:
    1. Windows Start Menu (`%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\CHIEF.lnk`)
    2. User Desktop (`%USERPROFILE%\\Desktop\\CHIEF.lnk`)
- Enables Windows sign-in auto-start (`HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run\\ChiefAssistant`)
  using windowless `pythonw.exe` (or `start_chief.vbs` fallback) so CHIEF starts silently in the
  system tray + floating orb with zero console flash.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

from .always_on import WindowsStartupManager
from .glass_orb import glass_orb_frames

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def generate_chief_ico(out_path: Path, *, theme: str = "selen-glass") -> Path:
    """Render a crisp multi-resolution RGBA `.ico` icon (16..256 px) from the CHIEF 3D Glass Orb."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    base = glass_orb_frames("idle", size=256, n=1, theme=theme, reduced_motion=True)[0].convert("RGBA")
    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
    base.save(out_path, format="ICO", sizes=sizes)
    return out_path


def generate_stop_ico(out_path: Path) -> Path:
    """Render a vivid high-contrast crimson Emergency Stop `.ico` icon (16..256 px) for Windows Taskbar."""
    from PIL import Image, ImageDraw

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # Deep glowing crimson shield circle + crisp white border + bold square STOP symbol
    d.ellipse((10, 10, 246, 246), fill=(220, 38, 38, 255), outline=(254, 202, 202, 255), width=14)
    d.ellipse((28, 28, 228, 228), fill=(185, 28, 28, 255), outline=(251, 113, 133, 210), width=6)
    d.rounded_rectangle((78, 78, 178, 178), radius=18, fill=(255, 248, 248, 255))
    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
    img.save(out_path, format="ICO", sizes=sizes)
    return out_path


def resolve_windowless_python(repo_root: Path) -> Path:
    """Return `.venv\\Scripts\\pythonw.exe` if present, else fallback to `python.exe`."""
    pyw = repo_root / ".venv" / "Scripts" / "pythonw.exe"
    if pyw.is_file():
        return pyw
    py = repo_root / ".venv" / "Scripts" / "python.exe"
    if py.is_file():
        return py
    import sys

    cand = Path(sys.executable).with_name("pythonw.exe")
    return cand if cand.is_file() else Path(sys.executable)


def _create_windows_shortcut(
    lnk_path: Path,
    *,
    target_exe: Path,
    arguments: str,
    working_dir: Path,
    icon_path: Path,
    description: str,
) -> tuple[bool, str]:
    if os.name != "nt":
        return False, "Windows shortcuts require Windows."
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    esc = lambda p: str(p).replace("'", "''")
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{esc(lnk_path)}'); "
        f"$sc.TargetPath = '{esc(target_exe)}'; "
        f"$sc.Arguments = '{esc(arguments)}'; "
        f"$sc.WorkingDirectory = '{esc(working_dir)}'; "
        f"$sc.IconLocation = '{esc(icon_path)},0'; "
        f"$sc.Description = '{esc(description)}'; "
        "$sc.WindowStyle = 7; "
        "$sc.Save()"
    )
    try:
        p = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=_CREATE_NO_WINDOW,
        )
        if p.returncode == 0 and lnk_path.is_file():
            return True, str(lnk_path)
        return False, (p.stderr or p.stdout or "Failed to create shortcut").strip()
    except Exception as exc:
        return False, str(exc)


def resolve_windows_desktop_dir() -> Path:
    """Resolve the real visible Windows Desktop folder (handles OneDrive Desktop redirection cleanly)."""
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as k:
                raw, _ = winreg.QueryValueEx(k, "Desktop")
                exp = os.path.expandvars(str(raw or "").strip())
                if exp and Path(exp).is_dir():
                    return Path(exp)
        except Exception:
            pass
    return Path.home() / "Desktop"


def install_zero_terminal_launchers(
    *,
    repo_root: Path | None = None,
    desktop_dir: Path | None = None,
    start_menu_dir: Path | None = None,
    enable_autostart: bool = True,
) -> dict[str, Any]:
    """Install Desktop & Start Menu zero-terminal shortcuts + Windows login auto-start."""
    root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parent.parent
    ico_path = generate_chief_ico(root / "assets" / "chief.ico")
    stop_ico_path = generate_stop_ico(root / "assets" / "chief_stop.ico")
    pyw = resolve_windowless_python(root)
    chief_py = root / "chief.py"
    args = f'"{chief_py}" --minimized'
    stop_args = f'"{chief_py}" stop'

    desk = Path(desktop_dir) if desktop_dir is not None else resolve_windows_desktop_dir()
    if start_menu_dir is not None:
        smenu = Path(start_menu_dir)
    else:
        appdata = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
        smenu = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs"

    desk_lnk = desk / "CHIEF.lnk"
    menu_lnk = smenu / "CHIEF.lnk"
    desk_stop_lnk = desk / "CHIEF Emergency Stop.lnk"
    menu_stop_lnk = smenu / "CHIEF Emergency Stop.lnk"

    ok_desk, desk_info = _create_windows_shortcut(
        desk_lnk,
        target_exe=pyw,
        arguments=args,
        working_dir=root,
        icon_path=ico_path,
        description="CHIEF 5.0 Always-On Personal AI Assistant (Windowless)",
    )
    ok_menu, menu_info = _create_windows_shortcut(
        menu_lnk,
        target_exe=pyw,
        arguments=args,
        working_dir=root,
        icon_path=ico_path,
        description="CHIEF 5.0 Always-On Personal AI Assistant (Windowless)",
    )
    ok_dstop, dstop_info = _create_windows_shortcut(
        desk_stop_lnk,
        target_exe=pyw,
        arguments=stop_args,
        working_dir=root,
        icon_path=stop_ico_path,
        description="CHIEF 5.0 Emergency Stop (Pin to Taskbar for 1-Click Stop)",
    )
    ok_mstop, mstop_info = _create_windows_shortcut(
        menu_stop_lnk,
        target_exe=pyw,
        arguments=stop_args,
        working_dir=root,
        icon_path=stop_ico_path,
        description="CHIEF 5.0 Emergency Stop (Pin to Taskbar for 1-Click Stop)",
    )

    startup_res: dict[str, Any] = {"ok": True, "enabled": False, "skipped": True}
    if enable_autostart:
        sm = WindowsStartupManager(repo_root=root)
        startup_res = sm.set_enabled(True, start_minimized=True, method="registry")

    return {
        "ok": ok_desk and ok_menu and ok_dstop and ok_mstop and (bool(startup_res.get("ok")) if enable_autostart else True),
        "icon_path": str(ico_path),
        "stop_icon_path": str(stop_ico_path),
        "windowless_python": str(pyw),
        "desktop_shortcut": {"ok": ok_desk, "path": desk_info},
        "start_menu_shortcut": {"ok": ok_menu, "path": menu_info},
        "desktop_stop_shortcut": {"ok": ok_dstop, "path": dstop_info},
        "start_menu_stop_shortcut": {"ok": ok_mstop, "path": mstop_info},
        "autostart": startup_res,
    }
