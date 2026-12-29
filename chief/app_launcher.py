"""CHIEF 5.0 Phases 2–3 — Native 7-Source Windows App Resolver & Adaptive Readiness Waiter.

Eliminates unwanted browser/Google search fallbacks for explicit Windows desktop applications
and replaces fixed sleeps (`0.45s` / `2.0s`) with bounded, cancellable PID + window readiness polling.

Discovery order (7 native Windows sources):
1. Existing running process / visible application window
2. Windows App Paths registry (`HKCU` / `HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths`)
3. Microsoft Office Click-to-Run installation registry + standard Office16 paths
4. Installed application Uninstall registry (`DisplayIcon` / `InstallLocation`)
5. Windows Start Menu `.lnk` shortcuts (`ProgramData` + `AppData`)
6. Microsoft Store / UWP app registrations (`shell:AppsFolder\\<AUMID>`)
7. Known executable paths & `PATH` (`shutil.which`)

If an explicit Windows desktop application is not installed, returns `error_code="APP_NOT_INSTALLED"`
instead of silently opening Google Search or a browser tab.
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

_APP_EXE_ALIASES: dict[str, tuple[str, ...]] = {
    "powerpoint": ("POWERPNT.EXE",),
    "microsoft powerpoint": ("POWERPNT.EXE",),
    "ms powerpoint": ("POWERPNT.EXE",),
    "ppt": ("POWERPNT.EXE",),
    "word": ("WINWORD.EXE",),
    "microsoft word": ("WINWORD.EXE",),
    "ms word": ("WINWORD.EXE",),
    "excel": ("EXCEL.EXE",),
    "microsoft excel": ("EXCEL.EXE",),
    "ms excel": ("EXCEL.EXE",),
    "outlook": ("OUTLOOK.EXE",),
    "chrome": ("chrome.exe",),
    "google chrome": ("chrome.exe",),
    "edge": ("msedge.exe",),
    "microsoft edge": ("msedge.exe",),
    "vscode": ("Code.exe",),
    "vs code": ("Code.exe",),
    "visual studio code": ("Code.exe",),
    "paint": ("mspaint.exe",),
    "ms paint": ("mspaint.exe",),
    "mspaint": ("mspaint.exe",),
    "notepad": ("notepad.exe",),
    "calculator": ("calc.exe",),
    "calc": ("calc.exe",),
    "spotify": ("Spotify.exe",),
    "whatsapp": ("WhatsApp.exe",),
    "file explorer": ("explorer.exe",),
    "explorer": ("explorer.exe",),
    "terminal": ("wt.exe", "powershell.exe"),
    "windows terminal": ("wt.exe",),
    "powershell": ("powershell.exe",),
    "cmd": ("cmd.exe",),
}

_OFFICE_EXES: dict[str, str] = {
    "powerpoint": "POWERPNT.EXE",
    "microsoft powerpoint": "POWERPNT.EXE",
    "ms powerpoint": "POWERPNT.EXE",
    "ppt": "POWERPNT.EXE",
    "word": "WINWORD.EXE",
    "microsoft word": "WINWORD.EXE",
    "ms word": "WINWORD.EXE",
    "excel": "EXCEL.EXE",
    "microsoft excel": "EXCEL.EXE",
    "ms excel": "EXCEL.EXE",
    "outlook": "OUTLOOK.EXE",
}

_WINDOW_TITLE_HINTS: dict[str, tuple[str, ...]] = {
    "powerpoint": ("powerpoint",),
    "microsoft powerpoint": ("powerpoint",),
    "word": ("word",),
    "microsoft word": ("word",),
    "excel": ("excel",),
    "microsoft excel": ("excel",),
    "chrome": ("chrome",),
    "google chrome": ("chrome",),
    "edge": ("edge",),
    "microsoft edge": ("edge",),
    "vs code": ("visual studio code",),
    "vscode": ("visual studio code",),
    "visual studio code": ("visual studio code",),
    "paint": ("paint",),
    "ms paint": ("paint",),
    "notepad": ("notepad",),
    "calculator": ("calculator",),
    "spotify": ("spotify",),
    "whatsapp": ("whatsapp",),
    "terminal": ("windows powershell", "powershell", "terminal", "command prompt"),
}

_KNOWN_DESKTOP_APP_PATHS: dict[str, tuple[str, ...]] = {
    "chrome": (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ),
    "google chrome": (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ),
    "edge": (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ),
    "microsoft edge": (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ),
    "vs code": (
        r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe",
        r"C:\Program Files\Microsoft VS Code\Code.exe",
        r"D:\Microsoft VS Code\Code.exe",
    ),
    "vscode": (
        r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe",
        r"C:\Program Files\Microsoft VS Code\Code.exe",
        r"D:\Microsoft VS Code\Code.exe",
    ),
    "spotify": (
        r"%APPDATA%\Spotify\Spotify.exe",
    ),
    "notepad": (r"C:\Windows\System32\notepad.exe",),
    "paint": (r"C:\Windows\System32\mspaint.exe",),
    "ms paint": (r"C:\Windows\System32\mspaint.exe",),
    "calculator": (r"C:\Windows\System32\calc.exe",),
    "file explorer": (r"C:\Windows\explorer.exe",),
    "explorer": (r"C:\Windows\explorer.exe",),
}


@dataclass(frozen=True)
class AppResolutionResult:
    found: bool
    app_name: str
    source: str = ""  # running_process | app_paths_registry | office_c2r | uninstall_registry | start_menu | store_uwp | known_exe | path
    executable: str = ""
    launch_args: tuple[str, ...] = ()
    process_names: tuple[str, ...] = ()
    existing_hwnd: int = 0
    existing_pid: int = 0
    error_code: str = ""
    message: str = ""


@dataclass
class AppLaunchResult:
    ok: bool
    app_name: str
    source: str = ""
    executable: str = ""
    pid: int = 0
    hwnd: int = 0
    window_title: str = ""
    focused: bool = False
    already_running: bool = False
    elapsed_ms: float = 0.0
    error_code: str = ""  # APP_NOT_INSTALLED | LAUNCH_FAILED | LAUNCH_TIMEOUT | UNRESPONSIVE | ACCESS_DENIED | CANCELLED
    message: str = ""
    status_updates: list[str] = field(default_factory=list)


def normalize_desktop_app_name(target: str) -> str:
    clean = " ".join(str(target or "").strip().split())
    clean = re.sub(r"\s+(?:desktop(?:\s+app(?:lication)?)?|windows\s+app|app|application)$", "", clean, flags=re.I).strip()
    return clean


def _lookup_app_paths_registry(exe_names: tuple[str, ...]) -> str:
    if os.name != "nt" or not exe_names:
        return ""
    try:
        import winreg
    except Exception:
        return ""
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for exe in exe_names:
            subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}"
            try:
                with winreg.OpenKey(hive, subkey) as k:
                    val, _ = winreg.QueryValueEx(k, "")
                    cand = os.path.expandvars(str(val or "").strip().strip('"'))
                    if cand and os.path.isfile(cand):
                        return cand
            except OSError:
                continue
    return ""


def _lookup_office_c2r(low_name: str) -> str:
    exe = _OFFICE_EXES.get(low_name, "")
    if not exe or os.name != "nt":
        return ""
    candidates: list[Path] = []
    try:
        import winreg

        for sub in (
            r"SOFTWARE\Microsoft\Office\ClickToRun\Configuration",
            r"SOFTWARE\WOW6432Node\Microsoft\Office\ClickToRun\Configuration",
        ):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, sub) as k:
                    for val_name in ("InstallationPath", "ClientFolder"):
                        try:
                            base, _ = winreg.QueryValueEx(k, val_name)
                            if base:
                                bp = Path(str(base))
                                candidates.extend([bp / "root" / "Office16" / exe, bp / "Office16" / exe, bp / exe])
                        except OSError:
                            pass
            except OSError:
                continue
    except Exception:
        pass
    for pf in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
        if pf:
            candidates.extend(
                [
                    Path(pf) / "Microsoft Office" / "root" / "Office16" / exe,
                    Path(pf) / "Microsoft Office" / "Office16" / exe,
                    Path(pf) / "Microsoft Office" / "Office15" / exe,
                ]
            )
    for c in candidates:
        if c.is_file():
            return str(c)
    return ""


def _lookup_uninstall_registry(low_name: str) -> str:
    if os.name != "nt" or len(low_name) < 3:
        return ""
    try:
        import winreg
    except Exception:
        return ""
    roots = (
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    for hive, sub in roots:
        try:
            with winreg.OpenKey(hive, sub) as parent:
                count = winreg.QueryInfoKey(parent)[0]
                for i in range(count):
                    try:
                        cname = winreg.EnumKey(parent, i)
                        with winreg.OpenKey(parent, cname) as item:
                            dname = ""
                            try:
                                dname = str(winreg.QueryValueEx(item, "DisplayName")[0] or "")
                            except OSError:
                                continue
                            if low_name not in dname.lower():
                                continue
                            try:
                                dicon = str(winreg.QueryValueEx(item, "DisplayIcon")[0] or "").strip()
                                exe_cand = dicon.split(",")[0].strip().strip('"')
                                if exe_cand.lower().endswith(".exe") and os.path.isfile(exe_cand):
                                    return exe_cand
                            except OSError:
                                pass
                            try:
                                iloc = str(winreg.QueryValueEx(item, "InstallLocation")[0] or "").strip().strip('"')
                                if iloc and os.path.isdir(iloc):
                                    for fp in Path(iloc).glob("*.exe"):
                                        if low_name.replace(" ", "") in fp.stem.lower().replace(" ", ""):
                                            return str(fp)
                            except OSError:
                                pass
                    except OSError:
                        continue
        except OSError:
            continue
    return ""


def _lookup_start_menu_shortcut(clean_name: str) -> str:
    if os.name != "nt":
        return ""
    try:
        from .pc_tools import find_start_menu_shortcut

        lnk = find_start_menu_shortcut(clean_name)
        if lnk is not None and Path(lnk).is_file():
            return str(lnk)
    except Exception:
        pass
    return ""


def _lookup_store_uwp(clean_name: str) -> str:
    if os.name != "nt":
        return ""
    try:
        from .pc_tools import find_uwp_appid

        return str(find_uwp_appid(clean_name) or "")
    except Exception:
        return ""


def _find_window_for_process_or_title(
    *,
    pid: int = 0,
    process_names: tuple[str, ...] = (),
    title_hints: tuple[str, ...] = (),
) -> tuple[int, str, int]:
    """Return `(hwnd, title, owner_pid)` for a visible top-level window matching PID, process, or title."""
    if os.name != "nt":
        return 0, "", 0
    u32 = ctypes.windll.user32
    wanted_procs = {p.lower() for p in process_names if p}
    pid_to_proc: dict[int, str] = {}
    if wanted_procs:
        try:
            import psutil

            for pr in psutil.process_iter(["pid", "name"]):
                nm = str(pr.info.get("name") or "").lower()
                if nm in wanted_procs:
                    pid_to_proc[int(pr.info["pid"])] = nm
        except Exception:
            pass

    best: list[tuple[int, int, str, int]] = []  # (score, hwnd, title, wpid)

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(hwnd, _lp):
        if not u32.IsWindowVisible(hwnd):
            return True
        n = u32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        u32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value.strip()
        if not title:
            return True
        tlow = title.lower()
        if tlow in ("chief", "chief hud", "chief neon glass menu", "chief settings"):
            return True
        wpid = ctypes.c_ulong(0)
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        own_pid = int(wpid.value)
        score = 0
        if pid and own_pid == pid:
            score += 100
        if own_pid in pid_to_proc:
            score += 75
        if any(h in tlow for h in title_hints):
            score += 50
        if score > 0:
            best.append((score, int(hwnd), title, own_pid))
        return True

    try:
        u32.EnumWindows(_cb, 0)
    except Exception:
        return 0, "", 0
    if not best:
        return 0, "", 0
    best.sort(key=lambda x: x[0], reverse=True)
    _, hwnd, title, own_pid = best[0]
    return hwnd, title, own_pid


def _is_window_unresponsive(hwnd: int) -> bool:
    if os.name != "nt" or not hwnd:
        return False
    try:
        return bool(ctypes.windll.user32.IsHungAppWindow(int(hwnd)))
    except Exception:
        return False


def _focus_hwnd_safe(hwnd: int) -> bool:
    if os.name != "nt" or not hwnd:
        return False
    try:
        u32 = ctypes.windll.user32
        if u32.IsIconic(hwnd):
            u32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            u32.ShowWindow(hwnd, 5)  # SW_SHOW
        return bool(u32.SetForegroundWindow(hwnd))
    except Exception:
        return False


def resolve_windows_app(
    target: str,
    *,
    check_running: bool = True,
    uwp_finder: Callable[[str], str | None] | None = None,
    shortcut_finder: Callable[[str], Any] | None = None,
    which_fn: Callable[[str], str | None] | None = None,
) -> AppResolutionResult:
    """Resolve an installed Windows desktop application across all 7 native sources (never returns a web search)."""
    clean = normalize_desktop_app_name(target)
    if not clean:
        return AppResolutionResult(False, "", error_code="APP_NOT_INSTALLED", message="Empty application name.")
    low = clean.lower()
    exe_names = _APP_EXE_ALIASES.get(low, (f"{low}.exe",) if " " not in low else ())
    title_hints = _WINDOW_TITLE_HINTS.get(low, (low,))

    # 1) Existing running process / visible application window
    if check_running and os.name == "nt":
        ehwnd, etitle, epid = _find_window_for_process_or_title(process_names=exe_names, title_hints=title_hints)
        if ehwnd:
            return AppResolutionResult(
                found=True,
                app_name=clean,
                source="running_process",
                executable=etitle,
                process_names=exe_names,
                existing_hwnd=ehwnd,
                existing_pid=epid,
                message=f"{clean} is already running.",
            )

    # 2) Windows App Paths registry
    reg_exe = _lookup_app_paths_registry(exe_names)
    if reg_exe:
        return AppResolutionResult(True, clean, source="app_paths_registry", executable=reg_exe, launch_args=(reg_exe,), process_names=exe_names or (Path(reg_exe).name,))

    # 3) Microsoft Office Click-to-Run installation paths
    c2r_exe = _lookup_office_c2r(low)
    if c2r_exe:
        return AppResolutionResult(True, clean, source="office_c2r", executable=c2r_exe, launch_args=(c2r_exe,), process_names=(Path(c2r_exe).name,))

    # 4) Installed application Uninstall registry
    uninst_exe = _lookup_uninstall_registry(low)
    if uninst_exe:
        return AppResolutionResult(True, clean, source="uninstall_registry", executable=uninst_exe, launch_args=(uninst_exe,), process_names=(Path(uninst_exe).name,))

    # 5) Start Menu `.lnk` shortcuts
    lnk_obj = shortcut_finder(clean) if shortcut_finder is not None else _lookup_start_menu_shortcut(clean)
    lnk = str(lnk_obj) if lnk_obj and Path(str(lnk_obj)).is_file() else ""
    if lnk:
        return AppResolutionResult(True, clean, source="start_menu", executable=lnk, launch_args=(lnk,), process_names=exe_names)

    # 6) Microsoft Store / UWP app registrations
    aumid = str(uwp_finder(clean) or "") if uwp_finder is not None else _lookup_store_uwp(clean)
    if aumid:
        return AppResolutionResult(
            True,
            clean,
            source="store_uwp",
            executable=f"shell:AppsFolder\\{aumid}",
            launch_args=("explorer.exe", f"shell:AppsFolder\\{aumid}"),
            process_names=exe_names,
        )

    # 7) Known executable paths & PATH (`shutil.which`)
    for raw_p in _KNOWN_DESKTOP_APP_PATHS.get(low, ()):
        exp = os.path.expandvars(raw_p)
        if exp and os.path.isfile(exp):
            return AppResolutionResult(True, clean, source="known_exe", executable=exp, launch_args=(exp,), process_names=(Path(exp).name,))
    _which = which_fn or shutil.which
    for cand in exe_names or (low, f"{low}.exe"):
        w = _which(cand)
        if w:
            return AppResolutionResult(True, clean, source="path", executable=w, launch_args=(w,), process_names=(Path(w).name,))

    return AppResolutionResult(
        found=False,
        app_name=clean,
        error_code="APP_NOT_INSTALLED",
        message=f"APP_NOT_INSTALLED: Desktop application '{clean}' was not found on this Windows PC.",
    )


def launch_and_wait_ready(
    target: str,
    *,
    timeout_s: float = 12.0,
    focus: bool = True,
    cancel_event: threading.Event | None = None,
    on_status: Callable[[str], None] | None = None,
    popen_fn: Callable[..., Any] | None = None,
    startfile_fn: Callable[[str], Any] | None = None,
    window_finder: Callable[..., tuple[int, str, int]] | None = None,
    focus_fn: Callable[[int], bool] | None = None,
    unresponsive_fn: Callable[[int], bool] | None = None,
    resolver_fn: Callable[..., AppResolutionResult] | None = None,
) -> AppLaunchResult:
    """Resolve, launch, and adaptively wait until the Windows desktop application window is ready."""
    t0 = time.monotonic()
    clean = normalize_desktop_app_name(target)
    display = clean.title() if clean.islower() else clean
    updates: list[str] = []

    def _emit(msg: str) -> None:
        updates.append(msg)
        if on_status is not None:
            try:
                on_status(msg)
            except Exception:
                pass

    if cancel_event is not None and cancel_event.is_set():
        return AppLaunchResult(False, clean, error_code="CANCELLED", message=f"Launch of {display} cancelled.", status_updates=updates)

    resolve = resolver_fn or resolve_windows_app
    res = resolve(clean, check_running=True)
    if not res.found:
        msg = res.message or f"APP_NOT_INSTALLED: '{display}' is not installed on this PC."
        _emit(msg)
        return AppLaunchResult(
            ok=False,
            app_name=clean,
            error_code=res.error_code or "APP_NOT_INSTALLED",
            message=msg,
            elapsed_ms=round((time.monotonic() - t0) * 1000.0, 1),
            status_updates=updates,
        )

    focus_cb = focus_fn or _focus_hwnd_safe
    unresp_cb = unresponsive_fn or _is_window_unresponsive
    finder_cb = window_finder or _find_window_for_process_or_title

    # Already running -> verify responsiveness and focus cleanly
    if res.source == "running_process" and res.existing_hwnd:
        if unresp_cb(res.existing_hwnd):
            msg = f"{display} is currently unresponsive."
            _emit(msg)
            return AppLaunchResult(
                ok=False,
                app_name=clean,
                source=res.source,
                pid=res.existing_pid,
                hwnd=res.existing_hwnd,
                window_title=res.executable,
                already_running=True,
                error_code="UNRESPONSIVE",
                message=msg,
                elapsed_ms=round((time.monotonic() - t0) * 1000.0, 1),
                status_updates=updates,
            )
        focused = focus_cb(res.existing_hwnd) if focus else False
        _emit(f"{display} ready.")
        return AppLaunchResult(
            ok=True,
            app_name=clean,
            source="focused_existing",
            executable=res.executable,
            pid=res.existing_pid,
            hwnd=res.existing_hwnd,
            window_title=res.executable,
            focused=focused,
            already_running=True,
            elapsed_ms=round((time.monotonic() - t0) * 1000.0, 1),
            message=f"{display} ready (already running).",
            status_updates=updates,
        )

    _emit(f"Launching {display}...")
    spawned_pid = 0
    proc_obj: Any = None
    try:
        if res.source == "start_menu":
            sf = startfile_fn or getattr(os, "startfile", None)
            if sf is None:
                raise RuntimeError("os.startfile unavailable")
            sf(res.executable)
        else:
            pf = popen_fn or subprocess.Popen
            proc_obj = pf(list(res.launch_args or (res.executable,)))
            spawned_pid = int(getattr(proc_obj, "pid", 0) or 0)
    except PermissionError as exc:
        msg = f"Access denied launching {display}: {exc}"
        _emit(msg)
        return AppLaunchResult(False, clean, source=res.source, executable=res.executable, error_code="ACCESS_DENIED", message=msg, elapsed_ms=round((time.monotonic() - t0) * 1000.0, 1), status_updates=updates)
    except FileNotFoundError as exc:
        msg = f"APP_NOT_INSTALLED: Executable missing for {display}: {exc}"
        _emit(msg)
        return AppLaunchResult(False, clean, source=res.source, executable=res.executable, error_code="APP_NOT_INSTALLED", message=msg, elapsed_ms=round((time.monotonic() - t0) * 1000.0, 1), status_updates=updates)
    except Exception as exc:
        msg = f"Failed to launch {display}: {exc}"
        _emit(msg)
        return AppLaunchResult(False, clean, source=res.source, executable=res.executable, error_code="LAUNCH_FAILED", message=msg, elapsed_ms=round((time.monotonic() - t0) * 1000.0, 1), status_updates=updates)

    _emit(f"Waiting for {display}...")
    title_hints = _WINDOW_TITLE_HINTS.get(clean.lower(), (clean.lower(),))
    deadline = time.monotonic() + max(0.3, float(timeout_s))
    poll_s = 0.06
    hwnd = 0
    wtitle = ""
    owner_pid = spawned_pid

    while time.monotonic() < deadline:
        if cancel_event is not None and cancel_event.is_set():
            msg = f"Cancelled while waiting for {display}."
            _emit(msg)
            return AppLaunchResult(False, clean, source=res.source, executable=res.executable, pid=spawned_pid, error_code="CANCELLED", message=msg, elapsed_ms=round((time.monotonic() - t0) * 1000.0, 1), status_updates=updates)

        # Check immediate non-zero exit (ignore explorer.exe/launcher wrappers that hand off PID)
        if proc_obj is not None and res.source not in ("store_uwp", "start_menu"):
            rc = proc_obj.poll()
            if rc is not None and rc != 0:
                msg = f"{display} exited unexpectedly (code {rc})."
                _emit(msg)
                return AppLaunchResult(False, clean, source=res.source, executable=res.executable, pid=spawned_pid, error_code="LAUNCH_FAILED", message=msg, elapsed_ms=round((time.monotonic() - t0) * 1000.0, 1), status_updates=updates)

        hwnd, wtitle, found_pid = finder_cb(pid=spawned_pid, process_names=res.process_names, title_hints=title_hints)
        if hwnd:
            owner_pid = found_pid or spawned_pid
            if unresp_cb(hwnd):
                msg = f"{display} window became unresponsive during startup."
                _emit(msg)
                return AppLaunchResult(False, clean, source=res.source, executable=res.executable, pid=owner_pid, hwnd=hwnd, window_title=wtitle, error_code="UNRESPONSIVE", message=msg, elapsed_ms=round((time.monotonic() - t0) * 1000.0, 1), status_updates=updates)
            focused = focus_cb(hwnd) if focus else False
            _emit(f"{display} ready.")
            return AppLaunchResult(
                ok=True,
                app_name=clean,
                source=res.source,
                executable=res.executable,
                pid=owner_pid,
                hwnd=hwnd,
                window_title=wtitle,
                focused=focused,
                elapsed_ms=round((time.monotonic() - t0) * 1000.0, 1),
                message=f"{display} ready.",
                status_updates=updates,
            )
        time.sleep(poll_s)
        poll_s = min(0.22, poll_s * 1.35)

    msg = f"{display} launch timed out after {timeout_s:.1f}s (no visible main window detected)."
    _emit(msg)
    return AppLaunchResult(
        ok=False,
        app_name=clean,
        source=res.source,
        executable=res.executable,
        pid=spawned_pid,
        error_code="LAUNCH_TIMEOUT",
        message=msg,
        elapsed_ms=round((time.monotonic() - t0) * 1000.0, 1),
        status_updates=updates,
    )
