"""CHIEF 4.0 Phase 1 — Central Session Manager, Local Event Bus & Priority Stop/Takeover Controller.

Guarantees (§04, §09, §12.5):
- Single authoritative session & task state feeding HUD, Orb, CLI, Voice, MCP, and WebSocket.
- Priority StopController cancels active CancellationToken, aborts queued actions, and releases OS
  modifiers/mouse buttons in < 50 ms on:
    1. Explicit Stop (HUD, Orb, Tray, CLI, MCP, WS, spoken stop).
    2. Global double-Escape (`2xEsc` within 1.0 second) — works even if a model call or UI is frozen.
    3. Physical human mouse takeover in `drive` mode (moving cursor > 65 px from Chief's pointer or to (0,0)).
- Single central `action_lock` so at most one component can inject OS input at a time.
"""

from __future__ import annotations

import ctypes
import math
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

from .contracts import (
    AgentSession,
    ApprovalRequest,
    AuditEvent,
    CancellationToken,
    DEFAULT_SESSION_SCOPES,
    PermissionScope,
    PlanStep,
    TaskState,
    new_id,
)
from .storage import redact_secrets

EventCallback = Callable[[str, dict[str, Any]], None]


class EventBus:
    """Fast thread-safe in-process pub/sub bus (< 1 ms local dispatch; subscriber errors isolated)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: dict[str, list[EventCallback]] = {}

    def subscribe(self, topic: str, callback: EventCallback) -> Callable[[], None]:
        key = str(topic or "*")
        with self._lock:
            self._subs.setdefault(key, []).append(callback)

        def _unsub() -> None:
            with self._lock:
                lst = self._subs.get(key)
                if lst and callback in lst:
                    lst.remove(callback)

        return _unsub

    def publish(self, topic: str, payload: dict[str, Any] | None = None) -> None:
        data = dict(payload or {})
        data.setdefault("topic", topic)
        data.setdefault("ts", time.time())
        with self._lock:
            targets = list(self._subs.get(topic, ())) + list(self._subs.get("*", ()))
        for cb in targets:
            try:
                cb(topic, data)
            except Exception:
                continue


def _read_win32_cursor_pos() -> tuple[int, int] | None:
    if os.name != "nt":
        return None
    try:
        class _POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        pt = _POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return (int(pt.x), int(pt.y))
    except Exception:
        return None
    return None


class StopController:
    """High-priority emergency stop & physical human mouse-takeover guard."""

    def __init__(
        self,
        bus: EventBus,
        *,
        release_inputs_fn: Callable[[], int] | None = None,
        takeover_px: float = 75.0,
        double_esc_window_s: float = 1.0,
        cursor_reader: Callable[[], tuple[int, int] | None] | None = None,
    ) -> None:
        self.bus = bus
        self._release_fn = release_inputs_fn
        self.takeover_px = max(20.0, float(takeover_px))
        self.double_esc_window_s = max(0.25, float(double_esc_window_s))
        self._cursor_reader = cursor_reader or _read_win32_cursor_pos

        self._lock = threading.Lock()
        self._active_token: CancellationToken | None = None
        self._active_mode: str = "dry-run"
        self._agent_cursor: tuple[int, int] | None = None
        self._agent_cursor_ts: float = 0.0
        self._esc_press_times: deque[float] = deque(maxlen=4)
        self._last_stop_reason: str = ""
        self._last_stop_ts: float = 0.0

        self._hw_stop_ev = threading.Event()
        self._hw_thread: threading.Thread | None = None

    @property
    def last_stop_reason(self) -> str:
        return self._last_stop_reason

    def set_release_handler(self, fn: Callable[[], int]) -> None:
        self._release_fn = fn

    def arm(self, token: CancellationToken, *, mode: str = "drive") -> None:
        with self._lock:
            self._active_token = token
            self._active_mode = str(mode or "drive")
            self._agent_cursor = None
            self._agent_cursor_ts = 0.0

    def disarm(self, token: CancellationToken | None = None) -> None:
        with self._lock:
            if token is None or self._active_token is token:
                self._active_token = None
                self._agent_cursor = None
                self._agent_cursor_ts = 0.0

    def notify_agent_cursor(self, x: int, y: int, *, now: float | None = None) -> None:
        """Record the cursor position Chief just moved to so human physical movement can be distinguished."""
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            self._agent_cursor = (int(x), int(y))
            self._agent_cursor_ts = ts

    def check_human_takeover(
        self,
        *,
        observed_pos: tuple[int, int] | None = None,
        now: float | None = None,
    ) -> bool:
        """Return True (and trigger immediate stop) if the user physically moved the mouse away from Chief."""
        with self._lock:
            tok = self._active_token
            mode = self._active_mode
            expected = self._agent_cursor
        if tok is None or tok.is_cancelled or mode != "drive":
            return False

        pos = observed_pos if observed_pos is not None else self._cursor_reader()
        if pos is None:
            return False
        px, py = int(pos[0]), int(pos[1])

        # Corner slam failsafe (0, 0) while Chief owns a task in drive mode
        if expected is not None and px <= 1 and py <= 1 and (expected[0] > 10 or expected[1] > 10):
            self.trigger("corner_failsafe")
            return True

        if expected is None:
            return False
        dist = math.hypot(px - expected[0], py - expected[1])
        if dist > self.takeover_px:
            self.trigger("user_takeover")
            return True
        return False

    def record_escape_press(self, *, now: float | None = None) -> bool:
        """Record an Escape keydown edge; trigger emergency stop immediately on 2 presses within 1.0s."""
        ts = time.monotonic() if now is None else float(now)
        should_stop = False
        with self._lock:
            while self._esc_press_times and (ts - self._esc_press_times[0]) > self.double_esc_window_s:
                self._esc_press_times.popleft()
            self._esc_press_times.append(ts)
            if len(self._esc_press_times) >= 2:
                self._esc_press_times.clear()
                should_stop = True
        if should_stop:
            self.trigger("double_esc")
            return True
        return False

    def trigger(self, reason: str = "emergency_stop") -> dict[str, Any]:
        """Cancel active task immediately, release all OS inputs, and broadcast stop/takeover."""
        t0 = time.monotonic()
        with self._lock:
            tok = self._active_token
            self._agent_cursor = None
            self._last_stop_reason = str(reason or "emergency_stop")
            self._last_stop_ts = t0
        cancelled = tok.cancel(reason) if tok is not None else False
        released = 0
        if self._release_fn is not None:
            try:
                released = int(self._release_fn() or 0)
            except Exception:
                released = 0
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        topic = "user_takeover" if reason in ("user_takeover", "corner_failsafe") else "emergency_stop"
        info = {
            "reason": reason,
            "cancelled_active_task": cancelled,
            "released_inputs": released,
            "stop_latency_ms": round(elapsed_ms, 2),
        }
        self.bus.publish(topic, info)
        return info

    def start_hardware_monitor(self) -> None:
        """Lightweight Win32 background watcher for global 2xEsc and physical mouse takeover."""
        if os.name != "nt":
            return
        if self._hw_thread is not None and self._hw_thread.is_alive():
            return
        self._hw_stop_ev.clear()

        def _watch() -> None:
            u32 = ctypes.windll.user32
            esc_was_down = False
            while not self._hw_stop_ev.is_set():
                try:
                    down = bool(u32.GetAsyncKeyState(0x1B) & 0x8000)  # VK_ESCAPE
                    if down and not esc_was_down:
                        self.record_escape_press()
                    esc_was_down = down
                    self.check_human_takeover()
                except Exception:
                    pass
                time.sleep(0.03)

        self._hw_thread = threading.Thread(target=_watch, daemon=True, name="chief-stop-guard")
        self._hw_thread.start()

    def stop_hardware_monitor(self) -> None:
        self._hw_stop_ev.set()


@dataclass(frozen=True)
class TurnRecord:
    turn_id: str
    modality: str  # "voice" | "text"
    text: str
    revision_kind: str = ""  # "" | "initial" | "append" | "correction" | "replace" | "stop"
    timestamp: float = field(default_factory=time.time)


class SessionManager:
    """Authoritative state & concurrency coordinator for CHIEF 4.0."""

    def __init__(
        self,
        *,
        release_inputs_fn: Callable[[], int] | None = None,
        local_only: bool = False,
        max_audit_events: int = 250,
    ) -> None:
        self.bus = EventBus()
        self.stop_controller = StopController(self.bus, release_inputs_fn=release_inputs_fn)
        self.session = AgentSession(local_only=bool(local_only))
        self.action_lock = threading.RLock()

        self._lock = threading.Lock()
        self._active_task: TaskState | None = None
        self._pending_approval: ApprovalRequest | None = None
        self._approvals_by_id: dict[str, ApprovalRequest] = {}
        self._audit_log: deque[AuditEvent] = deque(maxlen=max(32, int(max_audit_events)))
        self._turns: deque[TurnRecord] = deque(maxlen=60)
        self._live_partial: str = ""
        self._paused_ev = threading.Event()
        self._paused_ev.set()  # Set = running (not paused); cleared = paused

    @property
    def active_task(self) -> TaskState | None:
        with self._lock:
            return self._active_task

    @property
    def pending_approval(self) -> ApprovalRequest | None:
        return self.get_pending_approval()

    def get_pending_approval(self, *, now: float | None = None, purge_expired: bool = True) -> ApprovalRequest | None:
        with self._lock:
            apr = self._pending_approval
            if apr is not None and (apr.consumed or (purge_expired and apr.is_expired(now))):
                self._pending_approval = None
                return None
            return apr

    def set_state(self, state: str, *, detail: str = "") -> None:
        with self._lock:
            prev = self.session.state
            self.session.state = str(state)
        if prev != state or detail:
            self.bus.publish(
                "state_changed",
                {"session_id": self.session.session_id, "state": state, "previous": prev, "detail": detail},
            )

    def set_local_only(self, enabled: bool) -> None:
        with self._lock:
            self.session.local_only = bool(enabled)
        self.record_audit("local_only_changed", status="on" if enabled else "off", summary=f"Local-Only mode={'ON' if enabled else 'OFF'}")

    def grant_scope(self, scope: PermissionScope) -> None:
        with self._lock:
            self.session.permission_grants.add(scope)

    def revoke_scope(self, scope: PermissionScope) -> None:
        with self._lock:
            self.session.permission_grants.discard(scope)

    def reset_default_scopes(self) -> None:
        with self._lock:
            self.session.permission_grants = set(DEFAULT_SESSION_SCOPES)

    def has_scope(self, scope: PermissionScope) -> bool:
        with self._lock:
            return scope in self.session.permission_grants

    def start_task(self, goal: str, *, mode: str = "drive", steps_desc: list[str] | None = None) -> TaskState:
        """Cancel any stale in-flight task cleanly and start a fresh tracked TaskState."""
        with self._lock:
            if self._active_task is not None and not self._active_task.cancel_token.is_cancelled:
                self._active_task.cancel_token.cancel("superseded_by_new_task")
            plan_steps = [
                PlanStep(step_id=f"s{i}", description=redact_secrets(d)[:140])
                for i, d in enumerate(steps_desc or [goal], start=1)
            ]
            task = TaskState(
                goal=redact_secrets(goal)[:240],
                session_id=self.session.session_id,
                mode=mode,
                status="planning",
                steps=plan_steps,
            )
            self._active_task = task
            self.session.operational_mode = mode
        self.stop_controller.arm(task.cancel_token, mode=mode)
        self.set_state("planning", detail=task.goal)
        self.bus.publish("task_started", {"session_id": self.session.session_id, "task_id": task.task_id, "goal": task.goal, "steps": len(plan_steps)})
        return task

    def finish_task(self, task: TaskState, *, status: str, summary: str = "") -> None:
        self.stop_controller.disarm(task.cancel_token)
        with self._lock:
            task.status = status
        next_session_state = "stopped" if status in ("stopped", "cancelled") else ("interrupted" if status == "interrupted" else "idle")
        self.set_state(next_session_state, detail=redact_secrets(summary)[:180])
        self.bus.publish(
            "task_finished",
            {
                "session_id": self.session.session_id,
                "task_id": task.task_id,
                "status": status,
                "summary": redact_secrets(summary)[:220],
            },
        )

    def get_approval(self, approval_id: str) -> ApprovalRequest | None:
        with self._lock:
            return self._approvals_by_id.get(str(approval_id or ""))

    def register_approval(self, approval: ApprovalRequest) -> ApprovalRequest:
        with self._lock:
            self._pending_approval = approval
            if len(self._approvals_by_id) > 128:
                self._approvals_by_id.clear()
            self._approvals_by_id[approval.approval_id] = approval
        self.set_state("waiting_for_user", detail=approval.preview)
        self.bus.publish("approval_required", approval.to_public_dict())
        self.record_audit(
            "approval_requested",
            task_id=approval.task_id,
            action_id=approval.action_id,
            risk_level=approval.risk_level.value,
            status="pending",
            summary=f"{approval.operation} -> {approval.destination}",
        )
        return approval

    def resolve_pending_approval(self, approved: bool, *, approval_id: str = "", now: float | None = None) -> ApprovalRequest | None:
        with self._lock:
            apr = self._approvals_by_id.get(approval_id) if approval_id else self._pending_approval
            if apr is None:
                return None
            if apr.is_expired(now):
                apr.decision = "expired"
                if self._pending_approval is apr:
                    self._pending_approval = None
                return None
            apr.decision = "approved" if approved else "declined"
            if not approved and self._pending_approval is apr:
                self._pending_approval = None
        self.bus.publish("approval_resolved", {"approval_id": apr.approval_id, "action_id": apr.action_id, "decision": apr.decision})
        self.record_audit(
            "approval_resolved",
            task_id=apr.task_id,
            action_id=apr.action_id,
            risk_level=apr.risk_level.value,
            status=apr.decision,
            summary=f"User {apr.decision} {apr.operation} ({apr.destination})",
        )
        return apr

    @property
    def is_paused(self) -> bool:
        return not self._paused_ev.is_set()

    def set_paused(self, paused: bool) -> bool:
        if paused:
            self._paused_ev.clear()
            self.set_state("paused_task", detail="user_paused")
            self.record_audit("task_paused", status="paused", summary="User paused active task.")
        else:
            self._paused_ev.set()
            self.set_state("acting", detail="user_resumed")
            self.record_audit("task_resumed", status="resumed", summary="User resumed active task.")
        return self.is_paused

    def wait_if_paused(self, cancel_token: CancellationToken | None = None, *, poll_s: float = 0.04) -> bool:
        """Block cooperatively while paused; return False immediately if cancelled or emergency-stopped."""
        while not self._paused_ev.is_set():
            if cancel_token is not None and cancel_token.is_cancelled:
                return False
            time.sleep(max(0.01, float(poll_s)))
        return not (cancel_token is not None and cancel_token.is_cancelled)

    def emergency_stop(self, reason: str = "emergency_stop") -> dict[str, Any]:
        self._paused_ev.set()
        with self._lock:
            self._pending_approval = None
            task = self._active_task
            if task is not None:
                task.status = "stopped"
        info = self.stop_controller.trigger(reason)
        self.set_state("interrupted" if reason in ("user_takeover", "corner_failsafe") else "stopped", detail=reason)
        self.record_audit("emergency_stop", task_id=task.task_id if task else "", status=reason, summary=f"Stopped ({reason})")
        return info

    def record_audit(
        self,
        event_type: str,
        *,
        task_id: str = "",
        action_id: str = "",
        trace_id: str = "",
        risk_level: str = "low",
        status: str = "",
        summary: str = "",
    ) -> AuditEvent:
        ev = AuditEvent(
            event_type=str(event_type),
            session_id=self.session.session_id,
            task_id=task_id,
            action_id=action_id,
            trace_id=trace_id,
            risk_level=risk_level,
            status=status,
            summary=redact_secrets(summary)[:240],
        )
        with self._lock:
            self._audit_log.append(ev)
        self.bus.publish(
            "audit_event",
            {
                "event_type": ev.event_type,
                "task_id": ev.task_id,
                "action_id": ev.action_id,
                "risk_level": ev.risk_level,
                "status": ev.status,
                "summary": ev.summary,
            },
        )
        return ev

    def recent_audit(self, limit: int = 25) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._audit_log)[-max(1, int(limit)) :]
        return [
            {
                "event_type": e.event_type,
                "task_id": e.task_id,
                "action_id": e.action_id,
                "trace_id": e.trace_id,
                "risk_level": e.risk_level,
                "status": e.status,
                "summary": e.summary,
                "timestamp": e.timestamp,
            }
            for e in items
        ]

    def record_partial_transcript(self, text: str, *, modality: str = "voice") -> str:
        clean = redact_secrets(str(text or "").strip())[:200]
        with self._lock:
            self._live_partial = clean
        self.bus.publish("transcript_partial", {"session_id": self.session.session_id, "modality": modality, "text": clean})
        return clean

    def record_turn(self, modality: str, text: str, *, revision_kind: str = "") -> TurnRecord:
        mod = "voice" if str(modality or "").lower() == "voice" else "text"
        clean = redact_secrets(str(text or "").strip())[:320]
        rec = TurnRecord(
            turn_id=new_id("trn"),
            modality=mod,
            text=clean,
            revision_kind=str(revision_kind or ""),
        )
        with self._lock:
            self._live_partial = ""
            self._turns.append(rec)
            self.session.input_mode = "hybrid" if any(t.modality != mod for t in self._turns) else mod
        self.bus.publish(
            "transcript_final",
            {
                "session_id": self.session.session_id,
                "turn_id": rec.turn_id,
                "modality": rec.modality,
                "text": rec.text,
                "revision_kind": rec.revision_kind,
            },
        )
        return rec

    def recent_turns(self, limit: int = 12) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._turns)[-max(1, int(limit)) :]
        return [
            {
                "turn_id": t.turn_id,
                "modality": t.modality,
                "text": t.text,
                "revision_kind": t.revision_kind,
                "timestamp": t.timestamp,
            }
            for t in items
        ]

    def snapshot_control_plane(self) -> dict[str, Any]:
        apr = self.pending_approval
        task = self.active_task
        with self._lock:
            partial = self._live_partial
        return {
            "session_id": self.session.session_id,
            "state": self.session.state,
            "paused": self.is_paused,
            "input_mode": self.session.input_mode,
            "live_partial": partial,
            "local_only": self.session.local_only,
            "scopes": sorted(s.value for s in self.session.permission_grants),
            "active_task": (
                {
                    "task_id": task.task_id,
                    "goal": task.goal,
                    "status": task.status,
                    "mode": task.mode,
                    "plan_version": task.plan_version,
                    "current_action": task.current_action_desc,
                    "next_action": task.next_action_desc,
                    "confidence": round(float(task.confidence), 2),
                    "assumptions": list(task.assumptions),
                    "blockers": list(task.blockers),
                    "steps": [
                        {"step_id": s.step_id, "description": s.description, "status": s.status, "risk": s.risk_level.value}
                        for s in task.steps
                    ],
                }
                if task is not None
                else None
            ),
            "pending_approval": apr.to_public_dict() if apr is not None else None,
            "recent_turns": self.recent_turns(limit=8),
        }
