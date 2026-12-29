"""CHIEF 5.0 Voice Session Manager — Always-On Conversation Mode, Local Interrupts & Pre-Task Feedback.

Implements Sections 3, 4, 5, 6, 7 & 8 of the Always-On Personal AI Assistant specification:
- Explicit assistant voice state machine:
  `standby -> wake_detected -> listening -> thinking -> speaking / working -> standby` (plus `waiting`, `error`, `muted`).
- Local in-memory acknowledgement chime (smooth dual-tone sine burst via sounddevice; zero disk files).
- Natural multi-turn ConversationSession with context carry-over (e.g. "Open Chrome" ->
  "Search for the latest AI developments" -> "Make a report" resolves cleanly to a report on
  "latest AI developments"), configurable follow-up timeout (default 15.0s), and manual standby phrases.
- 100% local voice interruptions (`Stop`, `Cancel`, `Pause`, `Resume`, `Hey CHIEF, listen`) with zero
  cloud dependency; `Stop` cancels only the active foreground/current task without killing unrelated
  background jobs unless explicitly asked ("stop all tasks").
- Short spoken pre-task acknowledgements before long-running workflows so the user never waits in silence.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

from .router import normalize_command_text

_MANUAL_STANDBY_RE = re.compile(
    r"^(?:that'?s\s+all|goodbye(?:\s+chief)?|bye(?:\s+chief)?|go\s+to\s+(?:sleep|standby)|"
    r"stand\s*by|standby\s+mode|sleep\s+now|thank\s+you(?:\s+chief)?(?:,\s*that'?s\s+all)?|no\s+thanks|nothing\s+else)$",
    re.I,
)

_LOCAL_STOP_RE = re.compile(
    r"^(?:(?:hey\s+)?chief[\s,:-]+)?(stop|cancel|abort|wait|enough|quiet|ruko|bas|chup)(?:[\s,]+(?:it|that|this|now|chief|please))?$",
    re.I,
)
_LOCAL_STOP_ALL_RE = re.compile(
    r"^(?:(?:hey\s+)?chief[\s,:-]+)?(?:stop\s+all(?:\s+tasks)?|cancel\s+all(?:\s+tasks)?|emergency\s+stop|stop\s+everything)$",
    re.I,
)
_LOCAL_PAUSE_RE = re.compile(r"^(?:(?:hey\s+)?chief[\s,:-]+)?pause(?:\s+(?:the\s+)?(?:current\s+)?task)?$", re.I)
_LOCAL_RESUME_RE = re.compile(r"^(?:(?:hey\s+)?chief[\s,:-]+)?resume(?:\s+(?:the\s+)?(?:current\s+)?task)?$", re.I)
_LOCAL_LISTEN_RE = re.compile(r"^(?:hey\s+)?chief[\s,:-]+listen(?:\s+to\s+me)?$", re.I)

_GENERIC_REPORT_RE = re.compile(
    r"^(?:make|create|write|prepare|generate)\s+(?:a\s+|an\s+|the\s+)?(report|presentation|powerpoint|slides|summary|document)(?:\s+from\s+(?:the\s+)?(?:research|that|this|it))?$",
    re.I,
)


def play_ack_chime(*, volume: float = 0.25) -> bool:
    """Play a gentle 140ms dual-tone ascending chime in memory via sounddevice (zero disk writes)."""
    try:
        import sounddevice as sd

        sr = 24000
        dur1, dur2 = 0.065, 0.085
        t1 = np.linspace(0.0, dur1, int(sr * dur1), endpoint=False, dtype=np.float32)
        t2 = np.linspace(0.0, dur2, int(sr * dur2), endpoint=False, dtype=np.float32)
        w1 = np.hanning(t1.size).astype(np.float32)
        w2 = np.hanning(t2.size).astype(np.float32)
        vol = max(0.05, min(0.6, float(volume)))
        tone = np.concatenate(
            [
                np.sin(2.0 * np.pi * 660.0 * t1) * w1 * vol,
                np.sin(2.0 * np.pi * 990.0 * t2) * w2 * vol,
            ]
        ).astype(np.float32)
        sd.play(tone, samplerate=sr, blocking=False)
        return True
    except Exception:
        return False


def pre_task_acknowledgement(command: str) -> str:
    """Return a concise natural spoken acknowledgement for multi-second workflows (empty for instant replies)."""
    low = normalize_command_text(command).lower()
    if any(w in low for w in ("powerpoint", "presentation", "slides", "slide deck")):
        return "I'll prepare your presentation."
    if any(w in low for w in ("excel", "spreadsheet", "workbook", "expense tracker", "dashboard")):
        return "I'll build your Excel workbook."
    if any(w in low for w in ("word report", "project report", "make a report", "create a report", "leave letter", "resume", "docx")):
        return "I'll create your report now."
    if " while " in low and any(w in low for w in ("research", "organiz", "downloads", "excel", "word", "csv")):
        return "Starting those tasks in parallel now."
    if low.startswith(("research ", "search for ", "search the web for ", "find the latest ")):
        return "I'm researching that now."
    if any(w in low for w in ("explain my screen", "explain screen", "what is on my screen")):
        return "Let me take a look at your screen."
    if re.match(r"^(?:generate|create|draw|make)\s+.*(?:image|anime|illustration|artwork|robot|landscape)", low):
        return "Creating your artwork now."
    return ""


@dataclass
class ConversationTurn:
    role: str
    text: str
    ts: float = field(default_factory=time.time)


class ConversationSession:
    """Tracks multi-turn voice conversation state, active topic context, and follow-up timeout."""

    def __init__(self, *, timeout_s: float = 15.0, max_turns: int = 24) -> None:
        self.timeout_s = max(3.0, min(120.0, float(timeout_s)))
        self.active: bool = False
        self.last_activity_ts: float = 0.0
        self.last_response_end_ts: float = 0.0
        self.last_app: str = ""
        self.last_topic: str = ""
        self.turns: deque[ConversationTurn] = deque(maxlen=max(6, int(max_turns)))
        self._lock = threading.Lock()

    def start(self, *, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            self.active = True
            self.last_activity_ts = ts

    def mark_response_complete(self, reply_text: str = "", *, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            self.last_response_end_ts = ts
            self.last_activity_ts = ts
            if reply_text:
                self.turns.append(ConversationTurn("assistant", reply_text))

    def record_user_command(self, command: str, *, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else float(now)
        clean = normalize_command_text(command).strip()
        low = clean.lower()
        with self._lock:
            self.active = True
            self.last_activity_ts = ts
            self.turns.append(ConversationTurn("user", clean))
            # Extract lightweight topic / app memory for natural follow-ups
            m_open = re.match(r"^(?:open|launch|start)\s+([a-z0-9 ]{2,28})$", low)
            if m_open:
                self.last_app = m_open.group(1).strip()
            m_search = re.match(r"^(?:search(?:\s+for|\s+google\s+for)?|research|look\s+up|find)\s+(.+)$", clean, re.I)
            if m_search:
                self.last_topic = m_search.group(1).strip(" .!?")
            m_about = re.search(r"\b(?:about|on)\s+([a-z0-9 ,'-]{3,70})$", clean, re.I)
            if m_about and any(w in low for w in ("presentation", "report", "slides", "research", "excel")):
                self.last_topic = m_about.group(1).strip(" .!?")

    def resolve_contextual_command(self, command: str) -> str:
        """Enrich elliptic follow-ups like 'Make a report' using the active conversation's recent topic."""
        clean = normalize_command_text(command).strip()
        m_rep = _GENERIC_REPORT_RE.match(clean.rstrip(".!?"))
        with self._lock:
            topic = self.last_topic
        if m_rep and topic:
            artifact = m_rep.group(1).lower()
            if artifact in ("presentation", "powerpoint", "slides"):
                return f"Create a PowerPoint presentation about {topic}"
            return f"Create a Word report about {topic}"
        return clean

    def is_within_followup(self, *, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            if not self.active:
                return False
            ref = max(self.last_response_end_ts, self.last_activity_ts)
            if ref <= 0.0:
                return False
            return (ts - ref) < self.timeout_s

    def check_timeout(self, *, now: float | None = None) -> bool:
        """Return True if an active conversation has timed out and transitioned back to standby."""
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            if not self.active:
                return False
            ref = max(self.last_response_end_ts, self.last_activity_ts)
            if ref > 0.0 and (ts - ref) >= self.timeout_s:
                self.active = False
                return True
        return False

    def end(self) -> None:
        with self._lock:
            self.active = False

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "active": self.active,
                "timeout_s": self.timeout_s,
                "last_app": self.last_app,
                "last_topic": self.last_topic,
                "turn_count": len(self.turns),
            }


class VoiceSessionManager:
    """Coordinates wake activation, natural conversation turns, local interrupts, and orb state transitions."""

    def __init__(
        self,
        *,
        conversation_timeout_s: float = 15.0,
        ack_chime: bool = True,
        on_state: Callable[[str], None] | None = None,
        on_speak: Callable[[str], None] | None = None,
        on_stop_speech: Callable[[], None] | None = None,
        on_stop_current: Callable[[], str] | None = None,
        on_stop_all: Callable[[], int] | None = None,
        on_pause_current: Callable[[], str] | None = None,
        on_resume_current: Callable[[], str] | None = None,
        on_dispatch_command: Callable[[str], None] | None = None,
    ) -> None:
        self.session = ConversationSession(timeout_s=conversation_timeout_s)
        self.ack_chime = bool(ack_chime)
        self.state = "standby"
        self.muted = False
        self.wake_language = "en"
        self.stt_language = "en-IN"
        self.on_state = on_state
        self.on_speak = on_speak
        self.on_stop_speech = on_stop_speech
        self.on_stop_current = on_stop_current
        self.on_stop_all = on_stop_all
        self.on_pause_current = on_pause_current
        self.on_resume_current = on_resume_current
        self.on_dispatch_command = on_dispatch_command
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None

    def set_state(self, st: str) -> None:
        with self._lock:
            self.state = st
        if self.on_state:
            try:
                self.on_state(st)
            except Exception:
                pass

    def set_timeout(self, timeout_s: float) -> None:
        self.session.timeout_s = max(3.0, min(120.0, float(timeout_s)))

    def set_muted(self, muted: bool) -> None:
        self.muted = bool(muted)
        self._cancel_timer()
        if self.muted:
            self.session.end()
            self.set_state("muted")
        else:
            self.set_state("standby")

    def _cancel_timer(self) -> None:
        with self._lock:
            t = self._timer
            self._timer = None
        if t is not None:
            try:
                t.cancel()
            except Exception:
                pass

    def _arm_standby_timer(self) -> None:
        self._cancel_timer()
        if self.muted or not self.session.active:
            return

        def _expire() -> None:
            if not self.muted and self.session.check_timeout():
                self.set_state("standby")

        t = threading.Timer(self.session.timeout_s + 0.15, _expire)
        t.daemon = True
        with self._lock:
            self._timer = t
        t.start()

    def handle_local_interrupt(self, text: str) -> dict[str, Any]:
        """Classify and execute 100% local voice interruptions without any cloud AI call."""
        clean = normalize_command_text(text).strip(" \t\r\n,.!?;:")
        if not clean:
            return {"handled": False, "kind": "none"}

        if _LOCAL_LISTEN_RE.match(clean):
            if self.on_stop_speech:
                self.on_stop_speech()
            self.session.start()
            if self.ack_chime:
                play_ack_chime()
            self.set_state("listening")
            self._arm_standby_timer()
            return {"handled": True, "kind": "listen", "reply": "Yes, I'm listening."}

        if _LOCAL_STOP_ALL_RE.match(clean):
            if self.on_stop_speech:
                self.on_stop_speech()
            n = self.on_stop_all() if self.on_stop_all else 0
            self.session.end()
            self.set_state("standby" if not self.muted else "muted")
            return {"handled": True, "kind": "stop_all", "cancelled_count": n, "reply": f"Stopped all tasks ({n})."}

        if _LOCAL_STOP_RE.match(clean):
            if self.on_stop_speech:
                self.on_stop_speech()
            detail = self.on_stop_current() if self.on_stop_current else "Stopped current action."
            self.session.mark_response_complete(detail)
            self.set_state("standby" if not self.muted else "muted")
            return {"handled": True, "kind": "stop_current", "reply": detail}

        if _LOCAL_PAUSE_RE.match(clean):
            if self.on_stop_speech:
                self.on_stop_speech()
            detail = self.on_pause_current() if self.on_pause_current else "Paused active task."
            return {"handled": True, "kind": "pause", "reply": detail}

        if _LOCAL_RESUME_RE.match(clean):
            detail = self.on_resume_current() if self.on_resume_current else "Resumed task."
            return {"handled": True, "kind": "resume", "reply": detail}

        if self.session.active and _MANUAL_STANDBY_RE.match(clean):
            self.session.end()
            self._cancel_timer()
            self.set_state("standby" if not self.muted else "muted")
            if self.on_speak:
                self.on_speak("Standing by.")
            return {"handled": True, "kind": "manual_standby", "reply": "Standing by."}

        return {"handled": False, "kind": "none"}

    def on_wake_detected(self, *, trailing_command: str = "") -> dict[str, Any]:
        """Handle local wake activation -> orb glow -> optional chime -> reply or immediate command."""
        if self.muted:
            return {"accepted": False, "reason": "muted"}
        if self.on_stop_speech:
            self.on_stop_speech()
        self.session.start()
        self.set_state("wake_detected")
        if self.ack_chime:
            play_ack_chime()
        cmd = str(trailing_command or "").strip()
        if not cmd:
            self.set_state("listening")
            if self.on_speak:
                self.on_speak("Yes, I'm listening.")
            self.session.mark_response_complete("Yes, I'm listening.")
            self._arm_standby_timer()
            return {"accepted": True, "mode": "wake_only", "reply": "Yes, I'm listening."}
        return self.on_user_utterance(cmd)

    def on_user_utterance(self, text: str) -> dict[str, Any]:
        """Process a recognized user command in an active conversation (local interrupt or contextual dispatch)."""
        if self.muted:
            return {"accepted": False, "reason": "muted"}
        intr = self.handle_local_interrupt(text)
        if intr.get("handled"):
            return {"accepted": True, "mode": intr["kind"], "reply": intr.get("reply", "")}

        resolved = self.session.resolve_contextual_command(text)
        self.session.record_user_command(resolved)
        self.set_state("thinking")
        ack = pre_task_acknowledgement(resolved)
        if ack and self.on_speak:
            self.on_speak(ack)
        if self.on_dispatch_command:
            self.on_dispatch_command(resolved)
        return {"accepted": True, "mode": "command", "resolved_command": resolved, "pre_ack": ack}

    def on_assistant_response_done(self, reply_text: str = "") -> None:
        if self.muted:
            self.set_state("muted")
            return
        self.session.mark_response_complete(reply_text)
        self.set_state("listening")
        self._arm_standby_timer()

    def snapshot(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "muted": self.muted,
            "ack_chime": self.ack_chime,
            "wake_language": self.wake_language,
            "stt_language": self.stt_language,
            "conversation": self.session.snapshot(),
        }
