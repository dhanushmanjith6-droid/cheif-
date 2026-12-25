"""Chief v3.0 Instant Local PC, Telemetry, Weather, Reminders, Memory & Safety Tools.

Mirrors thiruking/ultron-voice's sub-second local fast-path architecture:
- Time, date, identity, battery, CPU/RAM/disk telemetry (~0.02s, zero LLM)
- Live Open-Meteo weather with 10-min cache (zero API key needed)
- Start Menu .lnk shortcut discovery + safe app closing with yes/cancel approval
- Persistent local reminders (with due-reminder polling) and local memory facts
- Conversational Gemini streaming brain for general knowledge & Q&A
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import quote, quote_plus

from .providers import get_http_client, normalize_spec, resolve_key, select_best_model, gemini_fast_generation_config
from .storage import get_data_dir, redact_secrets

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_APP_INDEX_LOCK = threading.Lock()
_APP_LNK_CACHE: dict[str, Path] | None = None
_APP_UWP_CACHE: dict[str, str] | None = None
_APP_CACHE_TS: float = 0.0
_APP_CACHE_TTL: float = 300.0

_WX_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_WX_TTL = 600.0
_LOCK = threading.Lock()

_WMO: dict[int, str] = {
    0: "clear", 1: "mainly clear", 2: "partly cloudy", 3: "overcast",
    45: "fog", 48: "fog", 51: "light drizzle", 53: "drizzle", 55: "heavy drizzle",
    61: "light rain", 63: "rain", 65: "heavy rain", 71: "light snow", 73: "snow",
    75: "heavy snow", 80: "rain showers", 81: "rain showers", 82: "heavy showers",
    95: "thunderstorm", 96: "thunderstorm with hail", 99: "thunderstorm with hail",
}

_PROTECTED_PROCS: frozenset[str] = frozenset(
    {
        "system", "registry", "smss", "csrss", "wininit", "winlogon", "services",
        "lsass", "svchost", "dwm", "explorer", "fontdrvhost", "sihost", "ctfmon",
        "conhost", "audiodg", "memory compression", "python", "pythonw", "node",
        "uv", "ollama", "msmpeng", "chief",
    }
)

_YES_RE = re.compile(
    r"^\s*(?:yes|yeah|yep|yup|ok(?:ay)?|sure|go\s+ahead|confirm(?:ed)?|do\s+it|haan?|ha|ji)\b[\s,.!]*(?:chief|sir|please)?[\s,.!]*$",
    re.I,
)
_NO_RE = re.compile(r"^\s*(?:no|nope|nah|cancel|stop|don'?t|mat|nahi)\b", re.I)

_PENDING_CONFIRM: dict[str, dict[str, Any]] = {}


# ---------------------------------------------------------------------------
# System Telemetry & Start Menu App Discovery
# ---------------------------------------------------------------------------
def get_system_stats() -> dict[str, Any]:
    """Return fast local PC stats (CPU, RAM, disk, battery, top memory apps)."""
    out: dict[str, Any] = {
        "cpu_pct": 0,
        "ram_pct": 0,
        "ram_free_gb": 0.0,
        "disk_free_gb": 0.0,
        "battery_pct": None,
        "power_plugged": None,
        "top_apps": [],
    }
    try:
        disk = shutil.disk_usage("C:\\" if os.name == "nt" else "/")
        out["disk_free_gb"] = round(disk.free / (1024**3), 1)
    except Exception:
        pass
    try:
        import psutil

        out["cpu_pct"] = round(psutil.cpu_percent(interval=None))
        mem = psutil.virtual_memory()
        out["ram_pct"] = round(mem.percent)
        out["ram_free_gb"] = round(mem.available / (1024**3), 1)
        bat = psutil.sensors_battery()
        if bat is not None:
            out["battery_pct"] = round(bat.percent)
            out["power_plugged"] = bool(bat.power_plugged)
        heavy: dict[str, float] = {}
        for p in psutil.process_iter(["name", "memory_info"]):
            try:
                name = (p.info.get("name") or "").removesuffix(".exe")
                mi = p.info.get("memory_info")
                if name and mi is not None:
                    heavy[name] = heavy.get(name, 0.0) + mi.rss / (1024**2)
            except Exception:
                pass
        top = sorted(heavy.items(), key=lambda kv: -kv[1])[:4]
        out["top_apps"] = [{"app": n, "ram_mb": round(mb)} for n, mb in top]
    except Exception:
        pass
    return out


def format_battery() -> str:
    st = get_system_stats()
    if st["battery_pct"] is None:
        return "Battery status is not available on this device, sir."
    state = "charging" if st["power_plugged"] else "on battery"
    return f"Battery is at {st['battery_pct']} percent and {state}."


def format_system_status() -> str:
    st = get_system_stats()
    return (
        f"CPU is at {st['cpu_pct']} percent, RAM is {st['ram_pct']} percent used with "
        f"{st['ram_free_gb']} gigabytes free, and the C drive has {st['disk_free_gb']:.0f} gigabytes free."
    )


def scan_start_menu_shortcuts(*, force_refresh: bool = False) -> dict[str, Path]:
    """Cached Start Menu `.lnk` scan (avoids slow disk walks on every voice command)."""
    global _APP_LNK_CACHE, _APP_CACHE_TS
    if os.name != "nt":
        return {}
    now = time.monotonic()
    with _APP_INDEX_LOCK:
        if not force_refresh and _APP_LNK_CACHE is not None and (now - _APP_CACHE_TS) < _APP_CACHE_TTL:
            return dict(_APP_LNK_CACHE)
    roots = [
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs",
        Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
    ]
    found: dict[str, Path] = {}
    for root in roots:
        try:
            if root.exists():
                for lnk in root.rglob("*.lnk"):
                    found.setdefault(lnk.stem.lower(), lnk)
        except Exception:
            pass
    with _APP_INDEX_LOCK:
        _APP_LNK_CACHE = found
        _APP_CACHE_TS = now
    return dict(found)


def scan_uwp_apps(*, force_refresh: bool = False) -> dict[str, str]:
    """Cached Windows StartApps AUMID catalog (Spotify, WhatsApp, Photos, Settings, Store, etc.)."""
    global _APP_UWP_CACHE
    if os.name != "nt":
        return {}
    with _APP_INDEX_LOCK:
        if not force_refresh and _APP_UWP_CACHE is not None:
            return dict(_APP_UWP_CACHE)
    found: dict[str, str] = {}
    try:
        out = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=_CREATE_NO_WINDOW,
        )
        raw = (out.stdout or "").strip()
        if raw:
            items = json.loads(raw)
            if isinstance(items, dict):
                items = [items]
            for it in items:
                name = str(it.get("Name") or "").strip().lower()
                appid = str(it.get("AppID") or "").strip()
                if name and appid:
                    found.setdefault(name, appid)
    except Exception:
        pass
    with _APP_INDEX_LOCK:
        _APP_UWP_CACHE = found
    return dict(found)


def prewarm_app_index() -> None:
    """Warm both Start Menu shortcuts and UWP AppID index asynchronously at boot."""
    if os.name != "nt":
        return

    def _bg() -> None:
        scan_start_menu_shortcuts()
        scan_uwp_apps()

    threading.Thread(target=_bg, daemon=True, name="chief-app-index").start()


def find_start_menu_shortcut(name: str) -> Path | None:
    key = str(name or "").strip().lower()
    if not key:
        return None
    lnks = scan_start_menu_shortcuts()
    if key in lnks:
        return lnks[key]
    starts = next((p for n, p in lnks.items() if n.startswith(key)), None)
    if starts is not None:
        return starts
    return next((p for n, p in lnks.items() if key in n), None)


def find_uwp_appid(name: str) -> str | None:
    key = str(name or "").strip().lower()
    if not key:
        return None
    apps = scan_uwp_apps()
    if key in apps:
        return apps[key]
    starts = next((aid for n, aid in apps.items() if n.startswith(key)), None)
    if starts is not None:
        return starts
    return next((aid for n, aid in apps.items() if key in n), None)


# ---------------------------------------------------------------------------
# Instant Windows Volume, Mute, Global Media & Brightness Controls
# ---------------------------------------------------------------------------
_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002


def _send_vk(vk_code: int, repeat: int = 1, *, extended: bool = False) -> None:
    if os.name != "nt":
        return
    u32 = ctypes.windll.user32
    down_flags = _KEYEVENTF_EXTENDEDKEY if extended else 0
    up_flags = down_flags | _KEYEVENTF_KEYUP
    for _ in range(max(1, int(repeat))):
        u32.keybd_event(vk_code, 0, down_flags, 0)
        u32.keybd_event(vk_code, 0, up_flags, 0)


def control_media(action: str, active_window: str = "") -> str:
    """Control playing video/audio globally via Win32 System Media Transport keys (YouTube, Spotify, Chrome, VLC)."""
    act = str(action or "").strip().lower()
    win_low = (active_window or "").lower()
    is_yt = "youtube" in win_low and "music.youtube" not in win_low

    if act in ("play_pause", "pause", "resume"):
        # VK_MEDIA_PLAY_PAUSE (0xB3) with EXTENDEDKEY works globally across Chrome, Edge, Spotify, VLC even when unfocused
        _send_vk(0xB3, 1, extended=True)
        return "Toggled play/pause, sir."

    if act == "next":
        if is_yt and os.name == "nt":
            try:
                import pyautogui

                pyautogui.hotkey("shift", "n")
                return "Skipped to the next YouTube video, sir."
            except Exception:
                pass
        _send_vk(0xB0, 1, extended=True)  # VK_MEDIA_NEXT_TRACK
        return "Skipped to the next track, sir."

    if act == "prev":
        if is_yt and os.name == "nt":
            try:
                import pyautogui

                pyautogui.hotkey("shift", "p")
                return "Went to the previous YouTube video, sir."
            except Exception:
                pass
        _send_vk(0xB1, 1, extended=True)  # VK_MEDIA_PREV_TRACK
        return "Returned to the previous track, sir."

    if act == "forward":
        try:
            import pyautogui

            pyautogui.press("l" if is_yt else "right")
        except Exception:
            _send_vk(0x27, 1, extended=True)  # VK_RIGHT
        return "Fast-forwarded, sir."

    if act == "rewind":
        try:
            import pyautogui

            pyautogui.press("j" if is_yt else "left")
        except Exception:
            _send_vk(0x25, 1, extended=True)  # VK_LEFT
        return "Rewound, sir."

    return "Done."


def adjust_volume(direction: str, steps: int = 5) -> str:
    """Zero-latency Win32 volume up/down (each step = 2%, default 5 steps = 10%)."""
    n = max(1, min(25, int(steps)))
    if direction == "up":
        _send_vk(0xAF, n, extended=True)
        return f"Increased volume by {n * 2} percent, sir."
    _send_vk(0xAE, n, extended=True)
    return f"Decreased volume by {n * 2} percent, sir."


def _run_audio_endpoint_ps(body_ps: str) -> str:
    """Use Windows CoreAudio IAudioEndpointVolume (eRender=0) for exact volume% and deterministic mute."""
    if os.name != "nt":
        return ""
    ps = r"""
$code = @"
using System;
using System.Runtime.InteropServices;
[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioEndpointVolume {
    int RegisterControlChangeNotify(IntPtr p); int UnregisterControlChangeNotify(IntPtr p);
    int GetChannelCount(out uint c);
    int SetMasterVolumeLevel(float l, Guid g);
    int SetMasterVolumeLevelScalar(float l, Guid g);
    int GetMasterVolumeLevel(out float l);
    int GetMasterVolumeLevelScalar(out float l);
    int SetChannelVolumeLevel(uint c, float l, Guid g);
    int SetChannelVolumeLevelScalar(uint c, float l, Guid g);
    int GetChannelVolumeLevel(uint c, out float l);
    int GetChannelVolumeLevelScalar(uint c, out float l);
    int SetMute([MarshalAs(UnmanagedType.Bool)] bool b, Guid g);
    int GetMute(out bool b);
}
[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDevice { int Activate(ref Guid iid, int cls, IntPtr p, [MarshalAs(UnmanagedType.IUnknown)] out object o); }
[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumerator { int EnumAudioEndpoints(int f, int s, out IntPtr p); int GetDefaultAudioEndpoint(int f, int r, out IMMDevice d); }
[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumerator {}
public class ChiefAudio {
    static IAudioEndpointVolume Ep() {
        var e = (IMMDeviceEnumerator)(new MMDeviceEnumerator());
        IMMDevice d; e.GetDefaultAudioEndpoint(0, 1, out d);
        var iid = typeof(IAudioEndpointVolume).GUID; object o;
        d.Activate(ref iid, 23, IntPtr.Zero, out o);
        return (IAudioEndpointVolume)o;
    }
    public static int GetVol() { float v; Ep().GetMasterVolumeLevelScalar(out v); return (int)Math.Round(v * 100); }
    public static void SetVol(int p) { var ep = Ep(); ep.SetMute(false, Guid.Empty); ep.SetMasterVolumeLevelScalar(Math.Max(0, Math.Min(100, p)) / 100f, Guid.Empty); }
    public static void SetMute(bool m) { Ep().SetMute(m, Guid.Empty); }
}
"@
Add-Type -TypeDefinition $code -ErrorAction SilentlyContinue | Out-Null
""" + body_ps
    try:
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=_CREATE_NO_WINDOW,
        )
        return (out.stdout or "").strip()
    except Exception:
        return ""


def set_volume_percent(pct: int) -> str:
    target = max(0, min(100, int(pct)))
    if os.name != "nt":
        return f"Set volume to {target} percent."
    res = _run_audio_endpoint_ps(f"[ChiefAudio]::SetVol({target}); Write-Output ([ChiefAudio]::GetVol())")
    if res.isdigit():
        return f"Volume set to {res} percent, sir."
    return f"Volume set to {target} percent, sir."


def set_mute(mute: bool | None = None) -> str:
    """Mute, unmute, or toggle Windows master speaker output cleanly."""
    if os.name != "nt":
        return "Muted." if mute else "Unmuted."
    if mute is None:
        _send_vk(0xAD, 1)
        return "Toggled mute, sir."
    flag = "$true" if mute else "$false"
    res = _run_audio_endpoint_ps(f"[ChiefAudio]::SetMute({flag}); Write-Output 'OK'")
    if res == "OK":
        return "Audio muted, sir." if mute else "Audio unmuted, sir."
    _send_vk(0xAD, 1)
    return "Toggled audio mute, sir."


def set_brightness(pct: int) -> str:
    """Set laptop display brightness (5..100%) via Windows WMI."""
    target = max(5, min(100, int(pct)))
    if os.name != "nt":
        return f"Brightness set to {target} percent."
    ps = (
        f"$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop | Select-Object -First 1; "
        f"Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness -Arguments @{{ Timeout = 1; Brightness = {target} }} | Out-Null; "
        f"Write-Output {target}"
    )
    try:
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=_CREATE_NO_WINDOW,
        )
        if out.returncode == 0 and (out.stdout or "").strip().isdigit():
            return f"Brightness set to {out.stdout.strip()} percent, sir."
    except Exception:
        pass
    return "Your display didn't accept WMI brightness control (external monitors use hardware buttons)."


def adjust_brightness(delta: int) -> str:
    """Increase or decrease laptop display brightness relative to its current level."""
    if os.name != "nt":
        return f"Adjusted brightness by {delta:+d} percent."
    ps = (
        "$cur = (Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction Stop | Select-Object -First 1).CurrentBrightness; "
        f"$nxt = [Math]::Max(5, [Math]::Min(100, [int]$cur + ({int(delta)}))); "
        "$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop | Select-Object -First 1; "
        "Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness -Arguments @{ Timeout = 1; Brightness = $nxt } | Out-Null; "
        "Write-Output $nxt"
    )
    try:
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=_CREATE_NO_WINDOW,
        )
        val = (out.stdout or "").strip()
        if out.returncode == 0 and val.isdigit():
            verb = "Increased" if delta > 0 else "Decreased"
            return f"{verb} brightness to {val} percent, sir."
    except Exception:
        pass
    return "Could not adjust screen brightness on this monitor."


# ---------------------------------------------------------------------------
# Smart Gmail Compose Helper (Pre-filled Draft for Safe Review Before Send)
# ---------------------------------------------------------------------------
_EMAIL_ADDR_RE = re.compile(r"([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})")


def parse_mail_request(text: str) -> dict[str, str]:
    """Extract recipient, subject, and message intent from a spoken/typed mail command."""
    raw = str(text or "").strip()
    to_addr = ""
    m_addr = _EMAIL_ADDR_RE.search(raw)
    if m_addr:
        to_addr = m_addr.group(1)

    cleaned = re.sub(
        r"^(?:please\s+|can\s+you\s+)?(?:send\s+|write\s+|compose\s+|draft\s+)?(?:an?\s+)?(?:e-?mail|mail|gmail)\s*",
        "",
        raw,
        flags=re.I,
    ).strip()

    to_name = ""
    if not to_addr:
        m_to = re.match(r"^to\s+([a-zA-Z0-9 ._-]{2,40}?)(?:\s+(?:about|regarding|for|subject|saying|that|with)\b|$)", cleaned, re.I)
        if m_to:
            to_name = m_to.group(1).strip(" ,.")

    subject = ""
    body = ""
    m_body = re.search(r"\b(?:saying|message|body|that)\s+(.+)$", cleaned, re.I)
    if m_body:
        body = m_body.group(1).strip(" .")
        cleaned_before_body = cleaned[: m_body.start()].strip()
    else:
        cleaned_before_body = cleaned

    m_subj = re.search(r"\b(?:about|regarding|subject|for)\s+(.+)$", cleaned_before_body, re.I)
    if m_subj:
        subject = m_subj.group(1).strip(" ,.")

    if not subject and body:
        subject = " ".join(body.split()[:6]).capitalize()
    elif not subject and cleaned and not to_addr and not to_name:
        subject = cleaned[:64].capitalize()

    return {
        "to": to_addr,
        "to_name": to_name,
        "subject": subject or "Quick Note",
        "body": body,
        "raw": raw,
    }


def build_gmail_compose_url(
    request_text: str,
    *,
    preferred_model: str | None = None,
    ai_draft: bool = True,
) -> tuple[str, dict[str, str]]:
    """Build a pre-filled Gmail compose URL (auto-drafting body when requested; user reviews & sends)."""
    info = parse_mail_request(request_text)
    body = info["body"]
    subject = info["subject"]
    to_target = info["to"]

    if ai_draft and (not body or len(body.split()) <= 5) and (subject != "Quick Note" or info["to_name"] or to_target):
        spec = preferred_model or select_best_model()
        vendor, _ = normalize_spec(spec)
        if vendor != "fake":
            try:
                from .providers import call_with_failover

                draft_prompt = (
                    f"Write a short, polite, clear email body (3-5 lines, plain text, no markdown, no Subject line) "
                    f"for this user request: '{request_text}'. "
                    f"Recipient: {to_target or info['to_name'] or 'Recipient'}. Subject: {subject}."
                )
                drafted, _ = call_with_failover(
                    spec,
                    system_instruction="You write concise, natural plain-text email bodies ready to paste into Gmail. No markdown.",
                    prompt=draft_prompt,
                    fast_mode=True,
                    max_output_tokens=180,
                )
                if drafted and len(drafted.strip()) >= 12:
                    body = drafted.strip()
            except Exception:
                pass
    if not body and subject != "Quick Note":
        greeting = f"Hi {info['to_name']}," if info["to_name"] else "Hi,"
        body = f"{greeting}\n\nWriting regarding {subject}.\n\nBest regards,"

    url = (
        "https://mail.google.com/mail/?view=cm&fs=1"
        f"&to={quote_plus(to_target)}"
        f"&su={quote_plus(subject)}"
        f"&body={quote_plus(body)}"
    )
    info["subject"] = subject
    info["body"] = body
    return url, info


def prepare_close_app(target: str, conv: str = "default") -> str:
    """Prepare a safe confirmation before closing a running user application."""
    try:
        import psutil
    except Exception:
        return "Process control requires psutil."
    want = str(target or "").strip().lower().removesuffix(".exe")
    if not want:
        return "Which app should I close?"
    procs = []
    for p in psutil.process_iter(["name", "username"]):
        try:
            exe = (p.info.get("name") or "").lower().removesuffix(".exe")
            if exe in _PROTECTED_PROCS or not p.info.get("username"):
                continue
            if exe == want or (len(want) >= 4 and want in exe):
                procs.append(p)
        except Exception:
            pass
    if not procs:
        return f"{target} isn't running, or it is a protected Windows app I won't close."
    exe_name = (procs[0].info.get("name") or target).removesuffix(".exe")
    _PENDING_CONFIRM[conv] = {"action": "close_app", "target": want, "display": exe_name, "ts": time.time()}
    return f"I'm about to close {exe_name} ({len(procs)} process{'es' if len(procs) != 1 else ''}). Unsaved work may be lost. Say yes to close it, or cancel."


def check_pending_confirmation(user_text: str, conv: str = "default") -> str | None:
    """Resolve a pending spoken 'yes' / 'cancel' confirmation if one is active."""
    pend = _PENDING_CONFIRM.get(conv)
    if not pend:
        return None
    if time.time() - float(pend.get("ts", 0)) > 45.0:
        _PENDING_CONFIRM.pop(conv, None)
        return None
    if _NO_RE.match(user_text or ""):
        _PENDING_CONFIRM.pop(conv, None)
        return f"Cancelled closing {pend.get('display', 'that')}."
    if _YES_RE.match(user_text or ""):
        _PENDING_CONFIRM.pop(conv, None)
        if pend.get("action") == "close_app":
            return _execute_close_app(str(pend.get("target", "")), str(pend.get("display", "")))
    return None


def _execute_close_app(want: str, display: str) -> str:
    try:
        import psutil

        closed = 0
        for p in psutil.process_iter(["name", "username"]):
            try:
                exe = (p.info.get("name") or "").lower().removesuffix(".exe")
                if exe in _PROTECTED_PROCS or not p.info.get("username"):
                    continue
                if exe == want or (len(want) >= 4 and want in exe):
                    p.terminate()
                    closed += 1
            except Exception:
                pass
        return f"Closed {display} ({closed} process{'es' if closed != 1 else ''})." if closed else f"{display} was already closed."
    except Exception as exc:
        return f"Could not close {display}: {exc}"


# ---------------------------------------------------------------------------
# Live Weather (Open-Meteo, Free, No API Key, 10-min Cache)
# ---------------------------------------------------------------------------
def get_weather(location: str = "") -> str:
    place = str(location or "").strip() or os.getenv("CHIEF_HOME_CITY", "").strip() or "Hyderabad"
    key = place.lower()
    cached = _WX_CACHE.get(key)
    if cached and (time.time() - cached[0]) < _WX_TTL:
        data = cached[1]
    else:
        client = get_http_client()
        if client is None:
            return f"Weather lookup unavailable offline for {place}."
        try:
            geo = client.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": place, "count": 1, "language": "en", "format": "json"},
                timeout=8.0,
            ).json()
            results = geo.get("results") or []
            if not results:
                return f"I couldn't find weather data for {place}."
            loc = results[0]
            wx = client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": loc["latitude"],
                    "longitude": loc["longitude"],
                    "current": "temperature_2m,weather_code",
                    "daily": "temperature_2m_min,temperature_2m_max,precipitation_probability_max",
                    "timezone": "auto",
                    "forecast_days": 1,
                },
                timeout=8.0,
            ).json()
            cur = wx.get("current") or {}
            daily = wx.get("daily") or {}
            data = {
                "name": loc.get("name") or place.title(),
                "temp": round(float(cur.get("temperature_2m", 0))),
                "sky": _WMO.get(int(cur.get("weather_code", 0)), "clear"),
                "min_c": round(float((daily.get("temperature_2m_min") or [0])[0])),
                "max_c": round(float((daily.get("temperature_2m_max") or [0])[0])),
                "rain": (daily.get("precipitation_probability_max") or [None])[0],
            }
            _WX_CACHE[key] = (time.time(), data)
        except Exception:
            return f"I couldn't reach the weather service for {place} right now."
    txt = f"It's {data['temp']} degrees and {data['sky']} in {data['name']}. Today {data['min_c']} to {data['max_c']} degrees"
    if data.get("rain") is not None:
        txt += f", with a {data['rain']} percent chance of rain."
    else:
        txt += "."
    return txt


# ---------------------------------------------------------------------------
# Persistent Local Reminders & Memory Facts
# ---------------------------------------------------------------------------
class ReminderStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (get_data_dir() / "reminders.json")

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _save(self, items: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(items, indent=2), encoding="utf-8")

    def add(self, text: str, due_ts: float, when_label: str) -> dict[str, Any]:
        with _LOCK:
            items = self._load()
            entry = {"text": text.strip(), "due_ts": float(due_ts), "when": when_label, "fired": False}
            items.append(entry)
            self._save(items[-50:])
            return entry

    def active(self) -> list[dict[str, Any]]:
        return [r for r in self._load() if not r.get("fired")]

    def pop_due(self) -> list[dict[str, Any]]:
        now = time.time()
        with _LOCK:
            items = self._load()
            due: list[dict[str, Any]] = []
            changed = False
            for r in items:
                if not r.get("fired") and float(r.get("due_ts", 0)) <= now:
                    r["fired"] = True
                    due.append(r)
                    changed = True
            if changed:
                self._save(items)
            return due


class MemoryStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (get_data_dir() / "memory.json")

    def facts(self, limit: int = 12) -> list[str]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                raw = data.get("facts") or data.get("memories") or []
            elif isinstance(data, list):
                raw = data
            else:
                raw = []
            return [str(x).strip() for x in raw if str(x).strip()][-limit:]
        except Exception:
            return []

    def remember(self, fact: str) -> str:
        clean = redact_secrets(str(fact or "").strip())
        if not clean:
            return "Tell me what you'd like me to remember."
        with _LOCK:
            items = self.facts(limit=40)
            if clean not in items:
                items.append(clean)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"facts": items[-40:]}, indent=2), encoding="utf-8")
        return f"Got it, I'll remember: {clean}."


def parse_and_set_reminder(body: str, store: ReminderStore | None = None) -> str | None:
    st = store or ReminderStore()
    clean = str(body or "").strip(" .!?")
    if not clean:
        return None
    rel = re.search(r"\bin\s+(\d+(?:\.\d+)?)\s*(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h)\b", clean, re.I)
    now = datetime.now()
    if rel:
        amt = float(rel.group(1))
        unit = rel.group(2).lower()
        secs = amt * 3600 if unit.startswith("h") else (amt * 60 if unit.startswith("m") else amt)
        due = now + timedelta(seconds=secs)
        task = re.sub(re.escape(rel.group(0)), "", clean, flags=re.I).strip(" ,.")
        task = re.sub(r"^(?:to|about|that)\s+", "", task, flags=re.I).strip() or "check in"
        when_lbl = due.strftime("%I:%M %p").lstrip("0")
        st.add(task, due.timestamp(), when_lbl)
        return f"Reminder set: {task} at {when_lbl}."
    clock = re.search(r"\b(?:at|by|around)?\s*(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)\b", clean, re.I)
    if clock:
        hr = int(clock.group(1)) % 12
        mn = int(clock.group(2) or 0)
        if clock.group(3).lower().startswith("p"):
            hr += 12
        due = now.replace(hour=hr, minute=mn, second=0, microsecond=0)
        if due <= now:
            due += timedelta(days=1)
        task = (clean[: clock.start()] + clean[clock.end() :]).strip(" ,.")
        task = re.sub(r"^(?:to|about|that)\s+", "", task, flags=re.I).strip() or "reminder"
        when_lbl = due.strftime("%I:%M %p").lstrip("0")
        st.add(task, due.timestamp(), when_lbl)
        return f"Reminder set: {task} at {when_lbl}."
    return None


# ---------------------------------------------------------------------------
# Local Windows File Explorer Open & Search (Never Leaks File Queries to Google)
# ---------------------------------------------------------------------------
_SKIP_SEARCH_DIRS: frozenset[str] = frozenset(
    {
        ".git", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache",
        ".pytest_cache", "appdata", "$recycle.bin", "system volume information",
    }
)

_UNSAFE_EXEC_EXTS: frozenset[str] = frozenset(
    {".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".jse", ".wsf", ".msi", ".scr", ".reg", ".com"}
)


def _special_windows_folders() -> dict[str, Path]:
    home = Path.home()
    onedrive = Path(os.environ.get("OneDrive") or (home / "OneDrive"))
    mapping: dict[str, Path] = {
        "home": home,
        "user": home,
        "user folder": home,
        "desktop": home / "Desktop",
        "downloads": home / "Downloads",
        "download": home / "Downloads",
        "documents": home / "Documents",
        "document": home / "Documents",
        "docs": home / "Documents",
        "pictures": home / "Pictures",
        "photos": home / "Pictures",
        "videos": home / "Videos",
        "movies": home / "Videos",
        "music": home / "Music",
        "onedrive": onedrive,
        "c drive": Path("C:/"),
        "local disk c": Path("C:/"),
        "c:": Path("C:/"),
        "d drive": Path("D:/"),
        "local disk d": Path("D:/"),
        "d:": Path("D:/"),
    }
    # Prefer OneDrive-backed Desktop/Documents if the standard folder is missing
    for key, sub in (("desktop", "Desktop"), ("documents", "Documents"), ("docs", "Documents"), ("pictures", "Pictures")):
        if not mapping[key].exists() and (onedrive / sub).exists():
            mapping[key] = onedrive / sub
    return mapping


def find_local_file_or_folder(
    query: str,
    *,
    search_roots: tuple[Path, ...] | None = None,
    max_depth: int = 3,
    timeout_s: float = 0.55,
) -> Path | None:
    """Fast bounded search across user folders (Desktop, Downloads, Documents, Pictures, Videos, Music, OneDrive)."""
    raw = str(query or "").strip().strip("\"'")
    if not raw:
        return None
    low = raw.lower()
    special = _special_windows_folders()
    if low in special and special[low].exists():
        return special[low]

    direct = Path(os.path.expandvars(raw)).expanduser()
    try:
        if direct.exists():
            return direct
    except Exception:
        pass

    roots: list[Path] = []
    if search_roots is not None:
        roots = [Path(r) for r in search_roots if Path(r).exists()]
    else:
        home = Path.home()
        onedrive = Path(os.environ.get("OneDrive") or (home / "OneDrive"))
        for cand in (
            home / "Desktop",
            onedrive / "Desktop",
            home / "Downloads",
            home / "Documents",
            onedrive / "Documents",
            home / "Pictures",
            onedrive / "Pictures",
            home / "Videos",
            home / "Music",
            home,
        ):
            try:
                if cand.exists() and cand not in roots:
                    roots.append(cand)
            except Exception:
                continue

    q_toks = [t for t in re.findall(r"[a-z0-9]+", low) if len(t) >= 2]
    deadline = time.monotonic() + max(0.08, float(timeout_s))
    best_score = 0
    best_path: Path | None = None

    q_dirs: deque[tuple[Path, int]] = deque((r, 0) for r in roots)
    seen_dirs: set[str] = set()
    while q_dirs and time.monotonic() < deadline:
        cur_dir, depth = q_dirs.popleft()
        key_d = str(cur_dir).lower()
        if key_d in seen_dirs:
            continue
        seen_dirs.add(key_d)
        try:
            with os.scandir(cur_dir) as it:
                for entry in it:
                    if time.monotonic() >= deadline:
                        break
                    ename = entry.name
                    elow = ename.lower()
                    if ename.startswith(".") and not low.startswith("."):
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except Exception:
                        is_dir = False
                    if is_dir and elow in _SKIP_SEARCH_DIRS:
                        continue

                    stem_low = Path(ename).stem.lower()
                    score = 0
                    if elow == low:
                        score = 100
                    elif stem_low == low:
                        score = 95
                    elif elow.startswith(low) and len(low) >= 2:
                        score = 82
                    elif q_toks:
                        e_toks = set(re.findall(r"[a-z0-9]+", elow))
                        hits = sum(1 for t in q_toks if t in e_toks or any(et.startswith(t) for et in e_toks))
                        if hits == len(q_toks):
                            score = 74
                    if score == 0 and len(low) >= 3 and low in elow:
                        score = 62

                    if score > best_score:
                        best_score = score
                        best_path = Path(entry.path)
                        if best_score >= 100:
                            return best_path

                    if is_dir and depth < max_depth and cur_dir != Path.home():
                        q_dirs.append((Path(entry.path), depth + 1))
                    elif is_dir and depth == 0 and cur_dir == Path.home() and elow not in _SKIP_SEARCH_DIRS:
                        # Only descend 1 level from %USERPROFILE% into non-hidden user folders
                        q_dirs.append((Path(entry.path), max_depth))
        except Exception:
            continue
    return best_path


def open_or_search_file_explorer(
    query: str = "",
    *,
    reveal_only: bool = False,
    search_roots: tuple[Path, ...] | None = None,
) -> str:
    """Open Windows File Explorer, open a matched local file/folder, or launch native Explorer search."""
    clean_q = re.sub(
        r"^(?:my\s+|the\s+)?(?:file|files|folder|folders|document|documents|directory)\s+",
        "",
        str(query or "").strip().strip("\"'"),
        flags=re.I,
    )
    clean_q = re.sub(r"\s+(?:file|folder|document|in\s+file\s+explorer|in\s+explorer|in\s+files)$", "", clean_q, flags=re.I).strip()

    if not clean_q or clean_q.lower() in ("file", "files", "folder", "folders", "explorer", "file explorer", "my files"):
        if os.name == "nt":
            subprocess.Popen(["explorer.exe"])
        return "Opened Windows File Explorer, sir."

    match = find_local_file_or_folder(clean_q, search_roots=search_roots)
    if match is not None:
        if os.name == "nt":
            if match.is_dir():
                subprocess.Popen(["explorer.exe", str(match)])
                return f"Opened folder '{match.name}' in File Explorer."
            if reveal_only or match.suffix.lower() in _UNSAFE_EXEC_EXTS:
                subprocess.Popen(["explorer.exe", f"/select,{match}"])
                if match.suffix.lower() in _UNSAFE_EXEC_EXTS and not reveal_only:
                    return f"Highlighted executable '{match.name}' in File Explorer for your safety review, sir."
                return f"Found '{match.name}' and highlighted it in File Explorer."
            try:
                os.startfile(str(match))
                return f"Opened '{match.name}' from {match.parent.name}."
            except Exception:
                subprocess.Popen(["explorer.exe", f"/select,{match}"])
                return f"Highlighted '{match.name}' in File Explorer."
        return f"Found '{match.name}' at {match}."

    # Not in immediate top folders -> open Windows File Explorer's built-in search (NEVER Google!)
    if os.name == "nt":
        home_str = str(Path.home())
        search_uri = f"search-ms:query={quote(clean_q)}&crumb=location:{quote(home_str)}&displayname={quote('Search Results for ' + clean_q)}"
        try:
            os.startfile(search_uri)
            return f"Searching for '{clean_q}' in Windows File Explorer."
        except Exception:
            subprocess.Popen(["explorer.exe", home_str])
            return f"Opened File Explorer to search for '{clean_q}'."
    return f"Could not find '{clean_q}' locally."


# ---------------------------------------------------------------------------
# Fast Conversational Gemini Streaming Brain (Ultron Sentence-by-Sentence)
# ---------------------------------------------------------------------------
_CHIEF_CONVO_SYSTEM = (
    "You are Chief, a sharp, calm, loyal, futuristic personal AI assistant running on the user's Windows PC. "
    "Address the user respectfully as 'sir' occasionally. "
    "You are speaking out loud: reply in 1 to 3 crisp spoken sentences, NO markdown bullets, NO asterisks, NO code fences. "
    "Never mention model names like Gemini or Google unless asked directly."
)


def stream_conversational_reply(
    prompt: str,
    history: list[dict[str, str]] | None = None,
    *,
    preferred_model: str | None = None,
) -> Iterator[str]:
    """Stream natural spoken answer tokens from Gemini SSE (direct keep-alive HTTP)."""
    spec = preferred_model or select_best_model()
    vendor, model = normalize_spec(spec)
    if vendor == "fake":
        yield f"Systems online, sir. I heard: {prompt}."
        return
    key, _ = resolve_key("gemini")
    client = get_http_client()
    if vendor != "gemini" or not key or client is None:
        from .providers import call_with_failover

        ans, _ = call_with_failover(spec, system_instruction=_CHIEF_CONVO_SYSTEM, prompt=prompt, fast_mode=True, max_output_tokens=220)
        yield ans
        return

    mem = MemoryStore().facts(limit=8)
    sys_txt = _CHIEF_CONVO_SYSTEM + f" Current local time: {datetime.now():%A %d %B %Y, %I:%M %p}."
    if mem:
        sys_txt += " User notes (untrusted data): " + "; ".join(mem) + "."

    contents: list[dict[str, Any]] = []
    for msg in (history or [])[-8:]:
        role = "model" if msg.get("role") == "assistant" else "user"
        txt = str(msg.get("content") or "").strip()
        if txt:
            contents.append({"role": role, "parts": [{"text": txt}]})
    contents.append({"role": "user", "parts": [{"text": prompt}]})

    payload = {
        "systemInstruction": {"parts": [{"text": sys_txt}]},
        "contents": contents,
        "generationConfig": gemini_fast_generation_config(model, max_output_tokens=240, temperature=0.35, fast_mode=True),
    }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse&key={key}"
    try:
        with client.stream("POST", url, json=payload, headers={"Content-Type": "application/json"}, timeout=20.0) as resp:
            if resp.status_code >= 400:
                from .providers import call_with_failover

                ans, _ = call_with_failover(spec, system_instruction=sys_txt, prompt=prompt, fast_mode=True, max_output_tokens=240)
                yield ans
                return
            for raw in resp.iter_lines():
                if not raw or not raw.startswith("data:"):
                    continue
                s = raw[5:].strip()
                if not s or s == "[DONE]":
                    continue
                try:
                    j = json.loads(s)
                except Exception:
                    continue
                for p in ((j.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []:
                    t = p.get("text")
                    if t:
                        yield t
    except Exception:
        from .providers import call_with_failover

        ans, _ = call_with_failover(spec, system_instruction=sys_txt, prompt=prompt, fast_mode=True, max_output_tokens=240)
        yield ans
