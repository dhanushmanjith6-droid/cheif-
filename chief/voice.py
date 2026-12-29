"""Chief v3.0 Voice Engine — Ultron Continuous Listening + Pipelined Neural & Metallic TTS.

Architecture (aligned with thiruking/ultron-voice):
- Auto-fixes Windows laptop mic capture level to 100% at boot (`chief/mic_level.ps1`).
- Keeps ONE unbroken `sounddevice.InputStream(16000, 1, int16, blocksize=1280)` open on the
  best physical MME microphone (skipping Virtual / Stereo Mix / Hands-Free endpoints).
- Rolling 0.4s pre-buffer + exponential noise floor + hard speaker-echo drop (`ECHO_TAIL=0.85s`).
- Ultron Auto-Gain (`normalize_audio_gain`) lifting quiet laptop mic bursts (`0.004..0.28`) to
  `-11 dBFS` + `0.25s` trailing zero-padding so Whisper never clips final words ("WhatsApp", "Chief").
- Fuzzy wake matching (`difflib >= 0.72`), 8-second follow-up conversation window, optional
  Always-Direct command mode, and instant spoken stop (`stop/wait/enough/quiet/cancel/ruko/bas/chup`).
- Pipelined sentence-by-sentence `ChiefTTS` supporting natural Indian Neural voices (`Prabhat`,
  `Neerja`, Hindi, Telugu) AND pure-NumPy Ultron Deep Metallic DSP voice (`Christopher` + comb
  resonance + 21ms doubling + 46 Hz ring modulation), with real-time playback RMS callbacks so
  the HUD neural sphere pulses directly in sync with Chief's voice.
"""

from __future__ import annotations

import array
import base64
import ctypes
import difflib
import io
import json
import math
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from .providers import gemini_fast_generation_config, get_http_client, resolve_key
from .router import normalize_command_text
from .storage import redact_secrets

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_OPENAI_QUOTA_COOLDOWN_UNTIL = 0.0
_NOISE: list[float] = []
_FW_LOCK = threading.Lock()
_FW_MODEL: object | None = None
_FW_FAILED = False
_FW_WAKE_LOCK = threading.Lock()
_FW_WAKE_MODEL: object | None = None
_FW_WAKE_FAILED = False

SR = 16000
CHUNK = 1280  # 80 ms frames (Ultron exact cadence)
ECHO_TAIL = 1.15

_VIRTUAL_MIC_RE = re.compile(
    r"virtual|oculus|vad|stereo mix|sound mapper|hands-free|cable|voicemeeter|primary sound",
    re.I,
)

_STT_HOTWORDS = "Chief, Hey Chief, WhatsApp, Paint 3D, Spotify, YouTube, Telugu, Shin-chan"

_STT_INITIAL_PROMPT = (
    "Clear English voice commands and dictation: Hey Chief, open File Explorer, open WhatsApp, "
    "open Spotify, type bee, write hello world, search files, pause, mute."
)

_INSTANT_SAFE_FAST_CMDS: frozenset[str] = frozenset(
    {
        "pause", "resume", "mute", "unmute", "next", "previous", "next video", "previous video",
        "volume up", "volume down", "increase volume", "decrease volume",
        "increase brightness", "decrease brightness",
        "open youtube", "open spotify", "open whatsapp", "open chrome", "open edge",
        "open notepad", "open paint", "open paint 3d", "open calculator",
        "open file explorer", "open files", "open file",
    }
)

_POLITE_PREFIX_RE = re.compile(
    r"^(?:(?:please|can\s+you|could\s+you|would\s+you|will\s+you|kindly|just|hey|ok|okay)\s+)+",
    re.I,
)

_DIRECT_CMD_START_RE = re.compile(
    r"^(?:open|launch|start|close|go\s+to|play|watch|listen|draw|sketch|paint|create|make|"
    r"generate|render|write|type|search|google|find|click|scroll|next|previous|prev|"
    r"new\s+tab|close\s+tab|explain|describe|summarize|read|analyze|what(?:'s|\s+is)\s+on|"
    r"what(?:'s|\s+is)\s+(?:the\s+)?(?:time|date|weather|battery)|what\s+time|tell\s+me|"
    r"how(?:'s|\s+is)\s+my\s+(?:pc|system|battery|cpu|ram)|remind\s+me|remember\s+|take\s+a?\s*screenshot|"
    r"increase|decrease|raise|lower|reduce|turn\s+up|turn\s+down|set\s+(?:the\s+)?(?:volume|brightness)|"
    r"brightness|dim|brighter|dimmer|louder|quieter|mute|unmute|volume|"
    r"mail|email|send\s+(?:an?\s+)?(?:e-?mail|mail)|compose|draft|"
    r"pause|resume|switch|edit|animate|show|who\s+is|what\s+is|why\s+|yes|cancel)\b",
    re.I,
)

_DIRECT_CMD_EXACT: frozenset[str] = frozenset(
    {
        "drive mode", "dry run", "dry run mode", "guide mode", "background mode",
        "hands free", "hands free mode", "enable hands free", "disable hands free",
        "copy", "paste", "save", "undo", "redo", "refresh", "reload",
        "zoom in", "zoom out", "full screen", "fullscreen", "show desktop",
        "next song", "skip song", "previous song", "explain screen", "explain my screen",
        "system status", "battery status", "my reminders", "what do you remember",
        "who are you", "mute", "unmute", "louder", "quieter", "brighter", "dimmer",
        "weather", "time", "yes", "yeah", "confirm", "cancel",
    }
)

_HALLUCINATION_RE = re.compile(
    r"^\W*(thank you|thanks|thanks for watching|you|bye|\.+|okay|ok|hmm+|uh+|um+|silence|all right|alright)\W*$",
    re.I,
)

_STOP_RE = re.compile(
    r"^\W*(?:ok(?:ay)?\s+)?(?:(?:hey\s+)?chief\s+)?(stop|wait|enough|quiet|shut up|cancel|abort|ruko|bas|chup|stop everything|emergency stop)\b[\s,.!]*(?:chief|please)?[\s,.!]*$",
    re.I,
)

_NOT_WAKE_WORD = re.compile(
    r"^(brief|belief|relief|grief|thief|beef|reef|cliff|chiffon|leaflet|chieftain|achieve|achieved)$",
    re.I,
)

_WAKE_RE = re.compile(
    r"^\s*(?:(?:hey|hi|he|ok|okay|hello|yo|excuse\s+me)\s+)?(?:chief|chiefs|cheif|chef|sheef|shief|chif|chife|cheef|chieff)(?:[\s,.:;!?-]+(.*))?$",
    re.I,
)
_WAKE_ANY_RE = re.compile(
    r"\b(?:chief|chiefs|cheif|chef|sheef|shief|chif|chife|cheef|chieff)\b",
    re.I,
)
_BARE_MISHEARD_RE = re.compile(r"^\s*(?:hey\s+cheese|hey\s+cheap|hey\s+she\s+if)(?:[\s,.:;!?-]+(.*))?$", re.I)

_STOP_PHRASES: frozenset[str] = frozenset(
    {
        "stop", "wait", "enough", "quiet", "shut up", "cancel", "ruko", "bas", "chup",
        "stop everything", "emergency stop", "chief stop", "stop chief", "hey chief stop",
    }
)
_SELF_ECHO_PHRASES: frozenset[str] = frozenset(
    {
        "yes i'm listening", "yes i am listening", "yes i am saying", "yes sir",
        "i'm listening", "i am listening", "listening", "systems online", "chief online",
        "chief online sir", "stopped",
    }
)


INDIAN_VOICES: dict[str, str] = {
    "Indian Male (Prabhat)": "en-IN-PrabhatNeural",
    "Ultron Deep Metallic (Christopher)": "ultron:en-US-ChristopherNeural",
    "Indian Female (Neerja Expressive)": "en-IN-NeerjaExpressiveNeural",
    "Indian Female (Neerja)": "en-IN-NeerjaNeural",
    "Hindi Male (Madhur)": "hi-IN-MadhurNeural",
    "Hindi Female (Swara)": "hi-IN-SwaraNeural",
    "Telugu Male (Mohan)": "te-IN-MohanNeural",
    "Telugu Female (Shruti)": "te-IN-ShrutiNeural",
}
VOICE_CATALOG = INDIAN_VOICES

DEFAULT_VOICE = os.getenv("CHIEF_VOICE", "en-IN-PrabhatNeural").strip() or "en-IN-PrabhatNeural"


# ---------------------------------------------------------------------------
# Mic Discovery, Windows 100% Capture Fix & Audio Gain Normalization
# ---------------------------------------------------------------------------
def fix_mic_level() -> str:
    """Set Windows default capture microphone volume to 100% and unmute (`chief/mic_level.ps1`)."""
    if os.name != "nt":
        return "skipped (non-Windows)"
    script = Path(__file__).with_name("mic_level.ps1")
    if not script.is_file():
        return "mic_level.ps1 missing"
    try:
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=_CREATE_NO_WINDOW,
        )
        return (out.stdout or "").strip() or "mic level checked"
    except Exception as exc:
        return f"mic level skipped: {exc}"


def list_mics() -> list[str]:
    """Return physical MME microphones on Windows (skipping virtual/stereo-mix endpoints)."""
    try:
        import sounddevice as sd

        hostapis = sd.query_hostapis()
        mme = next((i for i, h in enumerate(hostapis) if h.get("name") == "MME"), None)
        devs = sd.query_devices()
        names = [
            d["name"]
            for d in devs
            if d.get("max_input_channels", 0) > 0
            and (mme is None or d.get("hostapi") == mme)
            and not _VIRTUAL_MIC_RE.search(d.get("name", ""))
        ]
        return names or [d["name"] for d in devs if d.get("max_input_channels", 0) > 0][:6]
    except Exception:
        return []


def pick_mic(wanted: str = "") -> int | None:
    """Choose the requested physical mic, else the default non-virtual MME input."""
    try:
        import sounddevice as sd

        hostapis = sd.query_hostapis()
        mme = next((i for i, h in enumerate(hostapis) if h.get("name") == "MME"), None)
        devs = sd.query_devices()
        mics = [
            (i, d["name"])
            for i, d in enumerate(devs)
            if d.get("max_input_channels", 0) > 0 and (mme is None or d.get("hostapi") == mme)
        ]
        if wanted:
            hit = next((i for i, n in mics if wanted.lower() in n.lower()), None)
            if hit is not None:
                return hit
        default = sd.default.device[0] if sd.default.device is not None else None
        if default is not None and default >= 0:
            try:
                dname = sd.query_devices(default)["name"]
                if not _VIRTUAL_MIC_RE.search(dname):
                    return int(default)
            except Exception:
                pass
        return next((i for i, n in mics if not _VIRTUAL_MIC_RE.search(n)), mics[0][0] if mics else None)
    except Exception:
        return None


def normalize_audio_gain(audio: np.ndarray) -> np.ndarray:
    """Ultron `_gain`: lift quiet laptop speech (`0.004..0.28`) to `-11 dBFS` (max 24x) before Whisper."""
    if not isinstance(audio, np.ndarray) or not audio.size:
        return audio
    peak = float(np.abs(audio).max())
    if peak <= 0.0:
        return audio
    full = 1.0 if audio.dtype.kind == "f" else 32768.0
    level = peak / full
    if level < 0.0018 or level >= 0.28:
        return audio
    factor = min(0.28 / level, 36.0)
    return (audio.astype(np.float32) * factor).astype(audio.dtype)


# ---------------------------------------------------------------------------
# Pure-NumPy Ultron Deep Metallic Voice DSP (Zero SciPy Dependency)
# ---------------------------------------------------------------------------
def apply_ultron_fx(audio: np.ndarray, sr: int, amount: float = 1.0) -> np.ndarray:
    """Metallic comb resonance (~118 Hz) + 21ms doubling + sub-bass warmth + 46 Hz ring mod."""
    x = audio.mean(axis=1) if audio.ndim > 1 else audio
    x = np.asarray(x, dtype=np.float32)
    if x.size == 0 or amount <= 0.0:
        return x

    n = x.size
    # 1) ~118 Hz hollow metal-mask comb resonance (6 exponentially decaying taps, pure numpy)
    d = max(1, int(sr * 0.0085))
    comb = x.copy()
    gain = 0.5
    for k in range(1, 7):
        off = k * d
        if off >= n:
            break
        comb[off:] += gain * x[:-off]
        gain *= 0.5

    # 2) 21ms layered second voice
    d_late = max(1, int(sr * 0.021))
    late = np.zeros_like(x)
    if d_late < n:
        late[d_late:] = x[:-d_late]

    # 3) Warm low-pass (~260 Hz) via fast boxcar cascade (zero scipy needed)
    win = max(3, int(sr / 260))
    kernel = np.ones(win, dtype=np.float32) / float(win)
    low = np.convolve(np.convolve(x, kernel, mode="same"), kernel, mode="same").astype(np.float32)

    # 4) Subtle 46 Hz metallic ring modulation
    t = np.arange(n, dtype=np.float32) / float(max(1, sr))
    ring = x * np.sin(2.0 * np.pi * 46.0 * t)

    y = x + float(amount) * (0.32 * comb + 0.28 * late + 0.55 * low + 0.12 * ring)
    peak = float(np.max(np.abs(y))) or 1.0
    return (y / peak * 0.90).astype(np.float32)


def _decode_mp3_to_float32(mp3_bytes: bytes) -> tuple[np.ndarray, int] | None:
    """Decode Edge-TTS MP3 bytes in memory using PyAV (`av`, shipped with faster-whisper)."""
    try:
        import av

        with av.open(io.BytesIO(mp3_bytes), format="mp3") as container:
            stream = next((s for s in container.streams if s.type == "audio"), None)
            if stream is None:
                return None
            sr = int(stream.rate or 24000)
            chunks: list[np.ndarray] = []
            for frame in container.decode(stream):
                arr = frame.to_ndarray()
                if arr.ndim == 2:
                    arr = arr.mean(axis=0) if arr.shape[0] <= 8 else arr.mean(axis=1)
                if arr.dtype == np.int16:
                    arr = arr.astype(np.float32) / 32768.0
                elif arr.dtype == np.int32:
                    arr = arr.astype(np.float32) / 2147483648.0
                else:
                    arr = arr.astype(np.float32)
                chunks.append(arr.reshape(-1))
            if not chunks:
                return None
            return np.concatenate(chunks).astype(np.float32), sr
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Wake Word & Direct Command Helpers
# ---------------------------------------------------------------------------
def is_likely_direct_command(text: str) -> bool:
    """Return True when an utterance looks like a direct action/app/PC command (no wake word needed)."""
    low = str(text or "").strip(" \t\r\n,.!?;:").lower()
    if not low or len(low.split()) > 22:
        return False
    low = _POLITE_PREFIX_RE.sub("", low).strip()
    if not low:
        return False
    if low in _DIRECT_CMD_EXACT:
        return True
    return bool(_DIRECT_CMD_START_RE.match(low))


def is_valid_hands_free_utterance(text: str) -> bool:
    """In Hands-Free Mode, accept any clear command or question (2+ words or known 1-word action)."""
    cleaned = str(text or "").strip(" \t\r\n,.!?;:")
    if not cleaned or _HALLUCINATION_RE.match(cleaned):
        return False
    low = cleaned.lower()
    low_plain = re.sub(r"[^\w\s']", "", low).strip()
    if low in _SELF_ECHO_PHRASES or low_plain in _SELF_ECHO_PHRASES:
        return False
    if is_likely_direct_command(cleaned):
        return True
    words = [w for w in low_plain.split() if len(w) >= 2]
    return len(words) >= 2


def _near_wake(token: str) -> bool:
    """Fuzzy match Whisper misspellings of 'Chief' (difflib >= 0.72), blocking common rhymes."""
    letters = re.sub(r"[^a-z]", "", str(token or "").lower())
    if len(letters) < 4 or _NOT_WAKE_WORD.match(letters):
        return False
    if _WAKE_ANY_RE.fullmatch(letters):
        return True
    return any(difflib.SequenceMatcher(None, letters, name).ratio() >= 0.72 for name in ("chief", "chiefs", "sheef", "cheef"))


def _is_wake_text(heard: str) -> bool:
    norm = normalize_command_text(heard)
    return bool(_WAKE_ANY_RE.search(norm)) or bool(_BARE_MISHEARD_RE.match(norm)) or any(
        _near_wake(word) for word in norm.split()
    )


def _strip_wake(text: str) -> str:
    """Remove leading 'Hey Chief' (or close misspelling) cleanly from a transcript."""
    cleaned = normalize_command_text(text).strip(" \t\r\n,.!?;:")
    if not cleaned:
        return ""
    m = _WAKE_RE.match(cleaned) or _BARE_MISHEARD_RE.match(cleaned)
    if m:
        return (m.group(1) or "").strip(" \t\r\n,.!?;:-")
    # Handle leading greeting + fuzzy token ("hey cheef open youtube")
    words = cleaned.split()
    if len(words) >= 2 and words[0].lower().strip(",.") in ("hey", "hi", "he", "ok", "okay", "hello", "yo") and _near_wake(words[1]):
        return " ".join(words[2:]).strip(" \t\r\n,.!?;:-")
    if words and _near_wake(words[0]):
        return " ".join(words[1:]).strip(" \t\r\n,.!?;:-")
    return cleaned


def resolve_voice(choice: str | None) -> str:
    raw = str(choice or "").strip()
    if not raw:
        return DEFAULT_VOICE
    return INDIAN_VOICES.get(raw, raw)


_PRONUNCIATION_MAP: tuple[tuple[str, str], ...] = (
    (r"\bCHIEF\b", "Chief"),
    (r"\bDeepSeek\b", "Deep Seek"),
    (r"\bPPTX\b", "PowerPoint"),
    (r"\bXLSX\b", "Excel"),
    (r"\bDOCX\b", "Word"),
    (r"\bUIA\b", "U I A"),
    (r"\bAPI\b", "A P I"),
    (r"\bCPU\b", "C P U"),
)


def clean_speech_text(text: str) -> str:
    """Strip markdown/URLs and apply pronunciation cleanup so Chief speaks naturally like a human."""
    s = str(text or "").strip()
    if not s:
        return ""
    s = re.sub(r"https?://\S+", "the link", s)
    s = re.sub(r"[`*_#>\[\]{}|~]+", " ", s)
    for pat, repl in _PRONUNCIATION_MAP:
        s = re.sub(pat, repl, s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:360]


@dataclass(frozen=True)
class WakeParse:
    triggered: bool
    command: str
    wake_only: bool


def _strip_repeated_wake_tail(tail: str) -> str:
    clean = str(tail or "").strip(" \t\r\n,.!?;:-")
    if not clean:
        return ""
    toks = [re.sub(r"[^a-z0-9]", "", w.lower()) for w in clean.split() if re.sub(r"[^a-z0-9]", "", w.lower())]
    if toks and all(t in ("hey", "hi", "ok", "okay", "hello", "yo", "chief", "chiefs", "cheif", "sheef", "cheef") for t in toks):
        return ""
    return clean


def parse_wake(text: str) -> WakeParse:
    cleaned = normalize_command_text(text).strip(" \t\r\n,.!?;:")
    if not cleaned:
        return WakeParse(False, "", False)
    m = _WAKE_RE.match(cleaned) or _BARE_MISHEARD_RE.match(cleaned)
    if m:
        tail = _strip_repeated_wake_tail(m.group(1) or "")
        return WakeParse(True, tail, not bool(tail))
    words = cleaned.split()
    if len(words) >= 2 and words[0].lower().strip(",.") in ("hey", "hi", "he", "ok", "okay", "hello") and _near_wake(words[1]):
        tail = _strip_repeated_wake_tail(" ".join(words[2:]))
        return WakeParse(True, tail, not bool(tail))
    if words and _near_wake(words[0]):
        tail = _strip_repeated_wake_tail(" ".join(words[1:]))
        return WakeParse(True, tail, not bool(tail))
    return WakeParse(False, "", False)


# ---------------------------------------------------------------------------
# Faster-Whisper Lazy Loaders (Offline-First int8 CPU: zero network stall)
# ---------------------------------------------------------------------------
def _get_wake_whisper():
    """Ultra-fast int8 `tiny.en` wake detector (offline-first, ~750ms) so startup never stalls."""
    global _FW_WAKE_MODEL, _FW_WAKE_FAILED
    if _FW_WAKE_FAILED:
        return _get_faster_whisper()
    if _FW_WAKE_MODEL is not None:
        return _FW_WAKE_MODEL
    with _FW_WAKE_LOCK:
        if _FW_WAKE_MODEL is not None:
            return _FW_WAKE_MODEL
        if _FW_WAKE_FAILED:
            return _get_faster_whisper()
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        try:
            from faster_whisper import WhisperModel
        except Exception:
            _FW_WAKE_FAILED = True
            return None
        wake_name = os.getenv("CHIEF_WAKE_WHISPER_MODEL", "tiny.en").strip() or "tiny.en"
        threads = max(2, min(6, os.cpu_count() or 4))
        for local_only in (True, False):
            try:
                _FW_WAKE_MODEL = WhisperModel(
                    wake_name,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=threads,
                    local_files_only=local_only,
                )
                return _FW_WAKE_MODEL
            except Exception:
                continue
        _FW_WAKE_FAILED = True
        return _get_faster_whisper()


def _get_faster_whisper():
    """Offline-first int8 Whisper command model (uses cached base.en/tiny.en instantly, no HF stall)."""
    global _FW_MODEL, _FW_FAILED
    if _FW_FAILED:
        return None
    if _FW_MODEL is not None:
        return _FW_MODEL
    with _FW_LOCK:
        if _FW_MODEL is not None:
            return _FW_MODEL
        if _FW_FAILED:
            return None
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        try:
            from faster_whisper import WhisperModel
        except Exception:
            _FW_FAILED = True
            return None
        env_model = os.getenv("CHIEF_WHISPER_MODEL", "").strip()
        candidates: list[str] = []
        # Prefer high-accuracy cached small.en / base.en for command spelling before falling back to tiny.en
        for name in (env_model, "small.en", "base.en", "tiny.en", "base"):
            if name and name not in candidates:
                candidates.append(name)
        threads = max(2, min(6, os.cpu_count() or 4))
        wake_name = os.getenv("CHIEF_WAKE_WHISPER_MODEL", "tiny.en").strip() or "tiny.en"
        # Pass 1: Always prefer an already-cached local model (0ms network overhead, never hangs on HF Hub)
        for model_name in candidates:
            if model_name == wake_name and _FW_WAKE_MODEL is not None:
                _FW_MODEL = _FW_WAKE_MODEL
                return _FW_MODEL
            try:
                _FW_MODEL = WhisperModel(
                    model_name,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=threads,
                    local_files_only=True,
                )
                return _FW_MODEL
            except Exception:
                continue
        # Pass 2: Only hit HuggingFace network if ZERO models are cached locally
        for model_name in candidates:
            try:
                _FW_MODEL = WhisperModel(
                    model_name,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=threads,
                    local_files_only=False,
                )
                return _FW_MODEL
            except Exception:
                continue
        _FW_FAILED = True
        return None


def prewarm_stt() -> None:
    """Warm both fast wake (`tiny.en`) and command (`base.en`) faster-whisper models in background."""
    def _warm() -> None:
        _get_wake_whisper()
        _get_faster_whisper()

    threading.Thread(target=_warm, daemon=True, name="chief-stt-prewarm").start()


# ---------------------------------------------------------------------------
# Pipelined Natural Indian Neural + Ultron Metallic TTS (`ChiefTTS`)
# ---------------------------------------------------------------------------
def _expected_voice_gender(voice: str) -> str:
    """Infer target gender from a configured Edge-TTS voice name so offline fallback never flips gender."""
    low = str(voice or "").lower()
    if any(tok in low for tok in ("neerja", "swara", "shruti", "female", "zira", "heera")):
        return "Female"
    return "Male"


class ChiefTTS:
    """Ultron-style pipelined mouth: pre-synthesizes sentence N+1 while sentence N plays."""

    def __init__(
        self,
        enabled: bool = True,
        voice: str | None = None,
        rate: str = "+8%",
        speed: float = 1.0,
        volume: float = 0.95,
        on_level: Callable[[float], None] | None = None,
    ) -> None:
        self.enabled = bool(enabled)
        self.voice = resolve_voice(voice)
        self.speed = max(0.70, min(1.60, float(speed)))
        self.volume = max(0.05, min(1.0, float(volume)))
        self.rate = rate if abs(self.speed - 1.0) < 0.01 else self._speed_to_edge_rate(self.speed)
        self.on_level = on_level
        self._lock = threading.Lock()
        self._playback_lock = threading.Lock()
        self._speaking = False
        self._gen = 0
        self._mci_alias: str | None = None
        self._proc: subprocess.Popen | None = None
        self._cache: dict[tuple[str, str], bytes] = {}
        self.last_spoken_end: float = 0.0
        self.current_spoken_text: str = ""

        # Pipelined sentence queues (Ultron Mouth architecture)
        self._in_q: queue.Queue[tuple[int, str, str]] = queue.Queue()
        self._ready_q: queue.Queue[tuple[int, str, str, bytes | None]] = queue.Queue()
        threading.Thread(target=self._synth_worker, daemon=True, name="chief-tts-synth").start()
        threading.Thread(target=self._play_worker, daemon=True, name="chief-tts-play").start()

    @staticmethod
    def _speed_to_edge_rate(speed: float) -> str:
        pct = int(round((max(0.70, min(1.60, float(speed))) - 1.0) * 100.0))
        return f"+{pct}%" if pct >= 0 else f"{pct}%"

    def set_speed(self, speed: float) -> str:
        sp = max(0.70, min(1.60, float(speed)))
        with self._lock:
            self.speed = sp
            self.rate = self._speed_to_edge_rate(sp)
            self._cache.clear()
        return self.rate

    def set_volume(self, volume: float) -> float:
        vol = max(0.05, min(1.0, float(volume)))
        with self._lock:
            self.volume = vol
        return vol

    def prewarm_common(self) -> None:
        """Pre-synthesize common short replies in background for instant playback."""
        if not self.enabled:
            return

        def _bg() -> None:
            for phrase in ("Chief online, sir.", "Yes, sir?", "Yes? I'm listening.", "Done.", "Stopped."):
                try:
                    self.synthesize_mp3(phrase)
                except Exception:
                    break

        threading.Thread(target=_bg, daemon=True, name="chief-tts-prewarm").start()

    def set_voice(self, choice: str) -> str:
        resolved = resolve_voice(choice)
        with self._lock:
            self.voice = resolved
        return resolved

    @property
    def is_speaking(self) -> bool:
        with self._lock:
            if self._speaking:
                return True
            if self._proc is not None and self._proc.poll() is None:
                return True
        return not self._in_q.empty() or not self._ready_q.empty()

    @staticmethod
    def _mci(cmd: str) -> int:
        if os.name != "nt":
            return -1
        try:
            return int(ctypes.windll.winmm.mciSendStringW(cmd, None, 0, 0))
        except Exception:
            return -1

    def synthesize_mp3(self, text: str, voice: str | None = None) -> bytes | None:
        v = voice or self.voice
        snippet = clean_speech_text(text)
        if not snippet:
            return None
        cached = self._cache.get((v, snippet))
        if cached:
            return cached
        is_ultron = v.startswith("ultron:")
        edge_voice = v.split(":", 1)[1] if is_ultron else v
        import asyncio
        try:
            import edge_tts
        except Exception:
            return None

        async def _fetch() -> bytes:
            pitch = "-12Hz" if is_ultron else ("-1Hz" if "Prabhat" in edge_voice else "+0Hz")
            rate = "-6%" if is_ultron else self.rate
            comm = edge_tts.Communicate(snippet, voice=edge_voice, rate=rate, pitch=pitch)
            chunks: list[bytes] = []
            async for item in comm.stream():
                if item.get("type") == "audio" and item.get("data"):
                    chunks.append(item["data"])
            return b"".join(chunks)

        for attempt in range(2):
            loop = asyncio.new_event_loop()
            try:
                audio = loop.run_until_complete(asyncio.wait_for(_fetch(), timeout=8.5))
                if audio and len(audio) > 512:
                    if len(snippet) <= 95 and len(self._cache) < 48:
                        self._cache[(v, snippet)] = audio
                    return audio
            except Exception:
                if attempt == 0:
                    time.sleep(0.22)
            finally:
                loop.close()
        return None

    def _play_pcm_with_meter(self, audio: np.ndarray, sr: int, gen: int) -> str:
        """Play float32 PCM through sounddevice in 40ms frames, streaming live RMS to HUD sphere.

        Returns one of: 'ok', 'interrupted', 'partial', 'failed'.
        """
        played_frames = 0
        try:
            import sounddevice as sd

            step = max(256, int(sr * 0.04))
            with sd.OutputStream(samplerate=sr, channels=1, dtype="float32") as out:
                for pos in range(0, len(audio), step):
                    with self._lock:
                        if gen != self._gen:
                            return "interrupted"
                        vol = self.volume
                    block = np.clip(audio[pos : pos + step] * float(vol), -1.0, 1.0)
                    if self.on_level is not None:
                        rms = float(np.sqrt(np.mean(block * block))) if block.size else 0.0
                        try:
                            self.on_level(min(1.0, rms * 3.8))
                        except Exception:
                            pass
                    out.write(block.reshape(-1, 1))
                    played_frames += int(block.size)
            return "ok"
        except Exception:
            if sr > 0 and played_frames >= int(sr * 0.25):
                return "partial"
            return "failed"
        finally:
            if self.on_level is not None:
                try:
                    self.on_level(0.0)
                except Exception:
                    pass

    def _play_mp3(self, data: bytes, gen: int, voice: str = "") -> bool:
        with self._playback_lock:
            with self._lock:
                if gen != self._gen:
                    return True
            # Prefer in-memory PyAV decode -> sounddevice so Ultron metallic FX & HUD voice-sync work seamlessly
            decoded = _decode_mp3_to_float32(data)
            if decoded is not None:
                pcm, sr = decoded
                if voice.startswith("ultron:"):
                    pcm = apply_ultron_fx(pcm, sr, amount=float(os.getenv("CHIEF_ULTRON_FX", "1.0")))
                status = self._play_pcm_with_meter(pcm, sr, gen)
                if status in ("ok", "interrupted", "partial"):
                    return True

            if os.name != "nt":
                return False
            with self._lock:
                if gen != self._gen:
                    return True
            tmp: Path | None = None
            alias = f"chief_v3_tts_{gen}_{uuid.uuid4().hex[:6]}"
            try:
                with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
                    tmp = Path(tf.name)
                    tf.write(data)
                with self._lock:
                    if gen != self._gen:
                        return True
                    self._mci_alias = alias
                if self._mci(f'open "{tmp}" type mpegvideo alias {alias}') != 0:
                    return False
                rc = self._mci(f"play {alias} wait")
                self._mci(f"close {alias}")
                with self._lock:
                    if gen != self._gen:
                        return True
                return rc == 0
            except Exception:
                self._mci(f"close {alias}")
                with self._lock:
                    if gen != self._gen:
                        return True
                return False
            finally:
                with self._lock:
                    if self._mci_alias == alias:
                        self._mci_alias = None
                if tmp is not None:
                    try:
                        tmp.unlink(missing_ok=True)
                    except Exception:
                        pass

    def _sapi_fallback(self, snippet: str, gen: int, voice: str = "") -> None:
        safe = snippet.replace("'", "''")
        want_gender = _expected_voice_gender(voice or self.voice)
        sapi_rate = max(-4, min(6, int(round((self.speed - 1.0) * 8.0))))
        sapi_vol = max(10, min(100, int(round(self.volume * 100.0))))
        ps = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.Rate = {sapi_rate}; $s.Volume = {sapi_vol}; "
            f"$want = '{want_gender}'; "
            "$all = $s.GetInstalledVoices() | Where-Object { $_.Enabled }; "
            "$v = $all | Where-Object { $_.VoiceInfo.Culture.Name -eq 'en-IN' -and $_.VoiceInfo.Gender -eq $want } | Select-Object -First 1; "
            "if (-not $v) { $v = $all | Where-Object { $_.VoiceInfo.Culture.Name -like 'en-*' -and $_.VoiceInfo.Gender -eq $want } | Select-Object -First 1 }; "
            "if (-not $v) { $v = $all | Where-Object { $_.VoiceInfo.Gender -eq $want } | Select-Object -First 1 }; "
            "if ($v) { $s.SelectVoice($v.VoiceInfo.Name) }; "
            f"$s.Speak('{safe}'); $s.Dispose()"
        )
        with self._playback_lock:
            try:
                with self._lock:
                    if gen != self._gen:
                        return
                proc = subprocess.Popen(
                    ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                    creationflags=_CREATE_NO_WINDOW,
                )
                with self._lock:
                    if gen != self._gen:
                        proc.terminate()
                        return
                    self._proc = proc
                proc.wait(timeout=18)
            except Exception:
                pass
            finally:
                with self._lock:
                    if self._proc is not None and self._proc.poll() is not None:
                        self._proc = None

    def _synth_worker(self) -> None:
        while True:
            gen, snippet, voice = self._in_q.get()
            with self._lock:
                if gen != self._gen:
                    continue
            mp3 = self.synthesize_mp3(snippet, voice)
            self._ready_q.put((gen, snippet, voice, mp3))

    def _play_worker(self) -> None:
        while True:
            gen, snippet, voice, mp3 = self._ready_q.get()
            with self._lock:
                if gen != self._gen:
                    continue
                self._speaking = True
                self.current_spoken_text = snippet
            try:
                if mp3 and self._play_mp3(mp3, gen, voice):
                    pass
                else:
                    with self._lock:
                        still = gen == self._gen
                    if still:
                        self._sapi_fallback(snippet, gen, voice)
            finally:
                with self._lock:
                    if gen == self._gen:
                        self._speaking = False
                        self.last_spoken_end = time.monotonic()

    def queue_sentence(self, text: str) -> None:
        """Enqueue a sentence to play immediately after any queued sentence (no cut-off)."""
        if not self.enabled or os.name != "nt":
            return
        snippet = clean_speech_text(text)
        if not snippet or not re.search(r"[a-z0-9]", snippet, re.I):
            return
        with self._lock:
            gen = self._gen
            voice = self.voice
        self._in_q.put((gen, snippet, voice))

    def speak(self, text: str, blocking: bool = False) -> None:
        if not self.enabled or os.name != "nt":
            return
        snippet = clean_speech_text(text)
        if not snippet:
            return
        self.stop()
        with self._lock:
            self._gen += 1
            gen = self._gen
            voice = self.voice
            if blocking:
                self._speaking = True
                self.current_spoken_text = snippet

        if blocking:
            try:
                mp3 = self.synthesize_mp3(snippet, voice)
                with self._lock:
                    if gen != self._gen:
                        return
                if mp3 and self._play_mp3(mp3, gen, voice):
                    return
                with self._lock:
                    if gen != self._gen:
                        return
                self._sapi_fallback(snippet, gen, voice)
            finally:
                with self._lock:
                    if gen == self._gen:
                        self._speaking = False
                        self.last_spoken_end = time.monotonic()
        else:
            self._in_q.put((gen, snippet, voice))

    def stop(self) -> None:
        with self._lock:
            self._gen += 1
            self._speaking = False
            self.current_spoken_text = ""
            alias = self._mci_alias
            self._mci_alias = None
            proc = self._proc
            self._proc = None
        # Drain pending queues so old sentences never bleed through
        for q in (self._in_q, self._ready_q):
            while True:
                try:
                    q.get_nowait()
                except queue.Empty:
                    break
        if alias:
            self._mci(f"stop {alias}")
            self._mci(f"close {alias}")
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        if self.on_level is not None:
            try:
                self.on_level(0.0)
            except Exception:
                pass
        self.last_spoken_end = time.monotonic()


# ---------------------------------------------------------------------------
# Single-Utterance Capture (Used by Terminal Voice & Push-to-Talk)
# ---------------------------------------------------------------------------
def record_utterance(
    *,
    stop_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    manual_stop_event: threading.Event | None = None,
    on_level: Callable[[float], None] | None = None,
    device: int | None = None,
    sample_rate: int = SR,
    chunk_ms: int = 80,
    speech_rms: float = 26.0,
    silence_end_s: float = 0.72,
    max_utterance_s: float = 12.0,
    idle_timeout_s: float = 6.0,
    min_speech_frames: int = 2,
    warmup_chunks: int = 3,
    keep_all_on_manual_stop: bool = False,
) -> tuple[bytes, float, bool]:
    """Capture one spoken utterance on the selected physical microphone."""
    import sounddevice as sd

    size = max(160, sample_rate * chunk_ms // 1000)
    pre: deque[bytes] = deque(maxlen=5)
    pending: list[bytes] = []
    got: list[bytes] = []
    got_rms: list[float] = []
    all_after_warmup: list[bytes] = []
    peak, heard, quiet, waited = 0.0, False, 0.0, 0.0
    consec = 0
    warmed = 0
    step = chunk_ms / 1000.0
    manually_stopped = False
    last_limit = float(speech_rms)

    dev = device if device is not None else pick_mic("")
    try:
        with sd.RawInputStream(samplerate=sample_rate, channels=1, dtype="int16", blocksize=size, device=dev) as mic:
            while not any(e is not None and e.is_set() for e in (stop_event, pause_event)):
                if manual_stop_event is not None and manual_stop_event.is_set():
                    manually_stopped = True
                    break
                data = bytes(mic.read(size)[0])
                samples = array.array("h", data)
                rms = (sum(s * s for s in samples) / max(1, len(samples))) ** 0.5

                if warmed < max(0, int(warmup_chunks)):
                    warmed += 1
                    pre.append(data)
                    continue

                if keep_all_on_manual_stop:
                    all_after_warmup.append(data)

                if rms >= 1.5:
                    _NOISE.append(rms)
                    del _NOISE[:-120]
                floor = sorted(_NOISE)[len(_NOISE) // 5] if _NOISE else 15.0
                limit = min(1500.0, max(float(speech_rms), floor * 2.0))
                last_limit = limit
                peak = max(peak, rms)
                if on_level is not None:
                    try:
                        on_level(rms)
                    except Exception:
                        pass

                if not heard:
                    waited += step
                    if rms >= limit:
                        consec += 1
                        pending.append(data)
                        if consec >= max(1, int(min_speech_frames)):
                            heard = True
                            got.extend(pre)
                            got_rms.extend([0.0] * len(pre))
                            got.extend(pending)
                            got_rms.extend([rms] * len(pending))
                            pending.clear()
                    else:
                        if pending:
                            for p in pending:
                                pre.append(p)
                            pending.clear()
                        consec = 0
                        pre.append(data)
                        if waited >= float(idle_timeout_s):
                            break
                else:
                    got.append(data)
                    got_rms.append(rms)
                    quiet = 0.0 if rms >= limit * 0.58 else quiet + step
                    if quiet >= float(silence_end_s) or len(got) * step >= float(max_utterance_s):
                        break
    except sd.PortAudioError as exc:
        raise OSError(f"Microphone error: {exc}") from exc

    if keep_all_on_manual_stop and not got and all_after_warmup and (manually_stopped or peak >= 3.0):
        got = all_after_warmup
        heard = True
    elif got and len(got_rms) == len(got):
        tail_thresh = max(12.0, last_limit * 0.5)
        last_active = len(got_rms) - 1
        while last_active > 3 and got_rms[last_active] < tail_thresh:
            last_active -= 1
        got = got[: min(len(got), last_active + 3)]

    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"".join(got))
    return bio.getvalue(), peak, heard


# ---------------------------------------------------------------------------
# Speech-to-Text (Ultron Auto-Gain + Trailing Zero Pad + Local Whisper -> Gemini)
# ---------------------------------------------------------------------------
def transcribe_audio_array(
    audio: np.ndarray,
    *,
    language: str = "en",
    beam_size: int = 2,
    fast_wake: bool = False,
    dictation: bool = False,
) -> tuple[str, bool]:
    """Transcribe a 16 kHz float32 numpy array directly using Ultron's gain + tail pad."""
    model = _get_wake_whisper() if fast_wake else _get_faster_whisper()
    if model is None:
        return "", False
    try:
        arr = np.asarray(audio, dtype=np.float32).reshape(-1)
        if arr.size < int(SR * 0.14):
            return "", True
        arr = normalize_audio_gain(arr)
        if fast_wake:
            arr = arr[: int(SR * 3.5)]
        # Pad 0.20s leading + 0.25s trailing silence so Whisper never clips opening ("Hey Chief") or final syllables
        arr = np.concatenate([np.zeros(SR // 5, dtype=np.float32), arr, np.zeros(SR // 4, dtype=np.float32)])
        if float(np.sqrt(np.mean(arr * arr))) < 0.0018:
            return "", True

        lang_arg = "en" if (not language or language.lower().startswith("en")) else language
        if fast_wake:
            # Short wake-only bursts (<=2.2s) benefit from hotwords; longer multi-word clips omit hotwords so ctranslate2 never drops opening tokens
            hw_fast = "Hey Chief, Chief" if arr.size <= int(SR * 2.65) else None
            segs, _ = model.transcribe(
                arr,
                language=lang_arg,
                beam_size=1,
                hotwords=hw_fast,
                initial_prompt=None,
                without_timestamps=True,
                condition_on_previous_text=False,
                vad_filter=False,
            )
            seg_list = list(segs)
            txt = " ".join((s.text or "").strip() for s in seg_list).strip()
            silent = bool(seg_list) and min(getattr(s, "no_speech_prob", 0.0) for s in seg_list) > 0.55
            if silent and not _is_wake_text(txt):
                return "", True
            return txt, True

        prompt_arg = (
            "Transcribe exact spoken English words and spelling clearly."
            if dictation
            else get_default_accent_profile_prompt()
        )
        hw_arg = None if dictation else _STT_HOTWORDS
        segs, _ = model.transcribe(
            arr,
            language=lang_arg,
            beam_size=max(2 if dictation else 1, int(beam_size)),
            temperature=0.0,
            without_timestamps=True,
            condition_on_previous_text=False,
            initial_prompt=prompt_arg,
            hotwords=hw_arg,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 300, "speech_pad_ms": 180},
        )
        parts: list[str] = []
        for seg in segs:
            if getattr(seg, "no_speech_prob", 0.0) >= 0.72:
                continue
            if getattr(seg, "avg_logprob", 0.0) <= -1.25:
                continue
            t = (seg.text or "").strip()
            if t:
                parts.append(t)
        txt = " ".join(parts).strip()
        if not txt or _HALLUCINATION_RE.match(txt):
            return "", True
        return txt, True
    except Exception:
        return "", False


def transcribe_faster_whisper(wav_bytes: bytes, *, language: str = "en", beam_size: int = 2) -> tuple[str, bool]:
    """Decode WAV bytes and transcribe via local int8 faster-whisper with Ultron gain boost."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            frames = wf.readframes(wf.getnframes())
            sr = wf.getframerate()
        if not frames or sr <= 0:
            return "", True
        audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        return transcribe_audio_array(audio, language=language, beam_size=beam_size, fast_wake=False)
    except Exception:
        return "", False


def get_default_accent_profile_prompt() -> str:
    try:
        from .accent_trainer import get_default_accent_profile

        return get_default_accent_profile().whisper_prompt_hint()
    except Exception:
        return _STT_INITIAL_PROMPT


def _transcribe_gemini_status(wav_bytes: bytes, *, language: str = "en", indian_accent: bool = True) -> tuple[str, bool]:
    key, _ = resolve_key("gemini")
    if not key:
        return "", False
    b64 = base64.b64encode(wav_bytes).decode("ascii")
    lang_hint = f" ({language})" if language and language != "auto" else ""
    accent_note = (
        " The speaker has an Indian English accent and may say Hindi/Telugu song titles, Indian names, "
        "or Windows app/control commands (e.g. Zaalima, Ishq Hai, Naatu Naatu, Kesariya, Telugu song, "
        "next song, PowerPoint, Excel, Word, WhatsApp, Spotify, YouTube). Transcribe accurately in Latin script unless pure Hindi/Telugu."
        if indian_accent
        else ""
    )
    client = get_http_client()
    for model in ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3-flash-preview"):
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {
                            "text": (
                                f"Transcribe spoken words verbatim{lang_hint}.{accent_note} "
                                "Never invent words. If silent, music lyrics, or background noise only, return strictly: [SILENCE]"
                            )
                        },
                        {"inlineData": {"mimeType": "audio/wav", "data": b64}},
                    ],
                }
            ],
            "generationConfig": gemini_fast_generation_config(model, max_output_tokens=96, temperature=0.0, fast_mode=True),
        }
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        try:
            if client is not None:
                resp = client.post(url, json=payload, headers={"Content-Type": "application/json"}, timeout=12.0)
                if resp.status_code >= 400:
                    continue
                data = resp.json()
            else:
                req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=12) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            txt = data["candidates"][0]["content"]["parts"][0].get("text", "").strip()
            low = txt.lower().strip("[]().!?, \"'")
            if low in ("", "silence", "none", "no speech", "background noise", "unintelligible", "noise"):
                return "", True
            return txt.strip("\"' "), True
        except Exception:
            continue
    return "", False


def transcribe_gemini(wav_bytes: bytes, *, language: str = "en") -> str:
    txt, _ = _transcribe_gemini_status(wav_bytes, language=language)
    return txt


def transcribe_openai(wav_bytes: bytes, *, language: str = "en") -> str:
    global _OPENAI_QUOTA_COOLDOWN_UNTIL
    now = time.monotonic()
    if now < _OPENAI_QUOTA_COOLDOWN_UNTIL:
        return ""
    key, _ = resolve_key("openai")
    if not key:
        return ""
    boundary = f"----ChiefBoundary{uuid.uuid4().hex}"
    fields = {"model": "gpt-4o-mini-transcribe"}
    if language and language != "auto":
        fields["language"] = language
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8"))
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="cmd.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode("utf-8")
    )
    parts.append(wav_bytes)
    parts.append(f"\r\n--{boundary}--\r\n".encode("ascii"))
    body = b"".join(parts)
    req = urllib.request.Request(
        "https://api.openai.com/v1/audio/transcriptions",
        data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return str(json.loads(resp.read().decode("utf-8")).get("text", "")).strip()
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            _OPENAI_QUOTA_COOLDOWN_UNTIL = now + 600.0
        return ""
    except Exception:
        return ""


def transcribe_windows_offline(wav_bytes: bytes, min_confidence: float = 0.55) -> str:
    if os.name != "nt":
        return ""
    tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            tmp = Path(tf.name)
            tf.write(wav_bytes)
        esc = str(tmp).replace("'", "''")
        ps = (
            "Add-Type -AssemblyName System.Speech; "
            "$r = New-Object System.Speech.Recognition.SpeechRecognitionEngine; "
            "$r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar)); "
            f"$r.SetInputToWaveFile('{esc}'); "
            "$res = $r.Recognize(); $r.Dispose(); "
            f"if ($res -and $res.Text -and $res.Confidence -ge {min_confidence}) {{ Write-Output $res.Text }}"
        )
        p = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=10, creationflags=_CREATE_NO_WINDOW)
        return p.stdout.strip()
    except Exception:
        return ""
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass


def transcribe_wav(wav_bytes: bytes, *, language: str = "en", local_only: bool = False) -> str:
    if not language or language.lower().startswith("en") or local_only:
        txt, handled = transcribe_faster_whisper(wav_bytes, language=language, beam_size=2)
        if txt:
            return txt
        if handled:
            return ""
    if local_only:
        return transcribe_windows_offline(wav_bytes, min_confidence=0.45)
    txt, handled = _transcribe_gemini_status(wav_bytes, language=language)
    if txt:
        return txt
    if handled:
        return ""
    txt = transcribe_openai(wav_bytes, language=language)
    if txt:
        return txt
    return transcribe_windows_offline(wav_bytes, min_confidence=0.55)


# ---------------------------------------------------------------------------
# Phase 5 — Live Voice Barge-In & Speaker Anti-Echo Discrimination (A05)
# ---------------------------------------------------------------------------
_BARGE_IN_REDIRECT_RE = re.compile(
    r"^(?:actually|instead|wait|hold\s+on|no[\s,:-]+|also|and\s+also|after\s+that|scratch\s+that|forget\s+that|change\s+that)\b",
    re.IGNORECASE,
)


def is_speaker_self_echo(heard_text: str, spoken_text: str) -> bool:
    """Return True if `heard_text` matches Chief's own currently playing/recent TTS output."""
    raw_low = str(heard_text or "").lower().strip(" \t\r\n,.!?;:")
    h_clean = " ".join(re.sub(r"[^\w\s']", " ", raw_low).split())
    if not h_clean:
        return True
    if raw_low in _SELF_ECHO_PHRASES or h_clean in _SELF_ECHO_PHRASES:
        return True
    s_clean = " ".join(re.sub(r"[^\w\s']", " ", str(spoken_text or "").lower()).split())
    if not s_clean:
        return False
    if h_clean in s_clean:
        return True
    h_toks = [w for w in h_clean.split() if len(w) >= 2]
    if not h_toks:
        return True
    s_toks = set(s_clean.split())
    overlap = sum(1 for w in h_toks if w in s_toks) / len(h_toks)
    return overlap >= 0.60


def evaluate_barge_in(
    heard_text: str,
    *,
    mic_rms: float,
    tts_speaking: bool,
    tts_text: str = "",
    rms_threshold: float = 240.0,
    multiplier: float = 2.2,
) -> tuple[str, str]:
    """Evaluate whether an utterance during TTS playback or active task execution is a genuine human barge-in.

    Returns `('none', '')`, `('stop', '')`, or `('redirect', clean_instruction)`.
    """
    cleaned = normalize_command_text(heard_text)
    if not cleaned or _HALLUCINATION_RE.match(cleaned):
        return "none", ""

    min_rms = max(float(rms_threshold) * float(multiplier), 440.0) if tts_speaking else float(rms_threshold)
    if float(mic_rms) < min_rms:
        return "none", ""

    if tts_speaking and is_speaker_self_echo(cleaned, tts_text):
        return "none", ""

    low = cleaned.lower().strip(" \t\r\n,.!?;:")
    if low in _STOP_PHRASES or _STOP_RE.match(cleaned):
        return "stop", ""

    wp = parse_wake(cleaned)
    if wp.triggered:
        if wp.wake_only:
            return "stop", ""
        if wp.command.lower().strip(" .!?") in _STOP_PHRASES or _STOP_RE.match(wp.command):
            return "stop", ""
        return "redirect", wp.command

    if _BARGE_IN_REDIRECT_RE.match(cleaned):
        return "redirect", cleaned.strip(" \t\r\n,.!?;:")

    return "none", ""


# ---------------------------------------------------------------------------
# Ultron Continuous Single-Stream Ears (`WakeListener`)
# ---------------------------------------------------------------------------
class WakeListener:
    """One unbroken continuous `sounddevice.InputStream` (Ultron Ears architecture).

    - Never closes/reopens the mic between bursts (zero AGC resets).
    - Hard speaker-echo drop while TTS speaks + `echo_guard_s` tail (`0.85s`).
    - 8-second follow-up window after Chief replies (`follow` state).
    - Live switching between Always-Direct mode and `"Chief"` Wake mode, plus live mic picker.
    """

    def __init__(
        self,
        tts: ChiefTTS,
        *,
        on_wake: Callable[[str], None] | None = None,
        on_command: Callable[[str], None] | None = None,
        on_stop: Callable[[], None] | None = None,
        on_status: Callable[[str], None] | None = None,
        on_state: Callable[[str], None] | None = None,
        on_heard: Callable[[str], None] | None = None,
        on_partial: Callable[[str], None] | None = None,
        on_level: Callable[[float], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        arm_window_s: float = 15.0,
        follow_up_s: float = 15.0,
        pause_s: float = 0.55,
        echo_guard_s: float = ECHO_TAIL,
        rms_threshold: float = 240.0,
        direct_commands: bool = False,
        hands_free: bool = False,
        barge_in_enabled: bool = True,
        barge_in_rms_multiplier: float = 2.2,
        mic_name: str = "",
        wake_phrase: str = "Hey CHIEF",
        wake_engine: str = "local_whisper_vad",
        sensitivity: float = 0.65,
        noise_rejection: bool = True,
        stt_language: str = "en-IN",
        ack_chime: bool = True,
        mic_consent_granted: bool = True,
        strict_wake_only: bool = True,
        speaker_echo_guard: bool = True,
        indian_accent_mode: bool = True,
        accent_profile: object | None = None,
        speaker_monitor: object | None = None,
    ) -> None:
        self.tts = tts
        self.on_wake = on_wake
        self.on_command = on_command
        self.on_stop = on_stop
        self.on_status = on_status
        self.on_state = on_state
        self.on_heard = on_heard
        self.on_partial = on_partial
        self.on_level = on_level
        self.on_error = on_error
        self.arm_window_s = arm_window_s
        self.follow_up_s = follow_up_s
        self.pause_s = pause_s
        self.echo_guard_s = echo_guard_s
        self.rms_threshold = rms_threshold
        self.direct_commands = bool(direct_commands)
        self.hands_free = bool(hands_free)
        self.barge_in_enabled = bool(barge_in_enabled)
        self.barge_in_rms_multiplier = max(1.3, float(barge_in_rms_multiplier))
        self.mic_name = str(mic_name or "")
        self.wake_phrase = str(wake_phrase or "Hey CHIEF").strip() or "Hey CHIEF"
        self.wake_engine = str(wake_engine or "local_whisper_vad").strip()
        self.sensitivity = max(0.1, min(0.95, float(sensitivity)))
        self.noise_rejection = bool(noise_rejection)
        self.stt_language = str(stt_language or "en-IN").strip()
        self.ack_chime = bool(ack_chime)
        self.mic_consent_granted = bool(mic_consent_granted)
        self.strict_wake_only = bool(strict_wake_only)
        self.speaker_echo_guard = bool(speaker_echo_guard)
        self.indian_accent_mode = bool(indian_accent_mode)
        self.muted = False

        from .accent_trainer import WindowsSpeakerActivityMonitor, get_default_accent_profile
        from .wake_word import build_wake_provider

        self.accent_profile = accent_profile if accent_profile is not None else get_default_accent_profile()
        self.speaker_monitor = speaker_monitor if speaker_monitor is not None else WindowsSpeakerActivityMonitor()
        self.wake_provider = build_wake_provider(
            self.wake_engine,
            wake_phrase=self.wake_phrase,
            sensitivity=self.sensitivity,
            noise_rejection=self.noise_rejection,
        )
        if hasattr(self.wake_provider, "require_greeting"):
            self.wake_provider.require_greeting = self.strict_wake_only

        self.ignore_while_acting = False
        self.conversing = False
        self.last_peak_rms: float = 0.0
        self.reconnect_count: int = 0
        self._running = False
        self._state = "paused"
        self._armed_until: float = 0.0
        self._last_ack_ts: float = -100.0
        self._stop_ev = threading.Event()
        self._restart_ev = threading.Event()
        self._ptt_ev = threading.Event()
        self._mic_lock = threading.Lock()

    def set_wake_phrase(self, phrase: str) -> None:
        clean = str(phrase or "Hey CHIEF").strip() or "Hey CHIEF"
        self.wake_phrase = clean
        self.wake_provider.set_wake_phrase(clean)

    def set_sensitivity(self, sensitivity: float) -> None:
        val = max(0.1, min(0.95, float(sensitivity)))
        self.sensitivity = val
        self.wake_provider.set_sensitivity(val)

    def set_muted(self, muted: bool) -> None:
        self.muted = bool(muted)
        if self.muted:
            self.stop()
            self._emit_state("muted")
        else:
            self.start()

    @property
    def is_running(self) -> bool:
        return self._running

    def _emit_state(self, st: str) -> None:
        if st == self._state:
            return
        self._state = st
        if self.on_state:
            try:
                self.on_state(st)
            except Exception:
                pass

    def _emit_partial(self, txt: str) -> None:
        clean = str(txt or "").strip()
        if clean and self.on_partial is not None:
            try:
                self.on_partial(clean)
            except Exception:
                pass

    def handle_barge_in_transcript(self, heard_text: str, *, mic_rms: float) -> tuple[str, str]:
        """Process a candidate barge-in transcript while TTS is speaking or Chief is acting (A05/A07)."""
        if not self.barge_in_enabled:
            return "none", ""
        tts_active = self.tts.is_speaking or (
            self.tts.last_spoken_end > 0 and (time.monotonic() - self.tts.last_spoken_end) < self.echo_guard_s
        )
        kind, payload = evaluate_barge_in(
            heard_text,
            mic_rms=mic_rms,
            tts_speaking=tts_active,
            tts_text=self.tts.current_spoken_text,
            rms_threshold=self.rms_threshold,
            multiplier=self.barge_in_rms_multiplier,
        )
        if kind == "stop":
            self.tts.stop()
            self.conversing = False
            if self.on_stop:
                self.on_stop()
            self._emit_state("idle")
            return "stop", ""
        if kind == "redirect":
            self.tts.stop()
            self.conversing = True
            self._emit_partial(payload)
            if self.on_heard:
                self.on_heard(payload)
            if self.on_command:
                self.on_command(payload)
            return "redirect", payload
        return "none", ""

    def set_mic(self, name: str) -> None:
        self.mic_name = str(name or "")
        self._restart_ev.set()

    def process_transcript(self, text: str, now: float | None = None) -> tuple[str, str]:
        ts = time.monotonic() if now is None else float(now)
        cleaned = normalize_command_text(text)
        if self.indian_accent_mode and self.accent_profile is not None:
            cleaned = normalize_command_text(self.accent_profile.apply_corrections(cleaned))
        if not cleaned or _HALLUCINATION_RE.match(cleaned):
            return "ignore", ""
        low = cleaned.lower().strip(" \t\r\n,.!?;:")
        low_plain = re.sub(r"[^\w\s']", "", low).strip()
        if low in _SELF_ECHO_PHRASES or low_plain in _SELF_ECHO_PHRASES:
            return "ignore", ""
        if low in _STOP_PHRASES or _STOP_RE.match(cleaned):
            self._armed_until = 0.0
            self.conversing = False
            return "stop", ""

        from .wake_word import match_wake_phrase

        matched_w, _conf_w, tail_w, _rej_w = match_wake_phrase(
            cleaned,
            wake_phrase=self.wake_phrase,
            sensitivity=self.sensitivity,
            require_greeting=self.strict_wake_only,
        )
        if matched_w:
            parsed = WakeParse(True, tail_w, not bool(tail_w))
        elif self.strict_wake_only:
            parsed = WakeParse(False, "", False)
        else:
            parsed = parse_wake(cleaned)
        if parsed.triggered:
            if parsed.wake_only:
                if ts <= self._armed_until or (ts - self._last_ack_ts) < 5.0:
                    self._armed_until = ts + self.arm_window_s
                    return "ignore", ""
                self._armed_until = ts + self.arm_window_s
                self._last_ack_ts = ts
                self.conversing = not self.strict_wake_only
                return "wake_ack", "Yes, I'm listening."
            self._armed_until = 0.0
            self.conversing = not self.strict_wake_only
            return "command", parsed.command

        if ts <= self._armed_until:
            self._armed_until = 0.0
            self.conversing = not self.strict_wake_only
            return "command", cleaned.strip(" \t\r\n,.!?;:")

        # Follow-up window ONLY when strict_wake_only is disabled (prevents speaker/YouTube output from triggering!)
        if (not self.strict_wake_only) and self.conversing and self.tts.last_spoken_end > 0 and (ts - self.tts.last_spoken_end) < self.follow_up_s:
            return "command", cleaned.strip(" \t\r\n,.!?;:")

        if self.direct_commands and is_likely_direct_command(cleaned):
            self.conversing = not self.strict_wake_only
            return "command", cleaned.strip(" \t\r\n,.!?;:")
        if self.hands_free and is_valid_hands_free_utterance(cleaned):
            self.conversing = not self.strict_wake_only
            return "command", cleaned.strip(" \t\r\n,.!?;:")
        return "ignore", ""

    def record_calibration_audio(self, *, max_s: float = 5.5) -> tuple[str, float]:
        """Record one calibration phrase in memory (never saved to disk) and return raw local STT + peak RMS."""
        self.tts.stop()
        self._ptt_ev.set()
        self._restart_ev.set()
        try:
            self._emit_state("listening")
            with self._mic_lock:
                wav, peak, heard = record_utterance(
                    stop_event=self._stop_ev,
                    on_level=self.on_level,
                    device=pick_mic(self.mic_name),
                    chunk_ms=80,
                    speech_rms=22.0,
                    silence_end_s=max(0.70, self.pause_s),
                    max_utterance_s=max(2.5, min(9.0, float(max_s))),
                    idle_timeout_s=max(3.0, min(9.0, float(max_s))),
                    min_speech_frames=2,
                    warmup_chunks=2,
                    keep_all_on_manual_stop=True,
                )
            self.last_peak_rms = float(peak)
            if not heard or len(wav) <= 800:
                return "", float(peak)
            self._emit_state("thinking")
            with wave.open(io.BytesIO(wav), "rb") as wf:
                raw_pcm = wf.readframes(wf.getnframes())
            arr = np.frombuffer(raw_pcm, dtype=np.int16).astype(np.float32) / 32768.0
            raw_txt, _ = transcribe_audio_array(arr, language="en", beam_size=2, fast_wake=False)
            return normalize_command_text(raw_txt), float(peak)
        finally:
            self._ptt_ev.clear()
            if self.on_level:
                self.on_level(0.0)
            self._emit_state("idle" if self._running else "paused")

    def listen_once(self, timeout_sec: float = 9.0, manual_stop_event: threading.Event | None = None) -> str:
        self.tts.stop()
        self._ptt_ev.set()
        self._restart_ev.set()
        try:
            self._emit_state("hearing")
            if self.on_status:
                self.on_status("Listening... speak now, then pause or click Stop")
            with self._mic_lock:
                wav, peak, heard = record_utterance(
                    stop_event=self._stop_ev,
                    manual_stop_event=manual_stop_event,
                    on_level=self.on_level,
                    device=pick_mic(self.mic_name),
                    chunk_ms=80,
                    speech_rms=22.0,
                    silence_end_s=self.pause_s,
                    max_utterance_s=timeout_sec,
                    idle_timeout_s=timeout_sec,
                    min_speech_frames=2,
                    warmup_chunks=2,
                    keep_all_on_manual_stop=True,
                )
            self.last_peak_rms = float(peak)
            if not heard or len(wav) <= 800:
                return ""
            self._emit_state("thinking")
            if self.on_status:
                self.on_status("Transcribing speech...")
            return normalize_command_text(transcribe_wav(wav))
        finally:
            self._ptt_ev.clear()
            if self.on_level:
                self.on_level(0.0)
            self._emit_state("idle" if self._running else "paused")
            if self.on_status:
                self.on_status(
                    'Listening (say "Chief" or a command)...' if self._running else "Voice wake OFF"
                )

    def _collect_and_dispatch(
        self,
        stream,
        frames: list[np.ndarray],
        noise: float,
        *,
        fast_heard: str = "",
        already_ended: bool = False,
        force_direct: bool = False,
    ) -> None:
        """Finish collecting the utterance after wake/follow trigger, stream partial transcripts, dispatch."""
        if fast_heard:
            self._emit_partial(fast_heard)
        if not already_ended:
            start = last_voice = last_partial_ts = time.monotonic()
            voiced = bool(frames)
            while (time.monotonic() - start) < 18.0 and not self._stop_ev.is_set() and not self._restart_ev.is_set():
                chunk = stream.read(CHUNK)[0][:, 0]
                frames.append(chunk)
                lv = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
                if self.on_level:
                    try:
                        self.on_level(lv)
                    except Exception:
                        pass
                now_c = time.monotonic()
                if lv > max(noise * 1.85, 55.0):
                    last_voice, voiced = now_c, True
                # Emit streaming partial transcript every ~1.4s during longer multi-clause voice commands
                if voiced and self.on_partial is not None and (now_c - last_partial_ts) >= 1.4 and len(frames) >= 18:
                    last_partial_ts = now_c
                    tail_audio = np.concatenate(frames[-40:]).astype(np.float32) / 32768.0
                    part_txt, _ = transcribe_audio_array(tail_audio, beam_size=1, fast_wake=True)
                    if part_txt:
                        self._emit_partial(normalize_command_text(part_txt))
                if voiced and (now_c - last_voice) >= self.pause_s:
                    break
                if not voiced and (now_c - start) > 4.5:
                    break

        self._emit_state("thinking")
        # Fast-path: skip the 2nd Whisper pass ONLY for wake-only ("Hey Chief") or exact instant commands
        # in _INSTANT_SAFE_FAST_CMDS. Always run the accurate command model (`small.en`) for typing/dictation/files/songs!
        txt = ""
        skip_second = False
        if already_ended and fast_heard:
            wp_fast = parse_wake(fast_heard)
            fast_clean = fast_heard.lower().strip(" \t\r\n,.!?;:")
            if wp_fast.wake_only:
                skip_second = True
            elif not force_direct and wp_fast.triggered and wp_fast.command.lower().strip(" .!?") in _INSTANT_SAFE_FAST_CMDS:
                skip_second = True
            elif not force_direct and self.direct_commands and fast_clean in _INSTANT_SAFE_FAST_CMDS:
                skip_second = True

        if skip_second:
            txt = fast_heard
        else:
            audio = np.concatenate(frames).astype(np.float32) / 32768.0
            fh_low = (fast_heard or "").lower()
            is_dict = bool(re.search(r"\b(?:type|write|spell)\b", fh_low))
            lang_code = (self.stt_language or "en-IN").split("-", 1)[0].lower()
            # Post-wake ONLY (never during standby!): use Indian-accent Gemini multimodal STT when online
            # for drastically higher accuracy on Indian English, Hinglish, Bollywood/Telugu songs & accents!
            use_gemini_accent = (
                (lang_code in ("hi", "te") or (self.indian_accent_mode and self.stt_language.lower() in ("en-in", "hi-in", "te-in")))
                and bool(resolve_key("gemini")[0])
            )
            if use_gemini_accent:
                pcm16_b = np.clip(normalize_audio_gain(audio) * 32767.0, -32768, 32767).astype(np.int16).tobytes()
                bio = io.BytesIO()
                with wave.open(bio, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(SR)
                    wf.writeframes(pcm16_b)
                g_txt, _g_ok = _transcribe_gemini_status(bio.getvalue(), language=self.stt_language, indian_accent=self.indian_accent_mode)
                txt = g_txt
            if not txt:
                if lang_code in ("hi", "te"):
                    pcm16_b = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16).tobytes()
                    bio = io.BytesIO()
                    with wave.open(bio, "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(SR)
                        wf.writeframes(pcm16_b)
                    txt = transcribe_wav(bio.getvalue(), language=lang_code, local_only=False)
                else:
                    txt, _ = transcribe_audio_array(audio, language="en", beam_size=2 if is_dict else 1, fast_wake=False, dictation=is_dict)
            if not txt:
                txt = fast_heard
        txt = normalize_command_text(txt)
        if self.indian_accent_mode and self.accent_profile is not None and txt:
            txt = normalize_command_text(self.accent_profile.apply_corrections(txt))
        if not txt:
            if fast_heard and _is_wake_text(fast_heard):
                from .wake_word import match_wake_phrase

                m_fb, _c_fb, _t_fb, _r_fb = match_wake_phrase(
                    fast_heard,
                    wake_phrase=self.wake_phrase,
                    sensitivity=self.sensitivity,
                    require_greeting=self.strict_wake_only,
                )
                if m_fb or not self.strict_wake_only:
                    self._armed_until = time.monotonic() + self.arm_window_s
                    self.conversing = not self.strict_wake_only
                    if self.on_wake:
                        self.on_wake("Yes, I'm listening.")
                    self.tts.speak("Yes, I'm listening.")
            self._emit_state("idle")
            return

        if self.on_heard:
            self.on_heard(txt)

        now = time.monotonic()
        if force_direct:
            if _STOP_RE.match(txt) or txt.lower().strip(" .!?") in _STOP_PHRASES:
                self.tts.stop()
                self.conversing = False
                if self.on_stop:
                    self.on_stop()
                self._emit_state("idle")
                return
            stripped = _strip_wake(txt) if _is_wake_text(txt) else txt
            if not stripped or _HALLUCINATION_RE.match(stripped):
                if _is_wake_text(txt):
                    self._armed_until = now + self.arm_window_s
                    self.conversing = not self.strict_wake_only
                    if self.on_wake:
                        self.on_wake("Yes, sir?")
                    self.tts.speak("Yes, sir?")
                self._emit_state("idle")
                return
            self.conversing = not self.strict_wake_only
            if self.on_command:
                self.on_command(stripped)
            return

        ev, payload = self.process_transcript(txt, now=now)
        if ev == "stop":
            self.tts.stop()
            if self.on_stop:
                self.on_stop()
            self._emit_state("idle")
        elif ev == "wake_ack":
            if self.on_wake:
                self.on_wake(payload)
            self.tts.speak(payload)
        elif ev == "command" and self.on_command:
            self.on_command(payload)
        else:
            self._emit_state("idle")

    def start(self) -> None:
        if self._running:
            return
        if self.muted or not self.mic_consent_granted:
            self._emit_state("muted")
            if self.on_status:
                self.on_status("Microphone muted / consent required")
            return
        from .always_on import check_windows_mic_permission

        perm = check_windows_mic_permission()
        if not perm.get("allowed", True):
            self._emit_state("error")
            if self.on_error:
                self.on_error(str(perm.get("detail") or "Windows microphone permission denied."))
            return
        self._running = True
        self._stop_ev.clear()
        self._restart_ev.clear()
        if self.on_status:
            self.on_status(f'Standby (local wake "{self.wake_phrase}")...')

        def _runner() -> None:
            import sounddevice as sd

            try:
                _get_wake_whisper()
                _get_faster_whisper()
                backoff = 1.0
                while self._running and not self._stop_ev.is_set():
                    if self._ptt_ev.is_set() or self.muted:
                        time.sleep(0.08)
                        continue
                    self._restart_ev.clear()
                    dev = pick_mic(self.mic_name)
                    try:
                        with self._mic_lock:
                            if not self._running or self._stop_ev.is_set() or self._ptt_ev.is_set() or self.muted:
                                continue
                            with sd.InputStream(
                                samplerate=SR,
                                channels=1,
                                dtype="int16",
                                blocksize=CHUNK,
                                device=dev,
                            ) as stream:
                                backoff = 1.0
                                self._continuous_loop(stream)
                    except OSError as exc:
                        self.reconnect_count += 1
                        self._emit_state("error")
                        if self.on_error:
                            self.on_error(f"Microphone disconnected/unavailable (reconnecting): {redact_secrets(str(exc))}")
                        time.sleep(backoff)
                        backoff = min(6.0, backoff * 1.5)
                    except Exception as exc:
                        self.reconnect_count += 1
                        self._emit_state("error")
                        if self.on_error:
                            self.on_error(redact_secrets(str(exc)))
                        time.sleep(min(4.0, backoff))
                        backoff = min(6.0, backoff * 1.5)
            finally:
                self._running = False
                self._emit_state("muted" if self.muted else "paused")
                if self.on_status:
                    self.on_status("Microphone muted" if self.muted else "Voice wake OFF")

        threading.Thread(target=_runner, daemon=True, name="chief-ears").start()

    def _continuous_loop(self, stream) -> None:
        noise = 45.0
        warmup_levels: list[float] = []
        pre: deque[np.ndarray] = deque(maxlen=5)  # 0.4s rolling pre-buffer
        warmed = 0
        last_lock_check = 0.0

        while self._running and not self._stop_ev.is_set() and not self._restart_ev.is_set():
            if self._ptt_ev.is_set() or self.muted:
                break
            chunk = stream.read(CHUNK)[0][:, 0]
            if warmed < 4:
                warmed += 1
                pre.append(chunk)
                w_lv = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
                warmup_levels.append(w_lv)
                if warmed == 4 and warmup_levels:
                    noise = max(12.0, min(180.0, float(np.median(warmup_levels))))
                continue

            now = time.monotonic()
            # Respect Windows Lock Screen cleanly (check once every 3s, never spin-sleep on normal desktop)
            if (now - last_lock_check) >= 3.0:
                last_lock_check = now
                from .always_on import is_workstation_locked

                if is_workstation_locked():
                    pre.clear()
                    self._emit_state("paused")
                    time.sleep(0.5)
                    continue

            level = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
            tts_busy = self.tts.is_speaking or (self.tts.last_spoken_end > 0 and (now - self.tts.last_spoken_end) < self.echo_guard_s)

            # Real-time Windows speaker output guard: never trigger on Chief's own voice or YouTube/music speakers!
            spk_playing = False
            spk_peak = 0.0
            if self.speaker_echo_guard and self.speaker_monitor is not None:
                spk_playing, spk_peak = self.speaker_monitor.is_speaker_playing(now=now)

            # Hard drop ALL microphone audio while Chief's own TTS is playing + ECHO_TAIL (prevents self-echo loop!)
            if self.ignore_while_acting or tts_busy:
                if self.barge_in_enabled and self.ignore_while_acting and (not tts_busy) and (not spk_playing):
                    barge_bar = max(noise * 2.8, self.rms_threshold * self.barge_in_rms_multiplier, 440.0)
                    if level >= barge_bar:
                        b_frames = [chunk]
                        b_peak = level
                        b_quiet = 0
                        while len(b_frames) < 18 and b_quiet < 4 and not self._stop_ev.is_set() and not self._restart_ev.is_set():
                            c = stream.read(CHUNK)[0][:, 0]
                            b_frames.append(c)
                            lv = float(np.sqrt(np.mean(c.astype(np.float32) ** 2)))
                            b_peak = max(b_peak, lv)
                            b_quiet = b_quiet + 1 if lv < max(noise * 1.9, 240.0) else 0
                        b_audio = np.concatenate(b_frames).astype(np.float32) / 32768.0
                        b_txt, _ = transcribe_audio_array(b_audio, beam_size=1, fast_wake=True)
                        if b_txt:
                            b_kind, _ = self.handle_barge_in_transcript(b_txt, mic_rms=b_peak)
                            if b_kind != "none":
                                pre.clear()
                                continue
                pre.clear()
                self._emit_state("speaking" if self.tts.is_speaking else ("thinking" if self.ignore_while_acting else "idle"))
                continue

            self.last_peak_rms = max(self.last_peak_rms * 0.9, level)
            if self.on_level:
                try:
                    self.on_level(level)
                except Exception:
                    pass

            # Armed window right after standalone "Hey Chief" -> "Yes, I'm listening." (never stay in follow while speakers play!)
            armed_active = (now <= self._armed_until) and (not spk_playing)
            follow = armed_active or (
                (not self.strict_wake_only)
                and (not spk_playing)
                and self.conversing
                and self.tts.last_spoken_end > 0
                and (now - self.tts.last_spoken_end) < self.follow_up_s
            )
            # When laptop speakers are playing YouTube/music, dynamically raise required near-field mic threshold!
            eff_rms_gate = self.rms_threshold + (spk_peak * 750.0 if spk_playing else 0.0)
            vad_info = (
                self.wake_provider.score_frame(
                    chunk,
                    sample_rate=SR,
                    noise_floor_rms=max(noise, spk_peak * 420.0) if spk_playing else noise,
                    rms_threshold=eff_rms_gate,
                )
                if hasattr(self.wake_provider, "score_frame")
                else {"is_speech": level > max(noise * 2.2, eff_rms_gate), "rms": level}
            )
            loud = bool(vad_info.get("is_speech"))
            if spk_playing and not loud and self.speaker_monitor is not None:
                self.speaker_monitor.rejected_speaker_frames += 1

            if follow and loud:
                self._emit_state("hearing")
                seed_frames = [*pre, chunk]
                pre.clear()
                self._armed_until = 0.0
                self._collect_and_dispatch(stream, seed_frames, noise, force_direct=True)
            elif loud:
                frames = [chunk]
                quiet = 0
                # Up to 1.6s or until 0.40s of silence for fast local wake check
                while len(frames) < 20 and quiet < 5 and not self._stop_ev.is_set() and not self._restart_ev.is_set():
                    c = stream.read(CHUNK)[0][:, 0]
                    frames.append(c)
                    lv = float(np.sqrt(np.mean(c.astype(np.float32) ** 2)))
                    if self.on_level:
                        try:
                            self.on_level(lv)
                        except Exception:
                            pass
                    quiet = quiet + 1 if lv < max(noise * 1.55, 45.0) else 0

                all_frames = [*pre, *frames]
                pre.clear()
                audio_head = np.concatenate(all_frames).astype(np.float32) / 32768.0
                det = self.wake_provider.evaluate_utterance(audio_head, sample_rate=SR, now=now)
                fast_norm = normalize_command_text(det.transcript)
                # While laptop speakers are playing, require high-confidence strict "Hey CHIEF" (zero song/video triggers!)
                is_wake = bool(det.detected) and (det.confidence >= 0.85 if spk_playing else True)
                is_stop = (not spk_playing) and bool(fast_norm and _STOP_RE.match(fast_norm))
                is_direct = (not self.strict_wake_only) and (not spk_playing) and bool(fast_norm and self.direct_commands and is_likely_direct_command(fast_norm))
                is_hf = (not self.strict_wake_only) and (not spk_playing) and bool(fast_norm and self.hands_free and is_valid_hands_free_utterance(fast_norm))

                if is_stop:
                    self.tts.stop()
                    self.conversing = False
                    self._armed_until = 0.0
                    if self.on_stop:
                        self.on_stop()
                    self._emit_state("idle")
                elif is_wake or is_direct or is_hf:
                    self.tts.stop()
                    if is_wake:
                        self._emit_state("wake_detected")
                        if self.ack_chime:
                            from .voice_session import play_ack_chime

                            play_ack_chime()
                    self._emit_state("hearing")
                    self._collect_and_dispatch(
                        stream,
                        all_frames,
                        noise,
                        fast_heard=fast_norm or self.wake_phrase,
                        already_ended=(quiet >= 5),
                        force_direct=False,
                    )
            else:
                pre.append(chunk)
                noise = noise * 0.98 + level * 0.02
                self._emit_state("follow" if follow else "idle")

    def stop(self) -> None:
        self._running = False
        self._armed_until = 0.0
        self.conversing = False
        self._stop_ev.set()
        self._restart_ev.set()
        self._emit_state("paused")
        if self.on_status:
            self.on_status("Voice wake OFF")


# ---------------------------------------------------------------------------
# CHIEF 5.0 Phase 5 — Multilingual Detection, Noise Gate & Voice Latency Tracker
# ---------------------------------------------------------------------------
MULTILINGUAL_VALIDATION_SAMPLES: tuple[dict[str, str], ...] = (
    {"lang": "en", "text": "Hey Chief, open Notepad and write meeting summary"},
    {"lang": "en", "text": "Stop and cancel the pending email"},
    {"lang": "hi", "text": "नमस्ते चीफ, यूट्यूब खोलो"},
    {"lang": "hi", "text": "ruko aur volume kam karo"},
    {"lang": "te", "text": "హే చీఫ్, తెలుగు పాట ప్లే చేయి"},
    {"lang": "te", "text": "aagu volume penchu"},
)

_HI_LATIN_MARKERS = frozenset({"ruko", "bas", "kholo", "band", "karo", "kam", "jyada", "namaste", "gaana", "chalao"})
_TE_LATIN_MARKERS = frozenset({"aagu", "teruvu", "paata", "cheyi", "penchu", "tagginchu", "namaskaram", "telugu"})


def detect_spoken_language(text: str) -> str:
    """Detect English (`en`), Hindi (`hi`), or Telugu (`te`) via Unicode script ranges + command lexicons."""
    s = str(text or "").strip()
    if not s:
        return "en"
    if any("\u0c00" <= ch <= "\u0c7f" for ch in s):
        return "te"
    if any("\u0900" <= ch <= "\u097f" for ch in s):
        return "hi"
    toks = set(re.findall(r"[a-z]+", s.lower()))
    if toks & _TE_LATIN_MARKERS:
        return "te"
    if toks & _HI_LATIN_MARKERS:
        return "hi"
    return "en"


def adaptive_noise_gate(pcm_f32: Any, *, noise_floor: float = 0.015, attenuation: float = 0.15) -> Any:
    """Soft spectral-energy noise suppression gate preserving natural speech transients."""
    import numpy as np

    arr = np.asarray(pcm_f32, dtype=np.float32)
    if arr.size == 0:
        return arr
    floor = max(0.001, float(noise_floor))
    gain = np.where(np.abs(arr) >= floor, 1.0, float(attenuation)).astype(np.float32)
    return arr * gain


class VoiceLatencyTracker:
    """Tracks STT, TTFA (time-to-first-audio), and barge-in interruption p50/p95 latencies."""

    def __init__(self, maxlen: int = 200) -> None:
        self._lock = threading.Lock()
        self._stt_ms: deque[float] = deque(maxlen=maxlen)
        self._ttfa_ms: deque[float] = deque(maxlen=maxlen)
        self._barge_in_ms: deque[float] = deque(maxlen=maxlen)

    def record_stt(self, ms: float) -> None:
        with self._lock:
            self._stt_ms.append(max(0.0, float(ms)))

    def record_ttfa(self, ms: float) -> None:
        with self._lock:
            self._ttfa_ms.append(max(0.0, float(ms)))

    def record_barge_in(self, ms: float) -> None:
        with self._lock:
            self._barge_in_ms.append(max(0.0, float(ms)))

    @staticmethod
    def _stats(vals: list[float]) -> dict[str, float]:
        if not vals:
            return {"count": 0, "p50_ms": 0.0, "p95_ms": 0.0}
        ordered = sorted(vals)
        n = len(ordered)
        return {
            "count": n,
            "p50_ms": round(ordered[min(n - 1, max(0, int(math.ceil(0.50 * n)) - 1))], 2),
            "p95_ms": round(ordered[min(n - 1, max(0, int(math.ceil(0.95 * n)) - 1))], 2),
        }

    def summary(self) -> dict[str, dict[str, float]]:
        with self._lock:
            return {
                "stt": self._stats(list(self._stt_ms)),
                "ttfa": self._stats(list(self._ttfa_ms)),
                "barge_in": self._stats(list(self._barge_in_ms)),
            }
