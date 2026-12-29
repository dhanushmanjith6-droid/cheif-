"""CHIEF 5.0 Always-On Background Lifecycle — Windows Startup, State Recovery & Supervised Components.

Implements:
- User-level Windows login auto-start (`HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run`
  and optional per-user Task Scheduler logon task — NEVER an ordinary Windows Service and NEVER
  bypassing UAC/sleep/lock-screen restrictions).
- Atomic persistent assistant state (`assistant_state.json`) so previous mute/always-on/orb states
  restore safely across sign-ins and restarts.
- Typed internal component bus (`AssistantMessage`, `TypedComponentBus`) connecting:
  `tray_process`, `wake_word_service`, `voice_session_manager`, `ai_orchestration`, `task_manager`.
- `ComponentSupervisor` with health heartbeats, crash-recovery restart for `wake_word_service`
  with bounded backoff, CPU/RAM telemetry (`psutil`), and clean shutdown.
- Windows microphone privacy permission check and workstation lock-screen detection.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .storage import DATA_DIR, redact_secrets

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_NAME = "ChiefAssistant"
_TASK_NAME = "ChiefAssistantLogon"
_MIC_CONSENT_KEY = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
_MIC_NONPACKAGED_KEY = _MIC_CONSENT_KEY + r"\NonPackaged"

SUPERVISED_COMPONENTS: tuple[str, ...] = (
    "tray_process",
    "wake_word_service",
    "voice_session_manager",
    "ai_orchestration",
    "task_manager",
)


# ---------------------------------------------------------------------------
# Windows Microphone Privacy Consent & Lock-Screen Detection (Section 10)
# ---------------------------------------------------------------------------
def check_windows_mic_permission() -> dict[str, Any]:
    """Inspect Windows microphone privacy consent without modifying user settings."""
    if os.name != "nt":
        return {"allowed": True, "system_value": "Non-Windows", "desktop_apps_value": "Non-Windows", "detail": "Non-Windows platform."}
    try:
        import winreg

        sys_val = "Unknown"
        desk_val = "Unknown"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _MIC_CONSENT_KEY) as k:
                sys_val = str(winreg.QueryValueEx(k, "Value")[0] or "Unknown")
        except OSError:
            pass
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _MIC_NONPACKAGED_KEY) as k:
                desk_val = str(winreg.QueryValueEx(k, "Value")[0] or "Unknown")
        except OSError:
            desk_val = sys_val

        allowed = (sys_val.lower() != "deny") and (desk_val.lower() != "deny")
        detail = (
            "Windows desktop microphone access is allowed."
            if allowed
            else "Microphone access is blocked in Windows Settings > Privacy & security > Microphone."
        )
        return {
            "allowed": allowed,
            "system_value": sys_val,
            "desktop_apps_value": desk_val,
            "detail": detail,
        }
    except Exception as exc:
        return {"allowed": True, "system_value": "Unknown", "desktop_apps_value": "Unknown", "detail": f"Could not read consent registry: {exc}"}


def is_workstation_locked() -> bool:
    """Detect whether Windows is currently on the Lock Screen / Secure Desktop (read-only check)."""
    if os.name != "nt":
        return False
    try:
        u32 = ctypes.windll.user32
        # DESKTOP_READOBJECTS (0x0001) succeeds on normal interactive desktop and returns NULL on Winlogon/Lock desktop
        hdesk = u32.OpenInputDesktop(0, False, 0x0001)
        if not hdesk:
            return True
        try:
            buf = ctypes.create_unicode_buffer(128)
            needed = ctypes.c_ulong(0)
            # UOI_NAME = 2
            if u32.GetUserObjectInformationW(hdesk, 2, buf, ctypes.sizeof(buf), ctypes.byref(needed)):
                name = buf.value.strip().lower()
                if name in ("winlogon", "screen-saver"):
                    return True
        finally:
            u32.CloseDesktop(hdesk)
        return False
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Persistent Assistant State Store (Safe Restart Recovery)
# ---------------------------------------------------------------------------
class AssistantStateStore:
    """Atomic persistence of always-on assistant state across Windows restarts."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else (DATA_DIR / "assistant_state.json")
        self._lock = threading.Lock()

    def load(self) -> dict[str, Any]:
        defaults: dict[str, Any] = {
            "always_on_enabled": True,
            "start_minimized": True,
            "open_hud_on_startup": False,
            "muted": False,
            "wake_phrase": "Hey CHIEF",
            "conversation_timeout_s": 15.0,
            "last_clean_shutdown": True,
            "last_updated_ts": 0.0,
        }
        with self._lock:
            if self.path.is_file():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        defaults.update(raw)
                except Exception:
                    pass
        return defaults

    def save(self, patch: dict[str, Any]) -> dict[str, Any]:
        cur = self.load()
        cur.update(patch)
        cur["last_updated_ts"] = time.time()
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(cur, indent=2), encoding="utf-8")
                tmp.replace(self.path)
            except Exception:
                pass
        return cur


# ---------------------------------------------------------------------------
# Windows Startup Manager (HKCU Run + Optional Per-User Logon Task)
# ---------------------------------------------------------------------------
class WindowsStartupManager:
    """Manages interactive user-session Windows startup without ever registering a Windows Service."""

    def __init__(self, repo_root: Path | None = None, *, state_store: AssistantStateStore | None = None) -> None:
        self.repo_root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parent.parent
        self.state_store = state_store or AssistantStateStore()

    def startup_command(self, *, start_minimized: bool = True) -> str:
        vbs = self.repo_root / "start_chief.vbs"
        flag = " --minimized" if start_minimized else ""
        return f'wscript.exe "{vbs}"{flag}'

    def is_registry_enabled(self) -> bool:
        if os.name != "nt":
            return False
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as k:
                val, _ = winreg.QueryValueEx(k, _RUN_NAME)
                return bool(str(val or "").strip())
        except Exception:
            return False

    def registry_command(self) -> str:
        if os.name != "nt":
            return ""
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as k:
                val, _ = winreg.QueryValueEx(k, _RUN_NAME)
                return str(val or "").strip()
        except Exception:
            return ""

    def is_task_scheduler_enabled(self) -> bool:
        if os.name != "nt":
            return False
        try:
            p = subprocess.run(
                ["schtasks.exe", "/Query", "/TN", _TASK_NAME],
                capture_output=True,
                text=True,
                timeout=6,
                creationflags=_CREATE_NO_WINDOW,
            )
            return p.returncode == 0
        except Exception:
            return False

    def set_enabled(
        self,
        enabled: bool,
        *,
        start_minimized: bool = True,
        method: str = "registry",
    ) -> dict[str, Any]:
        """Enable or disable CHIEF Windows user-sign-in startup safely."""
        self.state_store.save({"start_minimized": bool(start_minimized)})
        if os.name != "nt":
            return {"ok": False, "enabled": False, "method": method, "error": "Windows startup is only supported on Windows."}

        cmd = self.startup_command(start_minimized=start_minimized)
        if method == "task_scheduler":
            try:
                if enabled:
                    p = subprocess.run(
                        [
                            "schtasks.exe",
                            "/Create",
                            "/F",
                            "/SC",
                            "ONLOGON",
                            "/RL",
                            "LIMITED",
                            "/TN",
                            _TASK_NAME,
                            "/TR",
                            cmd,
                        ],
                        capture_output=True,
                        text=True,
                        timeout=10,
                        creationflags=_CREATE_NO_WINDOW,
                    )
                    ok = p.returncode == 0
                    err = "" if ok else redact_secrets((p.stderr or p.stdout or "").strip())
                    return {"ok": ok, "enabled": ok, "method": "task_scheduler", "command": cmd, "error": err}
                subprocess.run(
                    ["schtasks.exe", "/Delete", "/F", "/TN", _TASK_NAME],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    creationflags=_CREATE_NO_WINDOW,
                )
                return {"ok": True, "enabled": False, "method": "task_scheduler", "command": "", "error": ""}
            except Exception as exc:
                return {"ok": False, "enabled": self.is_task_scheduler_enabled(), "method": "task_scheduler", "error": redact_secrets(str(exc))}

        # Default: HKCU Run registry key (respects Windows Task Manager > Startup Apps & needs no UAC!)
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                if enabled:
                    winreg.SetValueEx(k, _RUN_NAME, 0, winreg.REG_SZ, cmd)
                else:
                    try:
                        winreg.DeleteValue(k, _RUN_NAME)
                    except FileNotFoundError:
                        pass
            actual = self.is_registry_enabled()
            return {"ok": actual == bool(enabled), "enabled": actual, "method": "registry", "command": self.registry_command(), "error": ""}
        except Exception as exc:
            return {"ok": False, "enabled": self.is_registry_enabled(), "method": "registry", "error": redact_secrets(str(exc))}

    def status(self) -> dict[str, Any]:
        reg_on = self.is_registry_enabled()
        st = self.state_store.load()
        vbs = self.repo_root / "start_chief.vbs"
        return {
            "enabled": reg_on,
            "method": "registry" if reg_on else "disabled",
            "command": self.registry_command(),
            "start_minimized": bool(st.get("start_minimized", True)),
            "open_hud_on_startup": bool(st.get("open_hud_on_startup", False)),
            "startup_script_exists": vbs.is_file(),
            "interactive_user_session": True,
            "windows_service": False,
        }


# ---------------------------------------------------------------------------
# Typed Internal Component Bus & Crash-Recovering Component Supervisor
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class AssistantMessage:
    sender: str
    recipient: str
    kind: str
    payload: dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)
    message_id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "sender": self.sender,
            "recipient": self.recipient,
            "kind": self.kind,
            "payload": self.payload,
            "ts": self.ts,
        }


class TypedComponentBus:
    """Thread-safe typed message bus linking Chief's 5 background assistant components."""

    def __init__(self, *, history_len: int = 120) -> None:
        self._lock = threading.Lock()
        self._subs: dict[str, list[Callable[[AssistantMessage], None]]] = {}
        self._recent: deque[dict[str, Any]] = deque(maxlen=max(20, int(history_len)))

    def subscribe(self, recipient: str, callback: Callable[[AssistantMessage], None]) -> Callable[[], None]:
        key = str(recipient or "*")
        with self._lock:
            self._subs.setdefault(key, []).append(callback)

        def _unsub() -> None:
            with self._lock:
                lst = self._subs.get(key)
                if lst and callback in lst:
                    lst.remove(callback)

        return _unsub

    def publish(self, msg: AssistantMessage) -> AssistantMessage:
        with self._lock:
            self._recent.append(msg.to_dict())
            targets = list(self._subs.get(msg.recipient, ())) + list(self._subs.get("*", ()))
        for cb in targets:
            try:
                cb(msg)
            except Exception:
                continue
        return msg

    def recent(self, limit: int = 25) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._recent)[-max(1, int(limit)) :]


@dataclass
class ComponentHealth:
    name: str
    status: str = "starting"  # starting | healthy | degraded | restarting | muted | stopped
    restarts: int = 0
    last_heartbeat: float = field(default_factory=time.time)
    last_error: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "restarts": self.restarts,
            "age_s": round(max(0.0, time.time() - self.last_heartbeat), 1),
            "last_error": self.last_error,
            "detail": self.detail,
        }


class ComponentSupervisor:
    """Monitors the 5 CHIEF assistant subsystems and auto-restarts crashed voice listeners cleanly."""

    def __init__(self, *, bus: TypedComponentBus | None = None, max_restarts_window: int = 6) -> None:
        self.bus = bus or TypedComponentBus()
        self._lock = threading.Lock()
        self._components: dict[str, ComponentHealth] = {
            name: ComponentHealth(name=name) for name in SUPERVISED_COMPONENTS
        }
        self._probes: dict[str, Callable[[], bool]] = {}
        self._restarters: dict[str, Callable[[], None]] = {}
        self._audio_errors: deque[dict[str, Any]] = deque(maxlen=60)
        self._max_restarts = max(1, int(max_restarts_window))
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None

    def register(
        self,
        name: str,
        *,
        is_alive_fn: Callable[[], bool] | None = None,
        restart_fn: Callable[[], None] | None = None,
        status: str = "healthy",
        detail: str = "",
    ) -> None:
        with self._lock:
            self._components[name] = ComponentHealth(name=name, status=status, detail=detail)
            if is_alive_fn is not None:
                self._probes[name] = is_alive_fn
            if restart_fn is not None:
                self._restarters[name] = restart_fn

    def heartbeat(self, name: str, *, status: str = "healthy", detail: str = "") -> None:
        with self._lock:
            c = self._components.setdefault(name, ComponentHealth(name=name))
            c.status = status
            c.last_heartbeat = time.time()
            if detail:
                c.detail = redact_secrets(detail)[:180]

    def record_error(self, name: str, error: str, *, is_audio: bool = False) -> None:
        clean = redact_secrets(str(error or ""))[:240]
        with self._lock:
            c = self._components.setdefault(name, ComponentHealth(name=name))
            c.last_error = clean
            if c.status not in ("muted", "stopped"):
                c.status = "degraded"
            if is_audio:
                self._audio_errors.append({"ts": time.time(), "component": name, "error": clean})
        self.bus.publish(AssistantMessage(sender=name, recipient="supervisor", kind="error", payload={"error": clean}))

    def check_once(self) -> list[str]:
        """Run one supervision tick; restart any unexpected dead component that has a registered restarter."""
        restarted: list[str] = []
        with self._lock:
            items = list(self._probes.items())
        for name, probe in items:
            with self._lock:
                comp = self._components.get(name)
                if comp is None or comp.status in ("muted", "stopped"):
                    continue
            alive = False
            try:
                alive = bool(probe())
            except Exception as exc:
                self.record_error(name, f"health probe failed: {exc}", is_audio=(name == "wake_word_service"))
                alive = False
            if alive:
                self.heartbeat(name, status="healthy")
                continue
            restarter = self._restarters.get(name)
            if restarter is None:
                self.heartbeat(name, status="degraded", detail="inactive")
                continue
            with self._lock:
                comp = self._components[name]
                if comp.restarts >= self._max_restarts:
                    comp.status = "degraded"
                    comp.detail = "max restart budget reached"
                    continue
                comp.status = "restarting"
                comp.restarts += 1
            try:
                restarter()
                self.heartbeat(name, status="healthy", detail=f"auto-recovered (restart #{self._components[name].restarts})")
                self.bus.publish(
                    AssistantMessage(
                        sender="supervisor",
                        recipient=name,
                        kind="component_restarted",
                        payload={"restarts": self._components[name].restarts},
                    )
                )
                restarted.append(name)
            except Exception as exc:
                self.record_error(name, f"restart failed: {exc}", is_audio=(name == "wake_word_service"))
        return restarted

    def start(self, *, interval_s: float = 4.0) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_ev.clear()

        def _loop() -> None:
            while not self._stop_ev.is_set():
                self.check_once()
                self._stop_ev.wait(max(0.5, float(interval_s)))

        self._thread = threading.Thread(target=_loop, daemon=True, name="chief-supervisor")
        self._thread.start()

    def stop(self) -> None:
        self._stop_ev.set()
        with self._lock:
            for c in self._components.values():
                c.status = "stopped"

    def snapshot(self) -> dict[str, Any]:
        cpu_pct = 0.0
        ram_mb = 0.0
        try:
            import psutil

            proc = psutil.Process()
            cpu_pct = round(float(proc.cpu_percent(interval=None)), 1)
            ram_mb = round(float(proc.memory_info().rss) / (1024.0 * 1024.0), 1)
        except Exception:
            pass
        with self._lock:
            comps = {k: v.to_dict() for k, v in self._components.items()}
            errs = list(self._audio_errors)[-20:]
        overall = "healthy"
        if any(v["status"] == "degraded" for v in comps.values()):
            overall = "degraded"
        elif comps.get("wake_word_service", {}).get("status") == "muted":
            overall = "muted"
        return {
            "overall": overall,
            "process_cpu_pct": cpu_pct,
            "process_ram_mb": ram_mb,
            "components": comps,
            "audio_errors": errs,
        }
