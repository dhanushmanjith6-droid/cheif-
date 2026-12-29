"""Chief v3.0 Ultron Desktop App — Floating 3D Neural Orb + System Tray + Holographic HUD Server.

Architecture (faithfully aligned with thiruking/ultron-voice):
- Floating transparent 3D Crimson Neural-Sphere desktop orb (`ChiefOrbWidget`) with glowing
  `C·H·I·E·F` label, reactive to `idle / follow / hearing / thinking / speaking / paused / error`.
  Click opens the Holographic HUD; drag repositions and persists; right-click shows quick menu.
- Windows System Tray icon (`pystray`) with color-coded state indicator and full controls.
- Embedded local HTTP + Server-Sent Events server (`127.0.0.1:8765`, auto-picking free port)
  serving the exact Ultron Crimson Holographic HUD (`chief/hud_html.py`) with zero Node/Vite needed.
- Native frameless app window launcher via Microsoft Edge `--app=http://127.0.0.1:<port>/chief`.
- Global hotkeys: `Ctrl+Alt+U` toggles Floating Orb, `Ctrl+Shift+Space` opens/focuses Chief HUD,
  `Ctrl+Alt+Space` Push-to-Talk.
- Single-instance Win32 mutex (`Local\\ChiefDesktop`) prevents duplicate voice replies.
"""

from __future__ import annotations

import ctypes
import io
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import CHIEF_VERSION
from .executor import (
    ChiefEngine,
    _force_focus_hwnd,
    _is_chief_window_title,
    open_in_adobe,
    paste_image_into_paint,
    paste_image_into_paint3d,
)
from .ai_pointer import AIPointerConfig, AIPointerController
from .contracts import PermissionScope
from .glass_icons import GLASS_ICONS
from .glass_menu_html import MENU_HTML, SETTINGS_HTML
from .glass_orb import ORB_THEMES, compute_safe_orb_position, glass_orb_frames
from .hud_html import HUD_HTML
from .input_broker import SPEED_PROFILES
from .overlay import DesktopOverlayManager
from .pc_tools import get_system_stats, prewarm_app_index
from .policy import is_trusted_local_origin
from .providers import (
    CLOUD_BASE_URLS,
    LOCAL_BASE_URLS,
    PROVIDER_MODELS,
    discover_provider_models,
    get_model_capabilities,
    get_provider_telemetry,
    prewarm_connections,
    select_best_model,
    test_provider_connection,
)
from .router import MODES
from .secret_vault import SecretVault, get_default_vault
from .server import is_autostart_enabled, set_autostart
from .storage import DATA_DIR, HistoryStore, RotatingLog, redact_secrets
from .voice import INDIAN_VOICES, ChiefTTS, WakeListener, fix_mic_level, list_mics, prewarm_stt

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
WDA_EXCLUDEFROMCAPTURE = 0x11
SETTINGS_PATH = DATA_DIR / "desktop.json"
_SINGLE_INSTANCE_MUTEX: int | None = None


def _acquire_single_instance_mutex(name: str = "Local\\ChiefDesktop") -> bool:
    """Acquire a persistent Win32 named mutex with `use_last_error=True` to prevent duplicate instances."""
    global _SINGLE_INSTANCE_MUTEX
    if os.name != "nt":
        return True
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = ctypes.c_bool
    handle = k32.CreateMutexW(None, False, name)
    err = ctypes.get_last_error()
    if err == 183:  # ERROR_ALREADY_EXISTS
        if handle:
            k32.CloseHandle(handle)
        return False
    _SINGLE_INSTANCE_MUTEX = int(handle or 0)
    return True

_DEFAULTS: dict[str, Any] = {
    "theme_version": 5,
    "accent": "selen-glass",
    "ui_mode": "dark",
    "icon_style": "glass_3d",
    "orb_size": 96,
    "glow_intensity": 0.85,
    "animation_intensity": 0.85,
    "animation_speed": 1.0,
    "reduced_motion": False,
    "notifications": True,
    "listening": True,
    "direct_commands": False,
    "hands_free": False,
    "speak": True,
    "widget": True,
    "mode": "drive",
    "mouse_speed": "balanced",
    "active_provider": "deepseek",
    "default_model": "deepseek:deepseek-chat",
    "vision_model": "",
    "model": "",
    "temperature": 0.2,
    "streaming": True,
    "provider_base_urls": {
        "deepseek": "https://api.deepseek.com",
        "openai": "https://api.openai.com/v1",
        "openrouter": "https://openrouter.ai/api/v1",
        "ollama": "http://127.0.0.1:11434/v1",
    },
    "enabled_providers": {
        "deepseek": True,
        "gemini": True,
        "openai": True,
        "anthropic": True,
        "openrouter": True,
        "ollama": True,
    },
    "pointer_enabled": True,
    "pointer_color": "#79bfed",
    "pointer_glow": 0.85,
    "pointer_click_effects": True,
    "pointer_target_highlight": True,
    "screen_observation": True,
    "require_approval_sensitive": True,
    "voice": "Indian Male (Prabhat)",
    "voice_language": "en-IN",
    "mic": "",
    "pause_s": 0.55,
    "follow_up_s": 15.0,
    "conversation_timeout_s": 15.0,
    "rms_threshold": 85.0,
    "always_on_enabled": True,
    "auto_hide_orb": True,
    "start_minimized": True,
    "open_hud_on_startup": False,
    "wake_phrase": "Hey CHIEF",
    "wake_engine": "local_whisper_vad",
    "wake_sensitivity": 0.65,
    "strict_wake_only": True,
    "speaker_echo_guard": True,
    "indian_accent_mode": True,
    "noise_rejection": True,
    "ack_chime": True,
    "speech_speed": 1.0,
    "tts_volume": 0.95,
    "stt_model": "small.en",
    "mic_consent_granted": True,
    "muted": False,
    "widget_pos": None,
}

EDGE_PATH = next(
    (
        p
        for p in (
            Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles", "")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles", "")) / "Google/Chrome/Application/chrome.exe",
        )
        if p.is_file()
    ),
    None,
)


def load_desktop_settings(path: Path | None = None) -> dict[str, Any]:
    fp = path or SETTINGS_PATH
    out = dict(_DEFAULTS)
    raw_dict: dict[str, Any] = {}
    if fp.exists():
        try:
            raw = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw_dict = raw
                out.update(raw)
        except Exception:
            pass
    # One-time migration from pre-v5 legacy Ultron/iridescent settings to Selen Cosmic Glass
    raw_theme_ver = int(raw_dict.get("theme_version") or 0)
    if fp.exists() and raw_theme_ver < 5:
        out["accent"] = "selen-glass"
        out["pointer_color"] = "#79bfed"
        out["widget"] = True
        out["theme_version"] = 5
        try:
            save_desktop_settings(out, path=fp)
        except Exception:
            pass
    if not out.get("model"):
        out["model"] = select_best_model()
    else:
        # Auto-heal stale saved model whose vendor key was removed (e.g. revoked DeepSeek key -> use configured Gemini/OpenAI)
        m_spec = str(out.get("model") or "")
        if ":" in m_spec:
            mv = m_spec.split(":", 1)[0].strip().lower()
            if mv in ("deepseek", "gemini", "openai", "anthropic", "openrouter"):
                from .providers import resolve_key

                if not resolve_key(mv)[0]:
                    best = select_best_model(enabled_providers=out.get("enabled_providers"))
                    if best and best != "fake:demo":
                        out["model"] = best
                        out["active_provider"] = best.split(":", 1)[0]
    return out


def save_desktop_settings(data: dict[str, Any], path: Path | None = None) -> None:
    fp = path or SETTINGS_PATH
    try:
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Ultron 3D Crimson Neural Sphere Orb Pre-Renderer (`orb_frames`)
# ---------------------------------------------------------------------------
_ORB_MESH: dict[str, Any] = {}


def _build_orb_mesh(shell: int = 240, inner: int = 72, links: int = 3) -> dict[str, Any]:
    if not _ORB_MESH:
        rng = np.random.default_rng(7)
        i = np.arange(shell)
        y = 1.0 - i / max(1, shell - 1) * 2.0
        ring = np.sqrt(np.clip(1.0 - y * y, 0.0, 1.0))
        a = np.pi * (3.0 - np.sqrt(5.0)) * i
        shell_pts = np.stack([np.cos(a) * ring, y, np.sin(a) * ring], 1) * rng.uniform(0.72, 1.04, (shell, 1))
        d = rng.normal(size=(inner, 3))
        inner_pts = d / np.linalg.norm(d, axis=1, keepdims=True) * (0.08 + rng.random((inner, 1)) ** 0.7 * 0.6)
        pts = np.concatenate([shell_pts, inner_pts]).astype(np.float32)
        dist = ((pts[:, None] - pts[None]) ** 2).sum(-1)
        np.fill_diagonal(dist, 9.0)
        near = np.argsort(dist, 1)[:, :links]
        edges = np.array(sorted({(min(int(a0), int(b0)), max(int(a0), int(b0))) for a0, row in enumerate(near) for b0 in row}))
        _ORB_MESH.update(
            pts=pts,
            edges=edges,
            seed=rng.random(len(pts)).astype(np.float32) * 6.283,
            sparks=np.stack([rng.integers(0, len(edges), 36), rng.random(36)], 1),
        )
    return _ORB_MESH


def orb_frames(rgb: tuple[int, int, int], size: int = 96, n: int = 36, active: bool = False) -> list[Image.Image]:
    """Render seamless churning 3D neural-sphere RGBA frames with bloom + firing synapses."""
    m = _build_orb_mesh()
    pts, edges, seed, sparks = m["pts"], m["edges"], m["seed"], m["sparks"]
    big = size * 3
    c = big / 2.0
    col = np.array(rgb, np.float32)
    hot = np.array([255, 200, 170], np.float32)
    frames: list[Image.Image] = []
    u_lin = np.linspace(0.0, 1.0, 5)
    for i in range(n):
        th = 2.0 * np.pi * i / n
        R = big * 0.30 * (1.0 + 0.10 * np.sin(th) + (0.06 if active else 0.0))
        px, py, pz = pts[:, 0], pts[:, 1], pts[:, 2]
        k = (
            1.0
            + 0.20 * np.sin(px * 5.2 + th) * np.cos(py * 4.1 - th)
            + 0.13 * np.sin(pz * 6.3 + py * 2.0 + 2.0 * th)
            + (0.08 * np.sin(4.0 * th + seed * 3.0) if active else 0.0)
        )
        sw = th + 0.7 * np.sin(th + py * 2.4)
        x0, y0, z0 = px * k, py * k, pz * k
        x1 = x0 * np.cos(sw) + z0 * np.sin(sw)
        z1 = -x0 * np.sin(sw) + z0 * np.cos(sw)
        y2 = y0 * np.cos(0.35) - z1 * np.sin(0.35)
        z2 = y0 * np.sin(0.35) + z1 * np.cos(0.35)
        p = 3.2 / (3.2 - z2)
        X, Y = c + x1 * R * p, c + y2 * R * p
        img = Image.new("RGB", (big, big), (0, 0, 0))
        d = ImageDraw.Draw(img)
        order = np.argsort(z2[edges].mean(1))
        for a, b in edges[order]:
            depth = float((z2[a] + z2[b]) / 4.0 + 0.5)
            bend = float(0.3 * np.sin(seed[a] * 5.0 + seed[b] + th))
            mx = (X[a] + X[b]) / 2.0 - (Y[b] - Y[a]) * bend
            my = (Y[a] + Y[b]) / 2.0 + (X[b] - X[a]) * bend
            cx = (1.0 - u_lin) ** 2 * X[a] + 2.0 * (1.0 - u_lin) * u_lin * mx + u_lin**2 * X[b]
            cy = (1.0 - u_lin) ** 2 * Y[a] + 2.0 * (1.0 - u_lin) * u_lin * my + u_lin**2 * Y[b]
            shade = col * (0.25 + 0.6 * depth) + hot * 0.25 * (depth**3)
            d.line(list(zip(cx, cy)), fill=tuple(np.clip(shade, 0, 255).astype(int)), width=1)
        count = 36 if active else 14
        for e_idx, off in sparks[:count]:
            a, b = edges[int(e_idx)]
            u = float((off + i / n * (3 if active else 1)) % 1.0)
            t0 = max(0.0, u - 0.6)
            d.line(
                [
                    (X[a] + (X[b] - X[a]) * t0, Y[a] + (Y[b] - Y[a]) * t0),
                    (X[a] + (X[b] - X[a]) * u, Y[a] + (Y[b] - Y[a]) * u),
                ],
                fill=(255, 170, 140),
                width=2,
            )
            hx, hy = float(X[a] + (X[b] - X[a]) * u), float(Y[a] + (Y[b] - Y[a]) * u)
            d.ellipse((hx - 2.5, hy - 2.5, hx + 2.5, hy + 2.5), fill=(255, 240, 230))
        glow = img.filter(ImageFilter.GaussianBlur(big * 0.02))
        img = ImageChops.add(ImageChops.add(img, glow), glow)
        core = Image.new("RGB", (big, big), (0, 0, 0))
        r = float(big * (0.07 + 0.015 * np.sin(2.0 * th) + (0.03 if active else 0.0)))
        ImageDraw.Draw(core).ellipse((c - r, c - r, c + r, c + r), fill=(255, 230, 215))
        img = ImageChops.add(img, core.filter(ImageFilter.GaussianBlur(r * 0.8)))
        haze = Image.new("RGB", (big, big), (0, 0, 0))
        hr = big * 0.40
        ImageDraw.Draw(haze).ellipse((c - hr, c - hr, c + hr, c + hr), fill=tuple(int(v * 0.35) for v in rgb))
        img = ImageChops.add(img, haze.filter(ImageFilter.GaussianBlur(big * 0.12)))
        out = img.convert("RGBA")
        alpha = img.convert("L").point(lambda v: 0 if v < 8 else min(255, int(v * 1.7)))
        out.putalpha(alpha)
        frames.append(out.resize((size, size), Image.Resampling.LANCZOS))
    return frames


# ---------------------------------------------------------------------------
# Local HTTP + SSE Server for the Ultron Crimson Holographic HUD
# ---------------------------------------------------------------------------
def _pick_free_port(start: int = 8765, span: int = 12) -> int:
    for p in range(start, start + span):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return 0


_CLIENT_DISCONNECT_ERRORS = (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)


class _QuietThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that silently ignores benign Windows client-disconnect socket errors."""

    def handle_error(self, request: Any, client_address: Any) -> None:
        _, exc, _ = sys.exc_info()
        if isinstance(exc, _CLIENT_DISCONNECT_ERRORS) or (
            isinstance(exc, OSError) and getattr(exc, "winerror", None) in (10053, 10054)
        ):
            return
        super().handle_error(request, client_address)


class ChiefHUDServer:
    """Zero-dependency local HTTP + SSE server backing the Ultron Crimson Holographic HUD."""

    def __init__(self, app: "ChiefDesktopApp", *, host: str = "127.0.0.1", port: int = 8765) -> None:
        self.app = app
        self.host = host
        actual_port = port if port == 0 else _pick_free_port(port)
        self._sse_lock = threading.Lock()
        self._sse_queues: list[queue.Queue[str]] = []

        app_ref = self.app
        srv_ref = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:
                return

            def _send_bytes(self, body: bytes, content_type: str, status: int = 200) -> None:
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                except OSError as exc:
                    if isinstance(exc, _CLIENT_DISCONNECT_ERRORS) or getattr(exc, "winerror", None) in (10053, 10054):
                        return
                    raise

            def _send_json(self, obj: Any, status: int = 200) -> None:
                self._send_bytes(json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8", status=status)

            def _read_json(self) -> dict[str, Any]:
                n = int(self.headers.get("Content-Length", "0") or 0)
                if n <= 0:
                    return {}
                try:
                    return json.loads(self.rfile.read(n).decode("utf-8"))
                except Exception:
                    return {}

            def do_GET(self) -> None:
                from urllib.parse import parse_qs, urlparse

                parsed = urlparse(self.path)
                path = parsed.path
                qs = parse_qs(parsed.query)
                if path in ("/", "/chief", "/hud"):
                    self._send_bytes(HUD_HTML.encode("utf-8"), "text/html; charset=utf-8")
                elif path == "/menu":
                    self._send_bytes(MENU_HTML.encode("utf-8"), "text/html; charset=utf-8")
                elif path == "/settings":
                    self._send_bytes(SETTINGS_HTML.encode("utf-8"), "text/html; charset=utf-8")
                elif path == "/v1/chief/icons":
                    self._send_json({"ok": True, "icons": GLASS_ICONS})
                elif path == "/v1/chief/tasks":
                    flt = str((qs.get("filter") or ["all"])[0])
                    self._send_json({"ok": True, "filter": flt, "tasks": app_ref.multitask.list_tasks(flt), "summary": app_ref.multitask.what_are_you_doing()})
                elif path == "/v1/chief/scheduler":
                    self._send_json({"ok": True, "running": app_ref.engine.scheduler.is_loop_running(), "jobs": app_ref.engine.scheduler.list_jobs()})
                elif path == "/v1/chief/digital_twin":
                    inc = str((qs.get("installed") or ["0"])[0]) == "1"
                    self._send_json({"ok": True, "twin": app_ref.digital_twin.snapshot(include_installed_apps=inc)})
                elif path == "/v1/chief/office/status":
                    self._send_json({"ok": True, "office": app_ref.office_mgr.status(probe_versions=False)})
                elif path == "/v1/chief/search":
                    q = str((qs.get("q") or [""])[0])
                    self._send_json({"ok": True, "query": q, "results": app_ref.universal_search.search(q)})
                elif path == "/v1/chief/undo":
                    self._send_json({"ok": True, "journal": app_ref.undo_center.recent_journal()})
                elif path == "/v1/chief/theme":
                    self._send_json({"ok": True, "active": app_ref.theme_mgr.active.to_dict(), "themes": app_ref.theme_mgr.list_themes()})
                elif path == "/v1/chief/observability":
                    self._send_json({"ok": True, "metrics": app_ref.observability.snapshot()})
                elif path == "/v1/chief/assistant/status":
                    self._send_json(app_ref.assistant_status_snapshot())
                elif path == "/v1/chief/assistant/accent":
                    self._send_json({"ok": True, "accent": app_ref.accent_profile.snapshot()})
                elif path == "/v1/chief/assistant/wake_eval":
                    from .wake_word import evaluate_wake_providers

                    self._send_json({"ok": True, "evaluation": evaluate_wake_providers(vault=app_ref.vault)})
                elif path == "/v1/chief/api/status":
                    self._send_json(app_ref.api_status_snapshot())
                elif path == "/v1/chief/api/models":
                    prov = str((qs.get("provider") or [app_ref.settings.get("active_provider", "deepseek")])[0])
                    live = str((qs.get("live") or ["0"])[0]) == "1"
                    if live:
                        base_map = app_ref.settings.get("provider_base_urls") or {}
                        disc = discover_provider_models(
                            prov,
                            base_url=str(base_map.get(prov) or ""),
                            vault=app_ref.vault,
                        )
                        self._send_json(disc)
                    else:
                        curated = [get_model_capabilities(s).to_dict() for s in PROVIDER_MODELS if s.startswith(f"{prov}:")]
                        self._send_json({"ok": True, "vendor": prov, "live": False, "models": curated, "error": ""})
                elif path == "/v1/chief/health":
                    self._send_json({"ok": True, "app": "chief", "version": CHIEF_VERSION})
                elif path == "/v1/chief/state":
                    self._send_json(app_ref.snapshot_state(include_catalog=True))
                elif path == "/v1/chief/actions":
                    tasks = app_ref.history.tasks()[:60]
                    self._send_json(
                        {
                            "actions": [
                                {"id": t.id, "title": t.title, "mode": t.mode, "status": t.status, "answer": t.answer[:220]}
                                for t in tasks
                            ]
                        }
                    )
                elif path == "/v1/chief/preferences":
                    self._send_json({"ok": True, "preferences": app_ref.engine.preferences.list_preferences()})
                elif path == "/v1/chief/art.png":
                    png = app_ref.get_art_png()
                    if not png:
                        self._send_bytes(b"", "image/png", status=404)
                    else:
                        self._send_bytes(png, "image/png")
                elif path == "/v1/chief/events":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "keep-alive")
                    self.end_headers()
                    q: queue.Queue[str] = queue.Queue(maxsize=32)
                    srv_ref.add_listener(q)
                    try:
                        first = json.dumps(app_ref.snapshot_state(include_catalog=True))
                        self.wfile.write(f"data: {first}\n\n".encode("utf-8"))
                        self.wfile.flush()
                        while not app_ref.done:
                            try:
                                msg = q.get(timeout=4.0)
                                self.wfile.write(f"data: {msg}\n\n".encode("utf-8"))
                                self.wfile.flush()
                            except queue.Empty:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                    except Exception:
                        pass
                    finally:
                        srv_ref.remove_listener(q)
                else:
                    self._send_json({"error": "not found"}, status=404)

            def do_POST(self) -> None:
                if not is_trusted_local_origin(self.headers.get("Origin")):
                    self._send_json({"ok": False, "error": "untrusted origin"}, status=403)
                    return
                path = self.path.split("?", 1)[0]
                body = self._read_json()
                if path == "/v1/chief/command":
                    txt = str(body.get("text", "")).strip()
                    if not txt:
                        self._send_json({"ok": False, "error": "empty command"}, status=400)
                        return
                    app_ref.run_command_async(txt, source="hud")
                    self._send_json({"ok": True, "queued": txt})
                elif path == "/v1/chief/stop":
                    app_ref.emergency_stop()
                    self._send_json({"ok": True})
                elif path == "/v1/chief/show_orb":
                    app_ref.show_orb_now(hold_s=20.0)
                    self._send_json({"ok": True, "widget": True})
                elif path == "/v1/chief/approve":
                    apr = app_ref.engine.session_mgr.resolve_pending_approval(
                        bool(body.get("approved", False)),
                        approval_id=str(body.get("approval_id") or ""),
                    )
                    app_ref._push_sse(force=True)
                    self._send_json({"ok": apr is not None, "decision": apr.decision if apr else "not_found"})
                elif path == "/v1/chief/pause_resume":
                    paused = app_ref.engine.session_mgr.set_paused(bool(body.get("paused", False)))
                    app_ref._push_sse(force=True)
                    self._send_json({"ok": True, "paused": paused})
                elif path == "/v1/chief/clear_overlay":
                    app_ref.overlay.clear()
                    app_ref._push_sse(force=True)
                    self._send_json({"ok": True})
                elif path == "/v1/chief/teach":
                    goal = str(body.get("goal") or "").strip()
                    if not goal:
                        self._send_json({"ok": False, "error": "empty goal"}, status=400)
                        return
                    shapes = app_ref.run_teach_walkthrough(goal)
                    self._send_json({"ok": True, "steps": len(shapes), "overlay": app_ref.overlay.snapshot()})
                elif path == "/v1/chief/toggle_mic":
                    app_ref.toggle_core_button()
                    self._send_json({"ok": True, "listening": bool(app_ref.settings.get("listening"))})
                elif path == "/v1/chief/settings":
                    app_ref.update_settings(body)
                    self._send_json({"ok": True, "settings": app_ref.settings})
                elif path == "/v1/chief/art_action":
                    act = str(body.get("action", "")).strip().lower()
                    app_ref.run_art_action_async(act)
                    self._send_json({"ok": True})
                elif path == "/v1/chief/preferences":
                    op = str(body.get("op") or "set").lower()
                    key = str(body.get("key") or "")
                    if op == "delete":
                        ok_d = app_ref.engine.preferences.delete_preference(key)
                        self._send_json({"ok": ok_d, "preferences": app_ref.engine.preferences.list_preferences()})
                    elif op == "clear":
                        n_c = app_ref.engine.preferences.clear_all()
                        self._send_json({"ok": True, "cleared": n_c})
                    else:
                        ok_s, msg_s = app_ref.engine.preferences.set_preference(
                            key,
                            str(body.get("value") or ""),
                            user_approved=bool(body.get("user_approved", True)),
                        )
                        self._send_json({"ok": ok_s, "message": msg_s, "preferences": app_ref.engine.preferences.list_preferences()})
                elif path == "/v1/chief/history/delete":
                    if body.get("clear_all"):
                        n_del = app_ref.history.clear()
                        self._send_json({"ok": True, "cleared": n_del})
                    else:
                        ok_h = app_ref.history.delete_task(str(body.get("task_id") or ""))
                        self._send_json({"ok": ok_h})
                elif path == "/v1/chief/live_vision":
                    lv = app_ref.engine.live_vision
                    op = str(body.get("op") or "status").lower()
                    if lv is not None:
                        if op in ("configure", "start"):
                            lv.configure(
                                target_fps=body.get("target_fps"),
                                selected_app=body.get("selected_app"),
                                crop_to_window=body.get("crop_to_window"),
                                mask_sensitive_regions=body.get("mask_sensitive_regions"),
                            )
                        if op == "start":
                            lv.start()
                        elif op == "stop":
                            lv.stop()
                    app_ref._push_sse(force=True)
                    self._send_json({"ok": lv is not None, "live_vision": lv.status_snapshot() if lv else {}})
                elif path == "/v1/chief/api/key":
                    self._send_json(app_ref.manage_api_key(body))
                elif path == "/v1/chief/api/test":
                    self._send_json(app_ref.test_api_connection(body))
                elif path == "/v1/chief/pointer":
                    op = str(body.get("op") or "configure").lower()
                    if op == "restore_cursor":
                        cfg = app_ref.pointer.restore_normal_cursor()
                        app_ref.update_settings({"pointer_enabled": False})
                    else:
                        cfg = app_ref.pointer.update_config(body)
                        sync_patch = {}
                        if "enabled" in body:
                            sync_patch["pointer_enabled"] = bool(cfg["enabled"])
                        if "color" in body:
                            sync_patch["pointer_color"] = cfg["color"]
                        if "glow_intensity" in body:
                            sync_patch["pointer_glow"] = cfg["glow_intensity"]
                        if "click_effects" in body:
                            sync_patch["pointer_click_effects"] = bool(cfg["click_effects"])
                        if "target_highlight" in body:
                            sync_patch["pointer_target_highlight"] = bool(cfg["target_highlight"])
                        if sync_patch:
                            app_ref.update_settings(sync_patch)
                    self._send_json({"ok": True, "pointer": app_ref.pointer.snapshot()})
                elif path == "/v1/chief/permissions":
                    scope_raw = str(body.get("scope") or "").strip().lower()
                    try:
                        sc = PermissionScope(scope_raw)
                        if body.get("grant", True):
                            app_ref.engine.session_mgr.grant_scope(sc)
                        else:
                            app_ref.engine.session_mgr.revoke_scope(sc)
                        app_ref._push_sse(force=True)
                        self._send_json({"ok": True, "scope": sc.value, "granted": bool(body.get("grant", True))})
                    except ValueError:
                        self._send_json({"ok": False, "error": f"Unknown permission scope '{scope_raw}'."}, status=400)
                elif path == "/v1/chief/autostart":
                    res_as = app_ref.startup_mgr.set_enabled(
                        bool(body.get("enabled", False)),
                        start_minimized=bool(body.get("start_minimized", app_ref.settings.get("start_minimized", True))),
                        method=str(body.get("method") or "registry"),
                    )
                    self._send_json(res_as)
                elif path == "/v1/chief/assistant/startup":
                    res_as = app_ref.startup_mgr.set_enabled(
                        bool(body.get("enabled", False)),
                        start_minimized=bool(body.get("start_minimized", app_ref.settings.get("start_minimized", True))),
                        method=str(body.get("method") or "registry"),
                    )
                    app_ref.update_settings({"start_minimized": bool(body.get("start_minimized", app_ref.settings.get("start_minimized", True)))})
                    self._send_json(res_as)
                elif path == "/v1/chief/assistant/mute":
                    muted_v = bool(body.get("muted", not bool(app_ref.settings.get("muted", False))))
                    app_ref.set_muted(muted_v)
                    self._send_json({"ok": True, "muted": muted_v, "phase": app_ref.state})
                elif path == "/v1/chief/assistant/mic_test":
                    from .wake_word import run_live_mic_test

                    res_mt = run_live_mic_test(
                        mic_name=str(body.get("mic") or app_ref.settings.get("mic") or ""),
                        duration_s=float(body.get("duration_s") or 1.0),
                    )
                    self._send_json(res_mt)
                elif path == "/v1/chief/assistant/train_accent":
                    res_tr = app_ref.train_accent_sample(
                        prompt_text=str(body.get("prompt") or ""),
                        raw_heard=body.get("raw_heard"),
                        peak_rms=float(body.get("peak_rms") or 0.0),
                    )
                    self._send_json(res_tr)
                elif path == "/v1/chief/assistant/accent_correction":
                    op_c = str(body.get("op") or "add").lower()
                    if op_c == "remove":
                        ok_rm = app_ref.accent_profile.remove_correction(str(body.get("heard") or ""))
                        self._send_json({"ok": ok_rm, "accent": app_ref.accent_profile.snapshot()})
                    else:
                        res_add = app_ref.accent_profile.add_correction(
                            str(body.get("heard") or ""),
                            str(body.get("intended") or ""),
                        )
                        res_add["accent"] = app_ref.accent_profile.snapshot()
                        self._send_json(res_add)
                elif path == "/v1/chief/open_menu":
                    app_ref.open_glass_menu()
                    self._send_json({"ok": True})
                elif path == "/v1/chief/open_settings":
                    app_ref.open_settings_window()
                    self._send_json({"ok": True})
                elif path == "/v1/chief/exit":
                    threading.Timer(0.15, app_ref.shutdown).start()
                    self._send_json({"ok": True})
                elif path == "/v1/chief/tasks/control":
                    act = str(body.get("action") or "").lower()
                    tid = str(body.get("task_id") or "")
                    if act == "pause":
                        ok = app_ref.multitask.pause(tid)
                    elif act == "resume":
                        ok = app_ref.multitask.resume(tid)
                    elif act == "cancel":
                        ok = app_ref.multitask.cancel(tid)
                    elif act == "approve":
                        ok = app_ref.multitask.approve(tid)
                    elif act == "stop_all":
                        ok = app_ref.multitask.stop_all() >= 0
                    elif act == "stop_current":
                        ok = bool(app_ref.multitask.stop_current())
                    else:
                        ok = False
                    self._send_json({"ok": ok, "tasks": app_ref.multitask.list_tasks("all")})
                elif path == "/v1/chief/theme":
                    pal = app_ref.theme_mgr.set_theme(str(body.get("name") or "selen-glass"), custom=body.get("custom"))
                    app_ref.update_settings({"accent": pal.orb_theme})
                    self._send_json({"ok": True, "active": pal.to_dict()})
                else:
                    self._send_json({"error": "not found"}, status=404)

        self.httpd = _QuietThreadingHTTPServer((self.host, actual_port), Handler)
        self.httpd.daemon_threads = True
        self.port = int(self.httpd.server_address[1])
        self._thread: threading.Thread | None = None

    @property
    def hud_url(self) -> str:
        return f"http://{self.host}:{self.port}/chief"

    def add_listener(self, q: queue.Queue[str]) -> None:
        with self._sse_lock:
            self._sse_queues.append(q)

    def remove_listener(self, q: queue.Queue[str]) -> None:
        with self._sse_lock:
            if q in self._sse_queues:
                self._sse_queues.remove(q)

    def broadcast(self, payload: dict[str, Any]) -> None:
        msg = json.dumps(payload)
        with self._sse_lock:
            dead: list[queue.Queue[str]] = []
            for q in self._sse_queues:
                try:
                    if q.full():
                        q.get_nowait()
                    q.put_nowait(msg)
                except Exception:
                    dead.append(q)
            for q in dead:
                if q in self._sse_queues:
                    self._sse_queues.remove(q)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True, name="chief-hud-http")
        self._thread.start()

    def stop(self) -> None:
        try:
            if self._thread is not None and self._thread.is_alive():
                self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass
        finally:
            self._thread = None


_WAKE_VISIBLE_STATES: frozenset[str] = frozenset(
    {"wake_detected", "listening", "hearing", "follow", "thinking", "working", "speaking", "waiting", "completed", "error"}
)


def should_orb_be_visible(
    state: str,
    *,
    widget_enabled: bool = True,
    auto_hide_orb: bool = True,
    hovered: bool = False,
    manual_hold_active: bool = False,
) -> bool:
    """Return True when the floating 3D sphere should be visible (invisible in standby when auto_hide_orb=True)."""
    if not widget_enabled:
        return False
    if not auto_hide_orb:
        return True
    if hovered or manual_hold_active:
        return True
    return str(state or "").strip().lower() in _WAKE_VISIBLE_STATES


# ---------------------------------------------------------------------------
# Floating Transparent 3D Crimson Neural Orb (`ChiefOrbWidget`)
# ---------------------------------------------------------------------------
class ChiefOrbWidget:
    """Floating always-on-top transparent Ultron neural sphere with glowing CHIEF label."""

    KEY = "#010203"
    ALPHA = {
        "idle": 0.90,
        "standby": 0.90,
        "wake_detected": 1.0,
        "follow": 1.0,
        "hearing": 1.0,
        "listening": 1.0,
        "thinking": 1.0,
        "working": 1.0,
        "speaking": 1.0,
        "waiting": 0.92,
        "paused": 0.65,
        "muted": 0.62,
        "error": 0.92,
        "starting": 0.65,
    }
    ACTIVE = ("wake_detected", "hearing", "listening", "thinking", "working", "speaking", "follow")

    def __init__(self, app: "ChiefDesktopApp") -> None:
        import tkinter as tk

        self.app = app
        dpi = 96
        if os.name == "nt":
            try:
                dpi = int(ctypes.windll.user32.GetDpiForSystem())
            except Exception:
                dpi = 96
        self.SIZE = max(64, min(140, round(int(app.settings.get("orb_size", 96)) * dpi / 96)))
        self.LABEL_H = round(self.SIZE * 0.28)
        self._hovered = False
        self._orb_theme = str(app.settings.get("accent", "selen-glass"))
        self._icon_style = str(app.settings.get("icon_style", "glass_3d"))
        self._glow = float(app.settings.get("glow_intensity", 0.85))
        self._reduced = bool(app.settings.get("reduced_motion", False))

        self.root = tk.Tk()
        self.root.withdraw()
        self.win = tk.Toplevel(self.root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True, "-transparentcolor", self.KEY, "-alpha", 0.75)
        self.win.configure(bg=self.KEY)

        self.canvas = tk.Canvas(
            self.win,
            width=self.SIZE,
            height=self.SIZE + self.LABEL_H,
            bg=self.KEY,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.canvas.pack()
        self.img_id = self.canvas.create_image(0, 0, anchor="nw")
        font = ("Cascadia Mono", max(9, round(self.SIZE * 0.145)), "bold")
        ty = self.SIZE + self.LABEL_H // 2
        self.canvas.create_text(self.SIZE // 2 + 1, ty + 1, text="C·H·I·E·F", fill="#030712", font=font)
        self.canvas.create_text(self.SIZE // 2, ty, text="C·H·I·E·F", fill="#79bfed", font=font)

        # Default to unobtrusive corner position (clamped safely across multiple monitors)
        pos = app.settings.get("widget_pos")
        monitors_b: list[tuple[int, int, int, int]] = []
        if os.name == "nt":
            try:
                gm = ctypes.windll.user32.GetSystemMetrics
                vx, vy, vw, vh = gm(76), gm(77), gm(78), gm(79)
                monitors_b = [(vx, vy, vx + vw, vy + vh)]
            except Exception:
                monitors_b = []
        x, y = compute_safe_orb_position(pos, self.SIZE, monitors_b)
        self.win.geometry(f"{self.SIZE}x{self.SIZE + self.LABEL_H}+{x}+{y}")

        # Exclude orb itself from Chief's screen capture
        if os.name == "nt":
            try:
                self.win.update_idletasks()
                hwnd = ctypes.windll.user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
                ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
            except Exception:
                pass

        self.frames: dict[str, list] = {}
        self.pil: dict[str, list[Image.Image]] = {}
        self.tick = 0
        self.press: list | None = None
        self.shown: bool | None = None
        self._cur_alpha: float = 0.0

        # Pre-render color-changing wake/listening frames FIRST so the sphere pops in instantly on "Hey CHIEF"!
        def _render_all() -> None:
            orb_states = ("listening", "wake_detected", "hearing", "follow", "thinking", "speaking", "working", "idle", "hover", "waiting", "paused", "muted", "completed", "error", "starting")
            for st in orb_states:
                if self.app.done:
                    return
                try:
                    if self._icon_style == "neural_mesh":
                        self.pil[st] = orb_frames(ChiefDesktopApp.COLORS.get(st, (34, 211, 238)), self.SIZE, n=28, active=st in self.ACTIVE)
                    else:
                        theme_key = self._orb_theme if self._orb_theme in ORB_THEMES else "selen-glass"
                        self.pil[st] = glass_orb_frames(
                            st,
                            size=self.SIZE,
                            n=1 if self._reduced else 24,
                            theme=theme_key,
                            glow_intensity=self._glow,
                            reduced_motion=self._reduced,
                        )
                except Exception:
                    pass

        threading.Thread(target=_render_all, daemon=True, name="chief-orb-render").start()

        self.menu = tk.Menu(self.win, tearoff=0, bg="#0a1020", fg="#eaf7ff", activebackground="#22d3ee", activeforeground="#060a16")
        self.menu.add_command(label="Open Glass Menu", command=self.app.open_glass_menu)
        self.menu.add_command(label="Open Settings (DeepSeek API)", command=self.app.open_settings_window)
        self.menu.add_command(label="Open Full HUD", command=self.app.open_hud)
        self.menu.add_command(label="Toggle Live Screen Access", command=lambda: self.app.update_settings({"screen_observation": not self.app.settings.get("screen_observation", True)}))
        self.menu.add_command(label="Toggle Invisible Until 'Hey CHIEF'", command=lambda: self.app.update_settings({"auto_hide_orb": not self.app.settings.get("auto_hide_orb", True)}))
        self.menu.add_command(label="Toggle Listening", command=lambda: self.app.update_settings({"listening": not self.app.settings.get("listening")}))
        self.menu.add_command(label="■ EMERGENCY STOP", command=self.app.emergency_stop)
        self.menu.add_command(label="Hide Orb (Show Mini-Dock)", command=self.app.toggle_widget)
        self.menu.add_separator()
        self.menu.add_command(label="Quit Chief", command=self.app.shutdown)

        # Sleek compact always-on-top Taskbar Mini-Dock ([ ◉ CHIEF | ■ STOP ]) shown whenever Orb is hidden
        # so you can NEVER lose CHIEF and always have a 1-click Emergency Stop right above the taskbar!
        self.dock = tk.Toplevel(self.root)
        self.dock.overrideredirect(True)
        self.dock.attributes("-topmost", True, "-alpha", 0.94)
        self.dock.configure(bg="#0a1428")
        dock_frame = tk.Frame(self.dock, bg="#0a1428", highlightbackground="#79bfed", highlightthickness=1)
        dock_frame.pack(fill="both", expand=True)
        btn_show = tk.Button(
            dock_frame,
            text="◉ CHIEF",
            command=lambda: self.app.update_settings({"widget": True}),
            bg="#122340",
            fg="#eaf7ff",
            activebackground="#1d3b68",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            padx=9,
            pady=4,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )
        btn_show.pack(side="left")
        btn_stop = tk.Button(
            dock_frame,
            text="■ STOP",
            command=self.app.emergency_stop,
            bg="#be123c",
            fg="#ffffff",
            activebackground="#e11d48",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            padx=9,
            pady=4,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )
        btn_stop.pack(side="left")
        sw_d = self.root.winfo_screenwidth()
        sh_d = self.root.winfo_screenheight()
        self.dock.geometry(f"156x32+{max(12, sw_d - 176)}+{max(12, sh_d - 88)}")
        if os.name == "nt":
            try:
                self.dock.update_idletasks()
                dhwnd = ctypes.windll.user32.GetParent(self.dock.winfo_id()) or self.dock.winfo_id()
                ctypes.windll.user32.SetWindowDisplayAffinity(dhwnd, WDA_EXCLUDEFROMCAPTURE)
            except Exception:
                pass
        self.dock.withdraw()

        for ev, fn in (
            ("<Enter>", lambda _e: setattr(self, "_hovered", True)),
            ("<Leave>", lambda _e: setattr(self, "_hovered", False)),
            ("<ButtonPress-1>", self._down),
            ("<B1-Motion>", self._drag),
            ("<ButtonRelease-1>", self._up),
            ("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root)),
        ):
            self.canvas.bind(ev, fn)
        self._frame()

    def _down(self, e) -> None:
        self.press = [e.x_root, e.y_root, self.win.winfo_x(), self.win.winfo_y(), False]

    def _drag(self, e) -> None:
        if not self.press:
            return
        x0, y0, wx, wy, moved = self.press
        dx, dy = e.x_root - x0, e.y_root - y0
        if moved or abs(dx) + abs(dy) > 4:
            self.press[4] = True
            self.win.geometry(f"+{wx + dx}+{wy + dy}")

    def _up(self, _e) -> None:
        if self.press and self.press[4]:
            self.app.update_settings({"widget_pos": [self.win.winfo_x(), self.win.winfo_y()]})
        else:
            # Left-click opens the compact futuristic Glass Dropdown Menu anchored beside the orb!
            self.app.open_glass_menu(anchor_xy=(self.win.winfo_x(), self.win.winfo_y() + self.SIZE + 8))
        self.press = None

    def _frame(self) -> None:
        if self.app.done:
            try:
                self.root.destroy()
            except Exception:
                pass
            return
        state = self.app.state or "starting"
        if self._hovered and state == "idle":
            state = "hover"
        widget_on = bool(self.app.settings.get("widget", True))
        auto_hide = bool(self.app.settings.get("auto_hide_orb", True))
        manual_hold = time.monotonic() < float(getattr(self.app, "_manual_orb_until", 0.0))
        visible = should_orb_be_visible(
            state,
            widget_enabled=widget_on,
            auto_hide_orb=auto_hide,
            hovered=self._hovered,
            manual_hold_active=manual_hold,
        )
        # Show the compact Mini-Dock ONLY when the user manually disabled the orb (auto_hide=False & widget=False)
        show_dock = (not widget_on) and (not auto_hide)
        if show_dock:
            try:
                self.dock.deiconify()
                self.dock.attributes("-topmost", True)
            except Exception:
                pass
        else:
            try:
                self.dock.withdraw()
            except Exception:
                pass

        if visible:
            if not self.shown:
                self._cur_alpha = 0.12
                self.win.deiconify()
                self.shown = True
            target_alpha = self.ALPHA.get(state, 0.96)
            self._cur_alpha = min(target_alpha, self._cur_alpha + 0.16)
            self.win.attributes("-topmost", True, "-alpha", self._cur_alpha)
            from PIL import ImageTk

            for st in (state, "listening", "idle"):
                if st not in self.frames and st in self.pil:
                    self.frames[st] = [ImageTk.PhotoImage(f) for f in self.pil[st]]
            frames = self.frames.get(state) or self.frames.get("listening") or self.frames.get("idle")
            if frames:
                self.tick += 1
                spd = max(0.5, min(2.0, float(self.app.settings.get("animation_speed", 1.0))))
                step_div = 1 if (state in self.ACTIVE or state == "hover" or spd >= 1.3) else 2
                idx = self.tick // step_div
                self.canvas.itemconfigure(self.img_id, image=frames[idx % len(frames)])
        else:
            if self.shown or self.shown is None:
                if self._cur_alpha > 0.10:
                    self._cur_alpha = max(0.0, self._cur_alpha - 0.16)
                    self.win.attributes("-alpha", self._cur_alpha)
                else:
                    self._cur_alpha = 0.0
                    self.win.withdraw()
                    self.shown = False
        self.root.after(55, self._frame)

    def run(self) -> None:
        self.root.mainloop()


# ---------------------------------------------------------------------------
# Chief Desktop Orchestrator (Orb + Tray + HUD Server + Continuous Ears)
# ---------------------------------------------------------------------------
class ChiefDesktopApp:
    COLORS: dict[str, tuple[int, int, int]] = {
        "idle": (34, 211, 238),
        "standby": (34, 211, 238),
        "hover": (56, 189, 248),
        "wake_detected": (56, 232, 255),
        "follow": (59, 130, 246),
        "hearing": (34, 211, 238),
        "listening": (34, 211, 238),
        "thinking": (139, 92, 246),
        "working": (139, 92, 246),
        "speaking": (96, 165, 250),
        "paused": (251, 191, 36),
        "muted": (190, 24, 60),
        "waiting": (251, 191, 36),
        "completed": (52, 211, 153),
        "error": (251, 113, 133),
        "starting": (99, 102, 241),
    }
    TIPS: dict[str, str] = {
        "idle": 'Chief: standby (local wake "Hey CHIEF")',
        "standby": 'Chief: standby (local wake "Hey CHIEF")',
        "hover": "Chief: click to open Glass Menu",
        "wake_detected": "Chief: wake word detected!",
        "follow": "Chief: listening for follow-up",
        "hearing": "Chief: hearing you",
        "listening": "Chief: listening",
        "thinking": "Chief: thinking",
        "working": "Chief: working on task",
        "speaking": "Chief: speaking",
        "paused": "Chief: waiting / paused",
        "muted": "Chief: microphone MUTED",
        "waiting": "Chief: waiting for approval",
        "completed": "Chief: task completed",
        "error": "Chief: issue detected",
        "starting": "Chief: starting neural core",
    }

    def __init__(
        self,
        *,
        port: int = 8765,
        settings_path: Path | None = None,
        history_dir: Path | None = None,
        vault: SecretVault | None = None,
    ) -> None:
        self._settings_path = settings_path or SETTINGS_PATH
        self.settings = load_desktop_settings(self._settings_path)
        self.vault = vault or get_default_vault()
        self.history = HistoryStore(history_dir) if history_dir is not None else HistoryStore()
        self.logger = RotatingLog()
        self.engine = ChiefEngine(
            history=self.history,
            logger=self.logger,
            mouse_speed=str(self.settings.get("mouse_speed", "balanced")),
        )
        self.overlay = DesktopOverlayManager(self.engine.session_mgr)
        self.pointer = AIPointerController(
            self.engine.session_mgr,
            AIPointerConfig(
                enabled=bool(self.settings.get("pointer_enabled", True)),
                color=str(self.settings.get("pointer_color", "#79bfed")),
                glow_intensity=float(self.settings.get("pointer_glow", 0.85)),
                click_effects=bool(self.settings.get("pointer_click_effects", True)),
                target_highlight=bool(self.settings.get("pointer_target_highlight", True)),
                reduced_motion=bool(self.settings.get("reduced_motion", False)),
            ),
        )

        self.state = "starting"
        self.level = 0.0
        self.heard_live = ""
        self.first_word_ms = 0.0
        self.done = False
        self.busy = False
        self._lock = threading.Lock()
        self._hud_launch_lock = threading.Lock()
        self._last_hud_launch_ts = 0.0
        self._manual_orb_until = 0.0
        self._last_broadcast = 0.0
        self._transcript: list[dict[str, str]] = [
            {"role": "chief", "text": 'Systems online, sir. Say "Hey CHIEF" to summon me, or type below.'}
        ]
        self._art_png: bytes = b""
        self._art_version = 0
        self._telemetry: dict[str, Any] = get_system_stats()
        self.icon = None
        self.stop_icon = None

        from .accent_trainer import IndianAccentProfile
        from .always_on import AssistantStateStore, ComponentSupervisor, TypedComponentBus, WindowsStartupManager
        from .voice_session import VoiceSessionManager

        self.accent_profile = IndianAccentProfile(self._settings_path.with_name("indian_accent_profile.json"))
        self.state_store = AssistantStateStore(self._settings_path.with_name("assistant_state.json"))
        self.startup_mgr = WindowsStartupManager(state_store=self.state_store)
        self.component_bus = TypedComponentBus()
        self.supervisor = ComponentSupervisor(bus=self.component_bus)

        self.tts = ChiefTTS(
            enabled=bool(self.settings.get("speak", True)),
            voice=str(self.settings.get("voice", "Indian Male (Prabhat)")),
            speed=float(self.settings.get("speech_speed", 1.0)),
            volume=float(self.settings.get("tts_volume", 0.95)),
            on_level=self._on_tts_level,
        )
        self.voice_session = VoiceSessionManager(
            conversation_timeout_s=float(self.settings.get("conversation_timeout_s", self.settings.get("follow_up_s", 15.0))),
            ack_chime=bool(self.settings.get("ack_chime", True)),
            on_state=self.set_state,
            on_speak=lambda s: self.tts.speak(s) if self.tts.enabled else None,
            on_stop_speech=self.tts.stop,
            on_stop_current=self.stop_current_task_local,
            on_stop_all=self.stop_all_tasks_local,
            on_pause_current=lambda: " | ".join(self.multitask.handle_control_command("pause task")) or "Paused.",
            on_resume_current=lambda: " | ".join(self.multitask.handle_control_command("resume task")) or "Resumed.",
            on_dispatch_command=lambda c: self.run_command_async(c, source="voice"),
        )
        self.ears = WakeListener(
            self.tts,
            on_wake=self._on_wake,
            on_command=self._on_voice_command,
            on_stop=self.stop_current_task_local,
            on_state=self.set_state,
            on_heard=self._on_heard,
            on_partial=self._on_partial_heard,
            on_level=self._on_mic_level,
            on_error=self._on_mic_error,
            follow_up_s=float(self.settings.get("conversation_timeout_s", self.settings.get("follow_up_s", 15.0))),
            pause_s=float(self.settings.get("pause_s", 0.65)),
            rms_threshold=float(self.settings.get("rms_threshold", 85.0)),
            direct_commands=bool(self.settings.get("direct_commands", False)),
            hands_free=bool(self.settings.get("hands_free", False)),
            mic_name=str(self.settings.get("mic", "")),
            wake_phrase=str(self.settings.get("wake_phrase", "Hey CHIEF")),
            wake_engine=str(self.settings.get("wake_engine", "local_whisper_vad")),
            sensitivity=float(self.settings.get("wake_sensitivity", 0.65)),
            noise_rejection=bool(self.settings.get("noise_rejection", True)),
            stt_language=str(self.settings.get("voice_language", "en-IN")),
            ack_chime=bool(self.settings.get("ack_chime", True)),
            mic_consent_granted=bool(self.settings.get("mic_consent_granted", True)),
            strict_wake_only=bool(self.settings.get("strict_wake_only", True)),
            speaker_echo_guard=bool(self.settings.get("speaker_echo_guard", True)),
            indian_accent_mode=bool(self.settings.get("indian_accent_mode", True)),
            accent_profile=self.accent_profile,
        )
        self.ears.muted = bool(self.settings.get("muted", False))
        self.voice_session.set_muted(self.ears.muted)
        self.supervisor.register("tray_process", status="healthy", detail="Orb + System Tray active")
        self.supervisor.register("voice_session_manager", status="healthy", detail="Conversation session ready")
        self.supervisor.register("ai_orchestration", status="healthy", detail=str(self.settings.get("model", "")))
        self.supervisor.register("task_manager", status="healthy", detail="5-lane MultiTaskManager ready")
        self.supervisor.register(
            "wake_word_service",
            is_alive_fn=lambda: bool(self.ears.is_running) if (self.settings.get("listening", True) and not self.ears.muted and self.settings.get("always_on_enabled", True)) else True,
            restart_fn=lambda: self.ears.start(),
            status="muted" if self.ears.muted else "healthy",
            detail=f"Local wake ({self.ears.wake_provider.name})",
        )
        # CHIEF 5.0 Runtime Subsystems (lazy-safe, zero duplicate engines)
        from .digital_twin import ComputerDigitalTwin
        from .multitask import MultiTaskManager
        from .observability import ObservabilityTracker
        from .office import OfficeManager
        from .theme import ThemeManager
        from .undo_center import UndoRecoveryCenter
        from .universal_search import UniversalSearchEngine

        self.theme_mgr = ThemeManager(str(self.settings.get("accent", "selen-glass")))
        self.multitask = self.engine.multitask
        self.digital_twin = ComputerDigitalTwin(
            approved_folders=(str(DATA_DIR / "workspace"),),
            tool_names_provider=lambda: sorted(self.engine.tool_registry.names()) if hasattr(self.engine, "tool_registry") else [],
        )
        self.office_mgr = OfficeManager()
        self.undo_center = UndoRecoveryCenter(DATA_DIR / "workspace", checkpoint_store=getattr(self.engine, "checkpoints", None))
        self.universal_search = UniversalSearchEngine(roots=[DATA_DIR / "workspace"], history=self.history)
        self.observability = ObservabilityTracker()
        self.server = ChiefHUDServer(self, port=port)

    def _tray_image(self, rgb: tuple[int, int, int]) -> Image.Image:
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((4, 4, 60, 60), outline=rgb + (255,), width=6)
        d.ellipse((21, 21, 43, 43), fill=rgb + (255,))
        return img

    def _stop_tray_image(self) -> Image.Image:
        """High-contrast vivid crimson Emergency Stop icon for the Windows Taskbar Tray."""
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((3, 3, 61, 61), fill=(220, 38, 38, 255), outline=(254, 202, 202, 255), width=4)
        d.rounded_rectangle((20, 20, 44, 44), radius=4, fill=(255, 250, 250, 255))
        return img

    def set_state(self, st: str) -> None:
        if st not in self.COLORS or st == self.state:
            return
        self.state = st
        if self.icon is not None:
            try:
                self.icon.icon = self._tray_image(self.COLORS[st])
                self.icon.title = self.TIPS.get(st, "Chief")
            except Exception:
                pass
        self._push_sse(force=True)

    def _on_mic_level(self, rms: float) -> None:
        self.level = min(1.0, max(0.0, float(rms) / 1400.0))
        self._push_sse(force=False)

    def _on_tts_level(self, norm: float) -> None:
        self.level = min(1.0, max(0.0, float(norm)))
        if norm > 0.01:
            self.set_state("speaking")
        self._push_sse(force=False)

    def _on_mic_error(self, err: str) -> None:
        self.supervisor.record_error("wake_word_service", err, is_audio=True)
        self.append_log("system", f"Mic error: {err}")

    def _on_voice_command(self, cmd: str) -> None:
        self.voice_session.on_user_utterance(cmd)

    def stop_current_task_local(self) -> str:
        """100% local voice 'Stop': stops TTS & active foreground task without cancelling unrelated background tasks."""
        self.tts.stop()
        self.overlay.clear()
        self.engine.abort_event.set()
        self.engine.session_mgr.stop_controller.trigger("voice_stop_current")
        stopped_tid = self.multitask.stop_current()
        self.busy = False
        self.ears.ignore_while_acting = False
        self.heard_live = ""
        running_bg = self.multitask.list_tasks("running")
        if stopped_tid:
            msg = f"Stopped active task ({stopped_tid}). {len(running_bg)} background task(s) still running."
        else:
            msg = f"Stopped current action. {len(running_bg)} background task(s) unaffected." if running_bg else "Stopped."
        self.append_log("system", msg)
        self.set_state("muted" if self.ears.muted else ("idle" if self.ears.is_running else "paused"))
        return msg

    def stop_all_tasks_local(self) -> int:
        n = self.multitask.stop_all("voice_stop_all")
        self.emergency_stop()
        return n

    def set_muted(self, muted: bool) -> None:
        val = bool(muted)
        self.settings["muted"] = val
        self.settings["listening"] = not val
        save_desktop_settings(self.settings, self._settings_path)
        self.state_store.save({"muted": val})
        self.ears.set_muted(val)
        self.voice_session.set_muted(val)
        self.supervisor.heartbeat("wake_word_service", status="muted" if val else "healthy", detail="Muted by user" if val else "Active")
        self._push_sse(force=True)

    def train_accent_sample(
        self,
        prompt_text: str,
        *,
        raw_heard: str | None = None,
        peak_rms: float = 0.0,
    ) -> dict[str, Any]:
        """Record one live calibration phrase in RAM (zero disk audio) and adapt personal Indian-accent rules."""
        target = str(prompt_text or "").strip()
        if not target:
            from .accent_trainer import CALIBRATION_PROMPTS

            target = CALIBRATION_PROMPTS[0]["text"]
        heard_str = raw_heard
        peak = float(peak_rms or 0.0)
        if heard_str is None:
            heard_str, peak = self.ears.record_calibration_audio(max_s=5.5)
        if not str(heard_str or "").strip():
            return {
                "ok": False,
                "target": target,
                "heard": "",
                "peak_rms": round(peak, 1),
                "error": "No speech captured. Speak clearly near the microphone and try again.",
                "accent": self.accent_profile.snapshot(),
            }
        res = self.accent_profile.learn_from_calibration(target, str(heard_str), peak_rms=peak)
        res["peak_rms"] = round(peak, 1)
        res["accent"] = self.accent_profile.snapshot()
        return res

    def assistant_status_snapshot(self) -> dict[str, Any]:
        from .always_on import check_windows_mic_permission, is_workstation_locked

        mic_perm = check_windows_mic_permission()
        sup = self.supervisor.snapshot()
        spk_mon = getattr(self.ears, "speaker_monitor", None)
        return {
            "ok": True,
            "startup": self.startup_mgr.status(),
            "voice_session": self.voice_session.snapshot(),
            "wake_stats": self.ears.wake_provider.stats.to_dict(),
            "strict_wake_only": bool(self.ears.strict_wake_only),
            "speaker_echo_guard": bool(self.ears.speaker_echo_guard),
            "indian_accent_mode": bool(self.ears.indian_accent_mode),
            "speaker_guard": {
                "enabled": bool(self.ears.speaker_echo_guard),
                "last_peak": round(float(getattr(spk_mon, "last_peak", 0.0)), 4),
                "rejected_speaker_frames": int(getattr(spk_mon, "rejected_speaker_frames", 0)),
            },
            "accent_profile": self.accent_profile.snapshot(),
            "privacy": {
                "local_wake_detection": bool(self.ears.wake_provider.is_local_only),
                "cloud_standby_transmission": "Never (0 bytes sent during standby)",
                "standby_cloud_bytes_sent": int(self.ears.wake_provider.stats.standby_cloud_bytes_sent),
                "recording_policy": "Memory-only buffer (never saved to disk)",
                "disk_recordings_saved": int(self.ears.wake_provider.stats.disk_recordings_saved),
                "windows_mic_permission": mic_perm,
                "user_mic_consent": bool(self.ears.mic_consent_granted),
                "mic_active": bool(self.ears.is_running and not self.ears.muted),
                "muted": bool(self.ears.muted),
                "workstation_locked": is_workstation_locked(),
            },
            "supervisor": sup,
            "reconnect_count": int(self.ears.reconnect_count),
        }

    def _on_wake(self, msg: str) -> None:
        self.heard_live = ""
        self.voice_session.session.start()
        self.append_log("chief", msg)

    def _on_partial_heard(self, txt: str) -> None:
        self.heard_live = f"… {txt[:136]}"
        self.engine.session_mgr.record_partial_transcript(txt, modality="voice")
        self._push_sse(force=True)

    def _on_heard(self, txt: str) -> None:
        self.heard_live = txt[:140]
        self._push_sse(force=True)

    def append_log(self, role: str, text: str) -> None:
        clean = redact_secrets(str(text or "").strip())
        if not clean:
            return
        with self._lock:
            self._transcript.append({"role": role, "text": clean})
            del self._transcript[:-80]
        self._push_sse(force=True)

    def set_art(self, img: Image.Image) -> None:
        bio = io.BytesIO()
        img.convert("RGB").save(bio, "PNG")
        with self._lock:
            self._art_png = bio.getvalue()
            self._art_version += 1
        self._push_sse(force=True)

    def get_art_png(self) -> bytes:
        with self._lock:
            return self._art_png

    def snapshot_state(self, *, include_catalog: bool = False) -> dict[str, Any]:
        with self._lock:
            lines = list(self._transcript[-60:])
            art_v = self._art_version
        data: dict[str, Any] = {
            "phase": self.state,
            "level": round(self.level, 3),
            "heard_live": self.heard_live,
            "first_word_ms": round(self.first_word_ms, 1),
            "settings": dict(self.settings),
            "transcript": lines,
            "telemetry": dict(self._telemetry),
            "reminders": self.engine.reminders.active()[:6],
            "art_version": art_v,
            "screen_sharing_active": bool(self.engine.perception.screen_sharing_active or self.busy),
            "control_plane": self.engine.session_mgr.snapshot_control_plane(),
            "overlay": self.overlay.snapshot(),
            "pointer": self.pointer.snapshot(),
        }
        if include_catalog:
            data["catalog"] = {
                "modes": list(MODES),
                "speeds": list(SPEED_PROFILES.keys()),
                "models": list(PROVIDER_MODELS),
                "voices": list(INDIAN_VOICES.keys()),
                "mics": list_mics(),
            }
        return data

    def _push_sse(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - self._last_broadcast) < 0.09:
            return
        self._last_broadcast = now
        self.server.broadcast(self.snapshot_state(include_catalog=False))

    def update_settings(self, patch: dict[str, Any]) -> None:
        if not isinstance(patch, dict):
            return
        old_mic = self.settings.get("mic", "")
        old_listen = bool(self.settings.get("listening", True))
        self.settings.update(patch)
        save_desktop_settings(self.settings, self._settings_path)

        if "voice" in patch:
            self.tts.set_voice(str(self.settings["voice"]))
        if "speech_speed" in patch:
            self.tts.set_speed(float(self.settings.get("speech_speed", 1.0)))
        if "tts_volume" in patch:
            self.tts.set_volume(float(self.settings.get("tts_volume", 0.95)))
        if "wake_phrase" in patch:
            self.ears.set_wake_phrase(str(self.settings.get("wake_phrase", "Hey CHIEF")))
            self.state_store.save({"wake_phrase": self.ears.wake_phrase})
        if "wake_sensitivity" in patch:
            self.ears.set_sensitivity(float(self.settings.get("wake_sensitivity", 0.65)))
        if "noise_rejection" in patch:
            self.ears.noise_rejection = bool(self.settings.get("noise_rejection", True))
            self.ears.wake_provider.noise_rejection = self.ears.noise_rejection
        if "strict_wake_only" in patch:
            sw = bool(self.settings.get("strict_wake_only", True))
            self.ears.strict_wake_only = sw
            if hasattr(self.ears.wake_provider, "require_greeting"):
                self.ears.wake_provider.require_greeting = sw
            if sw:
                self.ears.conversing = False
                self.ears._armed_until = 0.0
                self.voice_session.session.end()
        if "speaker_echo_guard" in patch:
            self.ears.speaker_echo_guard = bool(self.settings.get("speaker_echo_guard", True))
        if "indian_accent_mode" in patch:
            self.ears.indian_accent_mode = bool(self.settings.get("indian_accent_mode", True))
        if "ack_chime" in patch:
            self.ears.ack_chime = bool(self.settings.get("ack_chime", True))
            self.voice_session.ack_chime = self.ears.ack_chime
        if "voice_language" in patch:
            self.ears.stt_language = str(self.settings.get("voice_language", "en-IN"))
            self.voice_session.stt_language = self.ears.stt_language
        if "conversation_timeout_s" in patch or "follow_up_s" in patch:
            t_val = float(self.settings.get("conversation_timeout_s", self.settings.get("follow_up_s", 15.0)))
            self.settings["conversation_timeout_s"] = t_val
            self.settings["follow_up_s"] = t_val
            self.ears.follow_up_s = t_val
            self.voice_session.set_timeout(t_val)
            self.state_store.save({"conversation_timeout_s": t_val})
        if "stt_model" in patch:
            os.environ["CHIEF_WHISPER_MODEL"] = str(self.settings.get("stt_model") or "small.en")
        if "mic_consent_granted" in patch:
            self.ears.mic_consent_granted = bool(self.settings.get("mic_consent_granted", True))
            if not self.ears.mic_consent_granted:
                self.ears.stop()
        if "muted" in patch:
            self.ears.set_muted(bool(self.settings.get("muted", False)))
            self.voice_session.set_muted(self.ears.muted)
            self.state_store.save({"muted": self.ears.muted})
        if "always_on_enabled" in patch:
            ao = bool(self.settings.get("always_on_enabled", True))
            self.state_store.save({"always_on_enabled": ao})
            if not ao:
                self.ears.stop()
            elif not self.ears.muted and self.settings.get("listening", True):
                self.ears.start()
        if "mouse_speed" in patch:
            norm_spd = self.engine.input_broker.set_speed_profile(str(self.settings.get("mouse_speed", "balanced")))
            if self.settings.get("mouse_speed") != norm_spd:
                self.settings["mouse_speed"] = norm_spd
                save_desktop_settings(self.settings, self._settings_path)
        if "local_only" in patch:
            self.engine.session_mgr.set_local_only(bool(patch["local_only"]))
        if "screen_observation" in patch and self.engine.live_vision is not None:
            if bool(self.settings.get("screen_observation", True)):
                self.engine.live_vision.configure(target_fps=1.0, mask_sensitive_regions=True)
                self.engine.live_vision.start()
            else:
                self.engine.live_vision.stop()
        ptr_patch: dict[str, Any] = {}
        for s_key, p_key in (
            ("pointer_enabled", "enabled"),
            ("pointer_color", "color"),
            ("pointer_glow", "glow_intensity"),
            ("pointer_click_effects", "click_effects"),
            ("pointer_target_highlight", "target_highlight"),
            ("reduced_motion", "reduced_motion"),
        ):
            if s_key in patch:
                ptr_patch[p_key] = patch[s_key]
        if ptr_patch:
            self.pointer.update_config(ptr_patch)
        if "speak" in patch:
            self.tts.enabled = bool(self.settings["speak"])
            if not self.tts.enabled:
                self.tts.stop()
        if "direct_commands" in patch:
            self.ears.direct_commands = bool(self.settings["direct_commands"])
        if "hands_free" in patch:
            self.ears.hands_free = bool(self.settings["hands_free"])
        if "pause_s" in patch:
            try:
                self.ears.pause_s = max(0.35, min(2.5, float(self.settings["pause_s"])))
            except Exception:
                pass
        if "rms_threshold" in patch:
            try:
                self.ears.rms_threshold = max(20.0, min(1200.0, float(self.settings["rms_threshold"])))
            except Exception:
                pass
        if "mic" in patch and self.settings.get("mic", "") != old_mic:
            self.ears.set_mic(str(self.settings.get("mic", "")))
        if "listening" in patch and bool(self.settings["listening"]) != old_listen:
            if self.settings["listening"]:
                self.ears.start()
            else:
                self.ears.stop()
                self.tts.stop()
        self._push_sse(force=True)

    def show_orb_now(self, hold_s: float = 18.0) -> None:
        self._manual_orb_until = time.monotonic() + max(3.0, float(hold_s))
        self.update_settings({"widget": True})

    def toggle_widget(self) -> None:
        if bool(self.settings.get("auto_hide_orb", True)):
            if time.monotonic() < self._manual_orb_until:
                self._manual_orb_until = 0.0
                self._push_sse(force=True)
            else:
                self.show_orb_now(hold_s=18.0)
        else:
            self.update_settings({"widget": not bool(self.settings.get("widget", True))})

    def toggle_core_button(self) -> None:
        if self.state in ("speaking", "thinking") or self.busy:
            self.emergency_stop()
        else:
            self.update_settings({"listening": not bool(self.settings.get("listening", True))})

    def emergency_stop(self) -> None:
        self.engine.stop()
        self.overlay.clear()
        self.tts.stop()
        self.ears.conversing = False
        self.busy = False
        self.ears.ignore_while_acting = False
        self.heard_live = ""
        self.append_log("system", "Stopped.")
        self.set_state("idle" if self.ears.is_running else "paused")

    def run_teach_walkthrough(self, goal: str) -> list[Any]:
        """Plan and display a non-mutating Teach Mode visual walkthrough without moving the mouse pointer (A10)."""
        model_choice = str(self.settings.get("model", "")) or select_best_model()
        graph = self.engine.orchestrator.planner.build_plan(goal, model=model_choice)
        shapes = self.overlay.build_teach_walkthrough(graph, self.engine.perception)
        step_lines = [f"{i}. {n.description}" for i, n in enumerate(graph.nodes, start=1)]
        msg = f"[Teach Mode] Highlighted {len(graph.nodes)} step(s) on screen without taking control:\n" + "\n".join(step_lines)
        self.append_log("chief", msg)
        self._push_sse(force=True)
        return shapes

    def run_art_action_async(self, action: str) -> None:
        img = self.engine.last_art_image
        if action == "improve":
            self.run_command_async("make it more accurate", source="hud")
            return
        if img is None:
            self.append_log("system", "Generate artwork first (e.g. 'create anime hero').")
            return

        def _work() -> None:
            self.set_state("thinking")
            if action == "paint":
                _ok, msg = paste_image_into_paint(img)
            elif action == "paint3d":
                _ok, msg = paste_image_into_paint3d(img)
            elif action == "adobe":
                _ok, msg = open_in_adobe(img, prompt=self.engine.last_art_prompt or "")
            else:
                msg = f"Unknown studio action: {action}"
            self.append_log("chief", msg)
            if self.tts.enabled:
                self.tts.speak(msg[:180])
            self.set_state("idle" if self.ears.is_running else "paused")

        threading.Thread(target=_work, daemon=True, name="chief-art-act").start()

    def run_command_async(self, text: str, *, source: str = "hud") -> None:
        cmd = str(text or "").strip()
        if not cmd:
            return
        low = cmd.lower().strip(" .!?")
        if low in ("show orb", "show chief", "unhide chief", "unhide orb", "bring back chief", "open orb"):
            self.show_orb_now(hold_s=20.0)
            msg = "Floating orb restored, sir."
            self.append_log("chief", msg)
            if self.tts.enabled:
                self.tts.speak(msg)
            return
        if low in ("enable hands free", "enable hands-free", "hands free mode", "hands-free mode", "hands free on"):
            self.update_settings({"hands_free": True, "listening": True})
            msg = "Hands-free mode enabled, sir. Speak any command directly."
            self.append_log("chief", msg)
            if self.tts.enabled:
                self.tts.speak(msg)
            return
        if low in ("disable hands free", "disable hands-free", "hands free off", "wake word only"):
            self.update_settings({"hands_free": False})
            msg = "Hands-free mode turned off. Say 'Chief' before commands."
            self.append_log("chief", msg)
            if self.tts.enabled:
                self.tts.speak(msg)
            return
        model_choice = str(self.settings.get("model", "")) or select_best_model()
        turn_mod = "voice" if source == "voice" else "text"
        if self.busy:
            if self.engine.orchestrator.has_active_graph:
                rev = self.engine.submit_user_turn(cmd, modality=turn_mod, provider=model_choice)
                if rev.get("handled_in_flight"):
                    self.tts.stop()
                    self.append_log("user", f"[{turn_mod} → {rev.get('revision_kind')}] {cmd}")
                    self.append_log("chief", str(rev.get("message") or "Updated active plan."))
                    return
            self.engine.stop()
            self.tts.stop()
        else:
            self.engine.session_mgr.record_turn(turn_mod, cmd, revision_kind="initial")

        def _worker() -> None:
            t0 = time.monotonic()
            spoke_streaming = False
            self.busy = True
            self.ears.ignore_while_acting = True
            self.heard_live = ""
            self.append_log("user", cmd)
            self.set_state("thinking")
            had_error = False

            def _on_sentence(sent: str) -> None:
                nonlocal spoke_streaming
                if not spoke_streaming:
                    self.first_word_ms = (time.monotonic() - t0) * 1000.0
                    spoke_streaming = True
                if self.tts.enabled:
                    self.tts.queue_sentence(sent)

            try:
                res = self.engine.execute(
                    cmd,
                    mode=str(self.settings.get("mode", "drive")),
                    provider=str(self.settings.get("model", "")) or select_best_model(
                        enabled_providers=self.settings.get("enabled_providers"),
                        default_model=str(self.settings.get("default_model", "")),
                    ),
                    on_log=lambda m: self.append_log("chief", m),
                    on_art=lambda im, _note: self.set_art(im),
                    on_sentence=_on_sentence,
                )
                if not spoke_streaming:
                    self.first_word_ms = (time.monotonic() - t0) * 1000.0
                if res.error:
                    had_error = True
                    self.append_log("system", f"Error: {res.error}")
                elif res.answer and not spoke_streaming and self.tts.enabled:
                    self.tts.speak(res.answer.splitlines()[0][:200])
            except Exception as exc:
                had_error = True
                self.append_log("system", f"Error: {redact_secrets(str(exc))}")
            finally:
                strict_wake = bool(self.settings.get("strict_wake_only", True))
                self.busy = False
                self.ears.ignore_while_acting = False
                self.ears.conversing = not strict_wake
                if strict_wake:
                    self.ears._armed_until = 0.0
                    self.voice_session.session.end()
                if had_error:
                    self.set_state("error")
                elif self.tts.is_speaking:
                    self.set_state("speaking")
                    if strict_wake:
                        def _wait_tts_and_hide() -> None:
                            t_end = time.monotonic() + 14.0
                            while not self.done and not self.busy and self.tts.is_speaking and time.monotonic() < t_end:
                                time.sleep(0.15)
                            if not self.done and not self.busy:
                                self.set_state("muted" if self.ears.muted else ("idle" if self.ears.is_running else "paused"))

                        threading.Thread(target=_wait_tts_and_hide, daemon=True, name="chief-tts-standby").start()
                    else:
                        self.voice_session.on_assistant_response_done()
                else:
                    if not strict_wake:
                        self.voice_session.on_assistant_response_done()
                    self.set_state("completed")
                    threading.Timer(1.4, lambda: None if (self.done or self.busy) else self.set_state("muted" if self.ears.muted else ("idle" if self.ears.is_running else "paused"))).start()

        threading.Thread(target=_worker, daemon=True, name=f"chief-cmd-{source}").start()

    def api_status_snapshot(self) -> dict[str, Any]:
        """Return safe non-secret API status metadata for Settings UI (NEVER returns raw keys)."""
        base_map = dict(self.settings.get("provider_base_urls") or {})
        enabled_map = dict(self.settings.get("enabled_providers") or {})
        statuses = self.vault.all_statuses()
        providers_out: dict[str, Any] = {}
        for vendor in ("deepseek", "gemini", "openai", "anthropic", "openrouter", "ollama", "openai-compatible"):
            st = dict(statuses.get(vendor) or {"vendor": vendor, "configured": vendor == "ollama", "source": "local" if vendor == "ollama" else "unset", "storage_backend": "Local runtime" if vendor == "ollama" else "Not configured", "masked": ""})
            st["base_url"] = str(base_map.get(vendor) or LOCAL_BASE_URLS.get(vendor) or CLOUD_BASE_URLS.get(vendor, ""))
            st["enabled"] = bool(enabled_map.get(vendor, True))
            st["telemetry"] = get_provider_telemetry(vendor)
            providers_out[vendor] = st
        active_model = str(self.settings.get("model") or select_best_model())
        active_provider = str(self.settings.get("active_provider") or active_model.split(":", 1)[0])
        return {
            "ok": True,
            "active_provider": active_provider,
            "active_model": active_model,
            "default_model": str(self.settings.get("default_model") or "deepseek:deepseek-chat"),
            "active_capabilities": get_model_capabilities(active_model).to_dict(),
            "providers": providers_out,
        }

    def manage_api_key(self, body: dict[str, Any]) -> dict[str, Any]:
        op = str(body.get("op") or "save").lower()
        provider = str(body.get("provider") or "deepseek").strip().lower()
        base_url = str(body.get("base_url") or "").strip()
        if base_url:
            urls = dict(self.settings.get("provider_base_urls") or {})
            urls[provider] = base_url
            self.update_settings({"provider_base_urls": urls})

        if op == "remove":
            ok, msg = self.vault.remove_key(provider)
            active_model = str(self.settings.get("model") or "")
            if provider == str(self.settings.get("active_provider") or "").lower() or active_model.startswith(f"{provider}:"):
                next_model = select_best_model(enabled_providers=self.settings.get("enabled_providers"))
                next_prov = next_model.split(":", 1)[0]
                self.update_settings({"active_provider": next_prov, "model": next_model})
                active_model = next_model
            return {"ok": ok, "message": msg, "active_model": active_model, "status": self.vault.key_status(provider)}

        api_key = str(body.get("api_key") or "").strip()
        if op == "replace":
            model = str(body.get("model") or ("deepseek-chat" if provider == "deepseek" else "")).strip()
            res = self.vault.replace_key_verified(
                provider,
                api_key,
                lambda candidate: test_provider_connection(provider, base_url=base_url, model=model, api_key=candidate, vault=self.vault),
            )
            if res.get("ok"):
                self.update_settings({"active_provider": provider, "model": f"{provider}:{model}" if model else self.settings.get("model", "")})
            return res

        ok, src_or_err = self.vault.save_key(provider, api_key)
        if not ok:
            return {"ok": False, "error": src_or_err, "status": self.vault.key_status(provider)}
        cur_model = str(self.settings.get("model") or "")
        cur_vendor = cur_model.split(":", 1)[0] if ":" in cur_model else ""
        if cur_model in ("", "fake:demo") or (
            cur_vendor not in ("ollama", "lmstudio", "vllm", "chatgpt") and not self.vault.get_key(cur_vendor, include_env=True)[0]
        ):
            req_model = str(body.get("model") or "").strip()
            if not req_model:
                fallback_map = {
                    "deepseek": "deepseek-chat",
                    "gemini": "gemini-3.5-flash-lite",
                    "openai": "gpt-4.1-mini",
                    "anthropic": "claude-sonnet-4-5",
                    "openrouter": "google/gemini-2.5-flash",
                }
                req_model = fallback_map.get(provider, "")
            if req_model:
                self.update_settings({"active_provider": provider, "model": f"{provider}:{req_model}"})
        return {"ok": True, "source": src_or_err, "status": self.vault.key_status(provider)}

    def test_api_connection(self, body: dict[str, Any]) -> dict[str, Any]:
        provider = str(body.get("provider") or self.settings.get("active_provider") or "deepseek").strip().lower()
        base_map = dict(self.settings.get("provider_base_urls") or {})
        base_url = str(body.get("base_url") or base_map.get(provider) or "").strip()
        model = str(body.get("model") or "").strip()
        api_key = str(body.get("api_key") or "").strip()
        return test_provider_connection(provider, base_url=base_url, model=model, api_key=api_key, vault=self.vault)

    def _open_compact_app_window(self, path: str, width: int, height: int, anchor_xy: tuple[int, int] | None = None) -> None:
        url = f"http://{self.server.host}:{self.server.port}{path}"

        def _launch() -> None:
            if EDGE_PATH is not None:
                args = [str(EDGE_PATH), f"--app={url}", f"--window-size={width},{height}"]
                if anchor_xy is not None:
                    args.append(f"--window-position={int(anchor_xy[0])},{int(anchor_xy[1])}")
                try:
                    subprocess.Popen(args, creationflags=_CREATE_NO_WINDOW)
                    return
                except Exception:
                    pass
            webbrowser.open(url)

        threading.Thread(target=_launch, daemon=True, name=f"chief-open-{path.strip('/')}").start()

    def open_glass_menu(self, anchor_xy: tuple[int, int] | None = None) -> None:
        """Open the compact floating glass dropdown menu anchored beside the orb."""
        self._open_compact_app_window("/menu", 340, 620, anchor_xy=anchor_xy)

    def open_settings_window(self) -> None:
        """Open the compact glass settings panel (including DeepSeek API key management)."""
        self._open_compact_app_window("/settings", 440, 680)

    def open_hud(self) -> None:
        """Focus existing Chief HUD window if already open; otherwise open ONE frameless Edge app window."""
        if _focus_existing_chief_hud():
            return
        now = time.monotonic()
        with self._hud_launch_lock:
            if (now - self._last_hud_launch_ts) < 1.8:
                return
            self._last_hud_launch_ts = now
        url = self.server.hud_url

        def _launch() -> None:
            if _focus_existing_chief_hud():
                return
            if EDGE_PATH is not None:
                try:
                    subprocess.Popen(
                        [str(EDGE_PATH), f"--app={url}", "--window-size=1280,820"],
                        creationflags=_CREATE_NO_WINDOW,
                    )
                    return
                except Exception:
                    pass
            webbrowser.open(url)

        threading.Thread(target=_launch, daemon=True, name="chief-open-hud").start()

    def _background_poll(self) -> None:
        """Refresh PC telemetry (~8s) + speak due reminders (~4s) with low idle CPU usage."""
        tick = 0
        while not self.done:
            try:
                if tick % 2 == 0:
                    self._telemetry = get_system_stats()
                tick += 1
                due = self.engine.reminders.pop_due()
                for r in due:
                    msg = f"Reminder, sir: {r['text']}."
                    self.append_log("chief", msg)
                    if self.tts.enabled:
                        self.tts.speak(msg)
                    if self.icon is not None:
                        try:
                            self.icon.notify(r["text"][:220], "Chief Reminder")
                        except Exception:
                            pass
                self._push_sse(force=True)
            except Exception:
                pass
            for _ in range(8):
                if self.done:
                    return
                time.sleep(0.5)

    def _hotkeys_loop(self) -> None:
        """Win32 global hotkeys: Ctrl+Alt+U (Orb), Ctrl+Shift+Space (HUD), Ctrl+Alt+Space (PTT)."""
        if os.name != "nt":
            return
        from ctypes import wintypes

        u32 = ctypes.windll.user32
        try:
            u32.RegisterHotKey(None, 1, 0x0003, 0x55)  # Ctrl+Alt+U -> toggle floating orb
            u32.RegisterHotKey(None, 2, 0x0006, 0x20)  # Ctrl+Shift+Space -> open HUD
            u32.RegisterHotKey(None, 3, 0x0003, 0x20)  # Ctrl+Alt+Space -> voice toggle
            msg = wintypes.MSG()
            while not self.done and u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:
                    if msg.wParam == 1:
                        self.toggle_widget()
                    elif msg.wParam == 2:
                        self.open_hud()
                    elif msg.wParam == 3:
                        self.toggle_core_button()
        except Exception:
            pass
        finally:
            for hid in (1, 2, 3):
                try:
                    u32.UnregisterHotKey(None, hid)
                except Exception:
                    pass

    def _make_setting_action(self, key: str, value: Any):
        def _action(_icon, _item) -> None:
            self.update_settings({key: value})

        return _action

    def _make_toggle_action(self, key: str):
        def _action(_icon, _item) -> None:
            self.update_settings({key: not bool(self.settings.get(key, True))})

        return _action

    def _make_checked(self, key: str, expected: Any):
        def _checked(_item) -> bool:
            return self.settings.get(key) == expected

        return _checked

    def _build_tray_menu(self):
        import pystray
        from pystray import MenuItem as Item

        def _open(_icon, _item) -> None:
            self.open_hud()

        def _toggle_orb(_icon, _item) -> None:
            self.toggle_widget()

        def _toggle_autostart(_icon, _item) -> None:
            set_autostart(not is_autostart_enabled())

        def _noop(_icon, _item) -> None:
            return

        def _quit(_icon, _item) -> None:
            self.shutdown()

        mics = [
            Item(
                name,
                self._make_setting_action("mic", name),
                checked=self._make_checked("mic", name),
                radio=True,
            )
            for name in list_mics()
        ]
        voices = [
            Item(
                label,
                self._make_setting_action("voice", label),
                checked=self._make_checked("voice", label),
                radio=True,
            )
            for label in INDIAN_VOICES.keys()
        ]
        return pystray.Menu(
            Item("■ EMERGENCY STOP (Stop Now)", lambda _i, _it: self.emergency_stop()),
            Item("Show Floating Orb Now", lambda _i, _it: self.show_orb_now(hold_s=20.0)),
            Item(
                "Invisible Until 'Hey CHIEF'",
                self._make_toggle_action("auto_hide_orb"),
                checked=lambda _item: bool(self.settings.get("auto_hide_orb", True)),
            ),
            Item(
                "Strict 'Hey CHIEF' Only",
                self._make_toggle_action("strict_wake_only"),
                checked=lambda _item: bool(self.settings.get("strict_wake_only", True)),
            ),
            Item(
                "Ignore Speaker / Music Output",
                self._make_toggle_action("speaker_echo_guard"),
                checked=lambda _item: bool(self.settings.get("speaker_echo_guard", True)),
            ),
            Item(
                "Indian Accent Mode (en-IN / Hinglish)",
                self._make_toggle_action("indian_accent_mode"),
                checked=lambda _item: bool(self.settings.get("indian_accent_mode", True)),
            ),
            Item("Open Chief HUD", _open, default=True),
            Item(
                "Live Screen Access",
                self._make_toggle_action("screen_observation"),
                checked=lambda _item: bool(self.settings.get("screen_observation", True)),
            ),
            Item(
                "Mute Microphone",
                lambda _i, _it: self.set_muted(not bool(self.ears.muted)),
                checked=lambda _item: bool(self.ears.muted),
            ),
            Item(
                "Always-On Assistant",
                self._make_toggle_action("always_on_enabled"),
                checked=lambda _item: bool(self.settings.get("always_on_enabled", True)),
            ),
            Item(
                "Start Minimized in Tray",
                self._make_toggle_action("start_minimized"),
                checked=lambda _item: bool(self.settings.get("start_minimized", True)),
            ),
            Item(
                "Listening (Microphone)",
                self._make_toggle_action("listening"),
                checked=lambda _item: bool(self.settings.get("listening", True)),
            ),
            Item(
                "Hands-Free Mode (do anything I say)",
                self._make_toggle_action("hands_free"),
                checked=lambda _item: bool(self.settings.get("hands_free", False)),
            ),
            Item(
                "Direct Commands (no wake word needed)",
                self._make_toggle_action("direct_commands"),
                checked=lambda _item: bool(self.settings.get("direct_commands", False)),
            ),
            Item(
                "Spoken Replies (TTS)",
                self._make_toggle_action("speak"),
                checked=lambda _item: bool(self.settings.get("speak", True)),
            ),
            Item("Voice", pystray.Menu(*voices)),
            Item("Microphone", pystray.Menu(*mics)) if mics else Item("Microphone (Default)", _noop, enabled=False),
            Item(
                "Start with Windows",
                _toggle_autostart,
                checked=lambda _item: is_autostart_enabled(),
            ),
            pystray.Menu.SEPARATOR,
            Item("Quit Chief", _quit),
        )

    def _build_stop_tray_menu(self):
        import pystray
        from pystray import MenuItem as Item

        return pystray.Menu(
            Item("■ EMERGENCY STOP", lambda _i, _it: self.emergency_stop(), default=True),
            Item("Show Floating Orb", lambda _i, _it: self.show_orb_now(hold_s=20.0)),
            Item("Open Chief HUD", lambda _i, _it: self.open_hud()),
            Item(
                "Live Screen Access",
                self._make_toggle_action("screen_observation"),
                checked=lambda _item: bool(self.settings.get("screen_observation", True)),
            ),
            Item(
                "Mute Microphone",
                lambda _i, _it: self.set_muted(not bool(self.ears.muted)),
                checked=lambda _item: bool(self.ears.muted),
            ),
        )

    def _boot(self, *, open_hud_now: bool) -> None:
        self.set_state("starting")
        fix_mic_level()
        prewarm_app_index()
        prewarm_connections()
        prewarm_stt()
        self.tts.prewarm_common()
        self.server.start()
        self.engine.session_mgr.stop_controller.start_hardware_monitor()
        if self.settings.get("screen_observation", True) and self.engine.live_vision is not None:
            try:
                self.engine.live_vision.configure(target_fps=1.0, mask_sensitive_regions=True)
                self.engine.live_vision.start()
            except Exception:
                pass
        try:
            self.engine.scheduler.start_loop(poll_interval_s=2.0)
        except Exception:
            pass
        if open_hud_now:
            self.open_hud()
        threading.Thread(target=self._background_poll, daemon=True, name="chief-telemetry").start()
        threading.Thread(target=self._hotkeys_loop, daemon=True, name="chief-hotkeys").start()
        self.supervisor.start(interval_s=4.0)
        if self.settings.get("always_on_enabled", True) and self.settings.get("listening", True) and not self.ears.muted:
            self.ears.start()
            self.set_state("idle")
        else:
            self.set_state("muted" if self.ears.muted else "paused")
        if self.tts.enabled and not self.ears.muted:
            self.tts.speak("Chief online, sir.")

    def shutdown(self) -> None:
        self.done = True
        try:
            self.state_store.save({"last_clean_shutdown": True, "muted": bool(self.ears.muted)})
            self.supervisor.stop()
            self.engine.session_mgr.stop_controller.stop_hardware_monitor()
            try:
                self.engine.scheduler.stop_loop()
            except Exception:
                pass
            try:
                self.multitask.shutdown()
            except Exception:
                pass
            if self.engine.live_vision is not None:
                try:
                    self.engine.live_vision.stop()
                except Exception:
                    pass
            self.ears.stop()
            self.tts.stop()
            self.engine.stop()
            self.server.stop()
        finally:
            for ic in (self.icon, self.stop_icon):
                if ic is not None:
                    try:
                        ic.stop()
                    except Exception:
                        pass

    def run(self, *, open_hud_now: bool = True) -> int:
        import pystray

        self.icon = pystray.Icon(
            "chief",
            self._tray_image(self.COLORS["starting"]),
            "Chief: starting neural core",
            self._build_tray_menu(),
        )
        self.stop_icon = pystray.Icon(
            "chief_emergency_stop",
            self._stop_tray_image(),
            "CHIEF EMERGENCY STOP (Click to Stop / Show Orb)",
            self._build_stop_tray_menu(),
        )
        threading.Thread(target=self._boot, kwargs={"open_hud_now": open_hud_now}, daemon=True, name="chief-boot").start()
        self.icon.run_detached()
        try:
            self.stop_icon.run_detached()
        except Exception:
            self.stop_icon = None
        ChiefOrbWidget(self).run()
        self.shutdown()
        return 0


def _focus_existing_chief_hud() -> bool:
    """Find and restore/focus an already-open Chief Edge/Chrome HUD window (prevents duplicate Chief tabs/windows)."""
    if os.name != "nt":
        return False
    u32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(hwnd, _lp):
        if not u32.IsWindowVisible(hwnd):
            return True
        n = u32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        tbuf = ctypes.create_unicode_buffer(n + 1)
        u32.GetWindowTextW(hwnd, tbuf, n + 1)
        title = tbuf.value.strip()
        if not _is_chief_window_title(title):
            return True
        cbuf = ctypes.create_unicode_buffer(64)
        u32.GetClassNameW(hwnd, cbuf, 64)
        if cbuf.value == "Chrome_WidgetWin_1":
            found.append(int(hwnd))
            return False
        return True

    try:
        u32.EnumWindows(_cb, 0)
        if found:
            _force_focus_hwnd(found[0])
            return True
    except Exception:
        pass
    return False


def _open_existing_hud() -> bool:
    """If Chief is already running on localhost 8765..8776, focus its existing HUD window (never duplicate it)."""
    if _focus_existing_chief_hud():
        return True
    import httpx

    for port in range(8765, 8777):
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/v1/chief/health", timeout=0.6)
            if r.status_code == 200 and r.json().get("app") == "chief":
                url = f"http://127.0.0.1:{port}/chief"
                if EDGE_PATH is not None:
                    subprocess.Popen([str(EDGE_PATH), f"--app={url}", "--window-size=1280,820"], creationflags=_CREATE_NO_WINDOW)
                else:
                    webbrowser.open(url)
                return True
        except Exception:
            continue
    return False


def _restore_existing_chief_orb() -> bool:
    """Ask an already-running CHIEF instance to immediately show its Floating Orb (never stay lost after Hide!)."""
    import urllib.request

    for port in range(8765, 8777):
        base = f"http://127.0.0.1:{port}"
        try:
            req = urllib.request.Request(
                f"{base}/v1/chief/show_orb",
                data=b"{}",
                headers={"Content-Type": "application/json", "Origin": base},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=0.6) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            continue
    return False


def launch_desktop(*, open_hud_now: bool = False) -> int:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        if not _acquire_single_instance_mutex():
            _restore_existing_chief_orb()
            print(
                "Chief is already running — restored the floating orb (check your desktop or taskbar tray).",
                file=sys.stderr,
            )
            if open_hud_now:
                _open_existing_hud()
            return 0
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
    try:
        return ChiefDesktopApp().run(open_hud_now=open_hud_now)
    except Exception as exc:
        import traceback

        elog = DATA_DIR / "logs" / "startup_error.log"
        elog.parent.mkdir(parents=True, exist_ok=True)
        elog.write_text(traceback.format_exc(), encoding="utf-8")
        if os.name == "nt":
            ctypes.windll.user32.MessageBoxW(0, f"Chief failed to start:\n{exc}\n\nLog: {elog}", "Chief Startup Error", 0x10)
        raise
