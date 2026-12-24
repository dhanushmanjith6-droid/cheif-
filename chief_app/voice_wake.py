"""Hands-free "Chief" wake-word listener, multi-backend STT, and local Windows SAPI TTS.

Pipeline:
1. Leak-free Win32 `winmm` in-memory 16 kHz mono PCM capture (`record_mic_wav`).
2. Multi-backend STT:
   - OpenAI `/v1/audio/transcriptions` (`gpt-4o-mini-transcribe` -> `whisper-1`) if `OPENAI_API_KEY` set
   - Gemini inline audio transcription if `GEMINI_API_KEY` set
   - Offline Windows `System.Speech` `.wav` recognition fallback with high-priority "Chief" grammar
3. Wake-word & follow-up state machine (`ChiefWakeListener`):
   - Call "Chief" / "Hey Chief" (bare) -> speaks "Yes? I'm listening." and arms an 8s follow-up window
   - Call "Hey Chief, open YouTube" (one-shot) -> executes immediately
   - Spoken "Chief stop" / "stop everything" -> triggers emergency stop
4. Local Windows SAPI TTS (`ChiefTTS`) with echo-suppression timestamps so Chief never wakes on its own voice.
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import io
import json
import os
import re
import struct
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from freefall.redact import redact

from .executor_guards import MicrophoneAudioWatch
from .openai_client import get_env_key

_VOICE_TYPO_FIXES: tuple[tuple[str, str], ...] = (
    (r"\b(?:cheif|sheef|chif|chife)\b", "chief"),
    (r"\byou\s+tube\b", "youtube"),
    (r"\b(?:youtbe|yutube|utube|u\s+tube)\b", "youtube"),
    (r"\b(?:musuc|musik|muisc)\b", "music"),
    (r"\b(?:spot\s+if\s+i|spotty\s+fly|spotfy|spotifi)\b", "spotify"),
    (r"\b(?:crome|chome)\b", "chrome"),
    (r"\bnote\s+pad\b", "notepad"),
    (r"\b(?:goggle|gogle)\b", "google"),
    (r"\b(?:gmial|gmal|gamil)\b", "gmail"),
    (r"\bskroll\b", "scroll"),
    (r"\bnext\s+tap\b", "next tab"),
)

_WAKE_PREFIX_RE = re.compile(
    r"^\s*(?:(?:hey|hi|ok|okay|hello|yo|excuse\s+me)\s+)?"
    r"(?:chief|cheif|chef|sheef|chif|hey\s+cheese|hey\s+cheap)"
    r"(?:[\s,.:;!?-]+(.*))?$",
    re.I,
)

# Extra bare phonetic match where prefix was "hey cheese" / "hey cheap" without leading optional group.
_BARE_MISHEARD_RE = re.compile(r"^\s*(?:hey\s+cheese|hey\s+cheap)(?:[\s,.:;!?-]+(.*))?$", re.I)

_STOP_PHRASES: frozenset[str] = frozenset(
    {"stop everything", "emergency stop", "chief stop", "stop chief", "hey chief stop"}
)

_CREATE_NO_WINDOW = 0x08000000
_WHDR_DONE = 0x00000001
_WAVERR_STILLPLAYING = 33
_WINMM_CONFIGURED = False


@dataclass(frozen=True)
class WakeParseResult:
    triggered: bool
    command: str
    wake_only: bool
    raw: str


def autocorrect_voice_text(text: str) -> str:
    """Normalize whitespace and fix common STT misrecognitions."""
    s = " ".join(str(text or "").strip().split())
    if not s:
        return ""
    for pattern, repl in _VOICE_TYPO_FIXES:
        s = re.sub(pattern, repl, s, flags=re.I)
    return s.strip()


def parse_wake_command(text: str) -> WakeParseResult:
    """Parse whether an utterance invokes Chief and extract any trailing command."""
    raw = str(text or "").strip()
    if not raw:
        return WakeParseResult(triggered=False, command="", wake_only=False, raw=raw)

    cleaned = autocorrect_voice_text(raw).strip(" \t\r\n,.!?;:")
    m = _WAKE_PREFIX_RE.match(cleaned) or _BARE_MISHEARD_RE.match(cleaned)
    if not m:
        return WakeParseResult(triggered=False, command="", wake_only=False, raw=raw)

    tail = (m.group(1) or "").strip(" \t\r\n,.!?;:")
    if not tail:
        return WakeParseResult(triggered=True, command="", wake_only=True, raw=raw)
    return WakeParseResult(triggered=True, command=tail, wake_only=False, raw=raw)


class ChiefTTS:
    """Offline Windows SAPI speech synthesizer with barge-in and echo-guard timestamp."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = bool(enabled)
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self.last_spoken_end: float = 0.0

    @property
    def is_speaking(self) -> bool:
        with self._lock:
            if self._proc is None:
                return False
            if self._proc.poll() is None:
                return True
            self._proc = None
            self.last_spoken_end = time.monotonic()
            return False

    def speak(self, text: str, blocking: bool = False) -> None:
        if not self.enabled or os.name != "nt":
            return
        snippet = " ".join(str(text or "").strip().split())
        if not snippet:
            return
        snippet = snippet[:220].replace("'", "''")
        self.stop()
        ps = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.Rate = 1; "
            f"$s.Speak('{snippet}'); "
            "$s.Dispose()"
        )
        try:
            proc = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-WindowStyle",
                    "Hidden",
                    "-Command",
                    ps,
                ],
                creationflags=_CREATE_NO_WINDOW,
            )
            with self._lock:
                self._proc = proc
            if blocking:
                proc.wait(timeout=15)
                with self._lock:
                    if self._proc is proc:
                        self._proc = None
                    self.last_spoken_end = time.monotonic()
            else:
                def _watch(p: subprocess.Popen) -> None:
                    try:
                        p.wait()
                    except Exception:
                        pass
                    with self._lock:
                        if self._proc is p:
                            self._proc = None
                        self.last_spoken_end = time.monotonic()

                threading.Thread(target=_watch, args=(proc,), daemon=True).start()
        except Exception:
            with self._lock:
                self._proc = None

    def stop(self) -> None:
        """Immediately stop active speech output."""
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
            self.last_spoken_end = time.monotonic()


class _WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", ctypes.wintypes.WORD),
        ("nChannels", ctypes.wintypes.WORD),
        ("nSamplesPerSec", ctypes.wintypes.DWORD),
        ("nAvgBytesPerSec", ctypes.wintypes.DWORD),
        ("nBlockAlign", ctypes.wintypes.WORD),
        ("wBitsPerSample", ctypes.wintypes.WORD),
        ("cbSize", ctypes.wintypes.WORD),
    ]


class _WAVEHDR(ctypes.Structure):
    _fields_ = [
        ("lpData", ctypes.c_char_p),
        ("dwBufferLength", ctypes.wintypes.DWORD),
        ("dwBytesRecorded", ctypes.wintypes.DWORD),
        ("dwUser", ctypes.c_size_t),
        ("dwFlags", ctypes.wintypes.DWORD),
        ("dwLoops", ctypes.wintypes.DWORD),
        ("lpNext", ctypes.c_void_p),
        ("reserved", ctypes.c_size_t),
    ]


def _configure_winmm():
    global _WINMM_CONFIGURED
    winmm = ctypes.windll.winmm
    if not _WINMM_CONFIGURED:
        u = ctypes.wintypes.UINT
        dw = ctypes.wintypes.DWORD
        vp = ctypes.c_void_p
        winmm.waveInOpen.argtypes = [ctypes.POINTER(vp), u, ctypes.POINTER(_WAVEFORMATEX), ctypes.c_size_t, ctypes.c_size_t, dw]
        winmm.waveInOpen.restype = u
        winmm.waveInPrepareHeader.argtypes = [vp, ctypes.POINTER(_WAVEHDR), u]
        winmm.waveInPrepareHeader.restype = u
        winmm.waveInAddBuffer.argtypes = [vp, ctypes.POINTER(_WAVEHDR), u]
        winmm.waveInAddBuffer.restype = u
        winmm.waveInStart.argtypes = [vp]
        winmm.waveInStart.restype = u
        winmm.waveInStop.argtypes = [vp]
        winmm.waveInStop.restype = u
        winmm.waveInReset.argtypes = [vp]
        winmm.waveInReset.restype = u
        winmm.waveInUnprepareHeader.argtypes = [vp, ctypes.POINTER(_WAVEHDR), u]
        winmm.waveInUnprepareHeader.restype = u
        winmm.waveInClose.argtypes = [vp]
        winmm.waveInClose.restype = u
        _WINMM_CONFIGURED = True
    return winmm


def record_mic_wav(
    duration_sec: float = 2.6,
    stop_event: threading.Event | None = None,
    sample_rate: int = 16000,
    pause_event: threading.Event | None = None,
) -> tuple[bytes, float]:
    """Capture 16-bit mono PCM via Win32 winmm `waveInOpen`; return `(wav_bytes, rms)`."""
    if os.name != "nt":
        raise OSError("Win32 mic capture is only supported on Windows.")
    winmm = _configure_winmm()
    WAVE_MAPPER = 0xFFFFFFFF
    fmt = _WAVEFORMATEX(1, 1, sample_rate, sample_rate * 2, 2, 16, 0)
    hwi = ctypes.c_void_p()
    rc = winmm.waveInOpen(ctypes.byref(hwi), WAVE_MAPPER, ctypes.byref(fmt), 0, 0, 0)
    if rc != 0:
        raise OSError(f"Microphone unavailable (waveInOpen code {rc})")

    buf_len = max(2, int(sample_rate * max(0.1, duration_sec)) * 2)
    raw_buf = ctypes.create_string_buffer(buf_len)
    hdr = _WAVEHDR()
    hdr.lpData = ctypes.cast(raw_buf, ctypes.c_char_p)
    hdr.dwBufferLength = buf_len
    prepared = False
    pcm = b""
    try:
        rc_p = winmm.waveInPrepareHeader(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
        if rc_p != 0:
            raise OSError(f"waveInPrepareHeader failed ({rc_p})")
        prepared = True
        rc_a = winmm.waveInAddBuffer(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
        if rc_a != 0:
            raise OSError(f"waveInAddBuffer failed ({rc_a})")
        rc_s = winmm.waveInStart(hwi)
        if rc_s != 0:
            raise OSError(f"waveInStart failed ({rc_s})")

        deadline = time.monotonic() + duration_sec
        while time.monotonic() < deadline:
            if stop_event is not None and stop_event.is_set():
                break
            if pause_event is not None and pause_event.is_set():
                break
            time.sleep(0.05)

        winmm.waveInStop(hwi)
        winmm.waveInReset(hwi)
        wait_deadline = time.monotonic() + 0.35
        while time.monotonic() < wait_deadline:
            if hdr.dwFlags & _WHDR_DONE:
                break
            time.sleep(0.02)
        recorded = min(int(hdr.dwBytesRecorded), buf_len)
        pcm = raw_buf.raw[:recorded]
    finally:
        if prepared:
            for _ in range(5):
                if winmm.waveInUnprepareHeader(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr)) != _WAVERR_STILLPLAYING:
                    break
                time.sleep(0.03)
        for _ in range(5):
            if winmm.waveInClose(hwi) != _WAVERR_STILLPLAYING:
                break
            time.sleep(0.03)

    n = len(pcm) // 2
    if n > 0:
        samples = struct.unpack(f"<{n}h", pcm[: n * 2])
        rms = (sum(s * s for s in samples) / n) ** 0.5
    else:
        rms = 0.0

    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm[: n * 2])
    return bio.getvalue(), rms


def record_vad_utterance(
    stop_event: threading.Event | None = None,
    pause_event: threading.Event | None = None,
    on_level: Callable[[float], None] | None = None,
    *,
    sample_rate: int = 16000,
    chunk_ms: int = 100,
    speech_rms: float = 24.0,
    silence_end_s: float = 0.55,
    max_utterance_s: float = 4.5,
    idle_timeout_s: float = 2.0,
) -> tuple[bytes, float, bool]:
    """Capture a spoken utterance using 100ms Win32 PCM chunks with live RMS callbacks.

    Returns `(wav_bytes, peak_rms, heard_speech)`:
    - Emits `on_level(rms)` every ~100ms so the Listening Preview HUD stays live.
    - Keeps a 200ms pre-roll ring buffer so "Hey Chief" is never clipped.
    - Ends immediately once `silence_end_s` of silence follows speech.
    """
    if os.name != "nt":
        raise OSError("Win32 mic capture is only supported on Windows.")
    from collections import deque

    chunk_s = max(0.05, float(chunk_ms) / 1000.0)
    pre_roll: deque[bytes] = deque(maxlen=2)
    collected: list[bytes] = []
    heard_speech = False
    peak_rms = 0.0
    speech_started_at = 0.0
    last_voice_at = 0.0
    started_at = time.monotonic()

    while True:
        if (stop_event is not None and stop_event.is_set()) or (pause_event is not None and pause_event.is_set()):
            break
        wav_bytes, rms = record_mic_wav(
            duration_sec=chunk_s,
            stop_event=stop_event,
            sample_rate=sample_rate,
            pause_event=pause_event,
        )
        now = time.monotonic()
        if on_level is not None:
            try:
                on_level(rms)
            except Exception:
                pass
        if rms > peak_rms:
            peak_rms = rms

        # Extract raw PCM frames from the mini WAV chunk.
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            pcm_chunk = wf.readframes(wf.getnframes())

        if not heard_speech:
            if rms >= speech_rms:
                heard_speech = True
                speech_started_at = now
                last_voice_at = now
                collected.extend(pre_roll)
                collected.append(pcm_chunk)
            else:
                pre_roll.append(pcm_chunk)
                if (now - started_at) >= idle_timeout_s:
                    break
        else:
            collected.append(pcm_chunk)
            if rms >= speech_rms * 0.72:
                last_voice_at = now
            elif (now - last_voice_at) >= silence_end_s:
                break
            if (now - speech_started_at) >= max_utterance_s:
                break

    pcm_all = b"".join(collected)
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_all)
    return bio.getvalue(), peak_rms, heard_speech


def _build_multipart(fields: dict[str, str], file_field: str, filename: str, data: bytes, mime: str) -> tuple[bytes, str]:
    boundary = f"----ChiefBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for k, v in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode("utf-8"))
        chunks.append(f"{v}\r\n".encode("utf-8"))
    chunks.append(f"--{boundary}\r\n".encode("ascii"))
    chunks.append(
        f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'.encode("utf-8")
    )
    chunks.append(f"Content-Type: {mime}\r\n\r\n".encode("ascii"))
    chunks.append(data)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("ascii"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def transcribe_wav_openai(
    wav_bytes: bytes,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    language: str = "en",
    models: tuple[str, ...] = ("gpt-4o-mini-transcribe", "whisper-1"),
    timeout_s: float = 15.0,
    opener=None,
) -> str:
    """Transcribe WAV audio via OpenAI `/v1/audio/transcriptions` using stdlib HTTP."""
    key = (api_key if api_key is not None else get_env_key("OPENAI_API_KEY")).strip()
    if not key:
        raise ValueError("OPENAI_API_KEY is not set.")
    root = (base_url or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    url = f"{root}/audio/transcriptions"
    open_fn = opener if opener is not None else urllib.request.urlopen

    last_exc: BaseException | None = None
    for model in models:
        fields = {"model": model}
        if language and language != "auto":
            fields["language"] = language
        body, content_type = _build_multipart(
            fields,
            "file",
            "command.wav",
            wav_bytes,
            "audio/wav",
        )
        req = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": content_type,
            },
        )
        try:
            with open_fn(req, timeout=timeout_s) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw)
            return str(data.get("text", "")).strip()
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            detail = redact(err_body or str(exc.reason), extra=(key,))
            last_exc = RuntimeError(f"{exc.code} {detail}")
            if exc.code in (401, 403):
                raise last_exc from exc
            continue
        except Exception as exc:
            last_exc = RuntimeError(redact(str(exc), extra=(key,)))
            continue
    if last_exc is not None:
        raise last_exc
    return ""


def transcribe_wav_gemini(wav_bytes: bytes, *, api_key: str | None = None) -> str:
    """Transcribe WAV audio via Gemini REST inlineData (stdlib HTTP, no SDK required)."""
    key = (api_key if api_key is not None else get_env_key("GEMINI_API_KEY")).strip()
    if not key:
        return ""
    b64 = base64.b64encode(wav_bytes).decode("ascii")
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": (
                            "Transcribe the spoken desktop command verbatim (wake word is 'Chief'). "
                            "Return ONLY the plain spoken words, or empty string if silent/background noise."
                        )
                    },
                    {"inlineData": {"mimeType": "audio/wav", "data": b64}},
                ],
            }
        ]
    }
    body = json.dumps(payload).encode("utf-8")
    for model in ("gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-2.5-flash"):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        try:
            req = urllib.request.Request(
                url, data=body, headers={"Content-Type": "application/json"}, method="POST"
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                txt = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                return txt.strip("\"' ")
        except Exception:
            continue
    return ""


def transcribe_wav_windows(wav_bytes: bytes, min_confidence: float = 0.35) -> str:
    """Offline Windows System.Speech WAV recognition fallback with high-priority wake grammar."""
    if os.name != "nt":
        return ""
    cmds = [
        "chief", "hey chief", "hi chief", "ok chief", "chief stop", "stop everything",
        "hey chief open youtube", "hey chief play music", "hey chief open spotify",
        "hey chief open chrome", "hey chief open notepad", "hey chief scroll down",
        "hey chief scroll up", "hey chief next tab", "open youtube", "play music",
        "play music from youtube", "open spotify", "open chrome", "open notepad",
        "scroll down", "scroll up", "next tab", "zoom in", "zoom out", "undo",
    ]
    choices_str = ", ".join(f"'{c}'" for c in cmds)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            tmp_path = Path(tf.name)
            tf.write(wav_bytes)
        esc = str(tmp_path).replace("'", "''")
        ps = (
            "Add-Type -AssemblyName System.Speech; "
            "$r = New-Object System.Speech.Recognition.SpeechRecognitionEngine; "
            f"$choices = New-Object System.Speech.Recognition.Choices([string[]]@({choices_str})); "
            "$gb = New-Object System.Speech.Recognition.GrammarBuilder($choices); "
            "$cg = New-Object System.Speech.Recognition.Grammar($gb); "
            "$cg.Priority = 10; "
            "$r.LoadGrammar($cg); "
            "$r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar)); "
            f"$r.SetInputToWaveFile('{esc}'); "
            "$res = $r.Recognize(); "
            "$r.Dispose(); "
            f"if ($res -and $res.Text -and $res.Confidence -ge {min_confidence}) {{ Write-Output $res.Text }}"
        )
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=_CREATE_NO_WINDOW,
        )
        return proc.stdout.strip()
    except Exception:
        return ""
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass


def transcribe_wav(
    wav_bytes: bytes,
    min_confidence: float = 0.35,
    *,
    language: str = "en",
    local_only: bool = False,
    local_stt_url: str = "http://127.0.0.1:8080/inference",
) -> str:
    """Transcribe audio; when `local_only=True`, strictly enforces loopback/on-device privacy."""
    if local_only:
        from .local_voice import transcribe_local_only

        return transcribe_local_only(wav_bytes, stt_url=local_stt_url, language=language)
    if get_env_key("OPENAI_API_KEY"):
        try:
            txt = transcribe_wav_openai(wav_bytes, language=language)
            if txt:
                return txt
        except Exception:
            pass
    if get_env_key("GEMINI_API_KEY"):
        txt = transcribe_wav_gemini(wav_bytes)
        if txt:
            return txt
    return transcribe_wav_windows(wav_bytes, min_confidence=min_confidence)


class ChiefWakeListener:
    """Continuous wake-word listener for 'Chief' / 'Hey Chief' with follow-up window."""

    def __init__(
        self,
        tts: ChiefTTS,
        *,
        on_wake: Callable[[str], None] | None = None,
        on_command: Callable[[str], None] | None = None,
        on_stop: Callable[[], None] | None = None,
        on_status: Callable[[str], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_level: Callable[[float], None] | None = None,
        on_transcript: Callable[[str], None] | None = None,
        arm_window_s: float = 8.0,
        echo_guard_s: float = 0.45,
        rms_threshold: float = 24.0,
    ) -> None:
        self.tts = tts
        self.on_wake = on_wake
        self.on_command = on_command
        self.on_stop = on_stop
        self.on_status = on_status
        self.on_error = on_error
        self.on_level = on_level
        self.on_transcript = on_transcript
        self.arm_window_s = float(arm_window_s)
        self.echo_guard_s = float(echo_guard_s)
        self.rms_threshold = float(rms_threshold)

        self.state = "idle"  # idle | listening | armed | speaking | acting
        self.ignore_while_acting = False
        self._armed_until: float = 0.0
        self._running = False
        self._stop_ev = threading.Event()
        self._one_shot_ev = threading.Event()
        self._mic_lock = threading.Lock()
        self._watch = MicrophoneAudioWatch(warn_after_s=2.0, stop_after_s=12.0)

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_armed(self) -> bool:
        return time.monotonic() <= self._armed_until

    def process_transcript(self, text: str, now: float | None = None) -> tuple[str, str]:
        """Classify a transcript against the wake-word & armed follow-up state machine.

        Returns `(event, payload)` where event is `"ignore" | "wake_ack" | "command" | "stop"`.
        """
        ts = time.monotonic() if now is None else float(now)
        cleaned = autocorrect_voice_text(text)
        if not cleaned:
            return "ignore", ""

        low = cleaned.lower().strip(" \t\r\n,.!?;:")
        if low in _STOP_PHRASES:
            self._armed_until = 0.0
            self.state = "listening" if self._running else "idle"
            return "stop", ""

        parsed = parse_wake_command(cleaned)
        if parsed.triggered:
            if parsed.wake_only:
                self._armed_until = ts + self.arm_window_s
                self.state = "armed"
                ack = "Yes? I'm listening."
                return "wake_ack", ack
            self._armed_until = 0.0
            self.state = "acting"
            return "command", parsed.command

        # Follow-up window right after bare "Chief" / "Hey Chief"
        if ts <= self._armed_until:
            self._armed_until = 0.0
            self.state = "acting"
            return "command", cleaned.strip(" \t\r\n,.!?;:")

        return "ignore", ""

    def listen_once(self, timeout_sec: float = 4.5) -> str:
        """Capture and transcribe a single spoken command with VAD endpointing."""
        self.tts.stop()
        self._one_shot_ev.set()
        try:
            if self.on_status:
                self.on_status("Listening...")
            with self._mic_lock:
                wav_bytes, rms, heard = record_vad_utterance(
                    stop_event=self._stop_ev,
                    on_level=self.on_level,
                    speech_rms=max(12.0, self.rms_threshold * 0.75),
                    silence_end_s=0.55,
                    max_utterance_s=float(timeout_sec),
                    idle_timeout_s=float(timeout_sec),
                )
            if not heard or rms < 8.0:
                return ""
            txt = transcribe_wav(wav_bytes, min_confidence=0.35)
            norm = autocorrect_voice_text(txt)
            if norm and self.on_transcript:
                self.on_transcript(norm)
            return norm
        finally:
            self._one_shot_ev.clear()
            if self.on_level:
                self.on_level(0.0)
            if self.on_status:
                self.on_status('Listening for "Chief"...' if self._running else "Voice idle")

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._stop_ev.clear()
        self.state = "listening"
        self._watch.start(time.monotonic())
        if self.on_status:
            self.on_status('Listening for "Chief"...')

        def _loop() -> None:
            last_text = ""
            last_ts = 0.0
            try:
                while self._running and not self._stop_ev.is_set():
                    if self._one_shot_ev.is_set() or self.ignore_while_acting:
                        if self.on_level:
                            self.on_level(0.0)
                        time.sleep(0.12)
                        continue
                    if self.tts.is_speaking or (time.monotonic() - self.tts.last_spoken_end) < self.echo_guard_s:
                        if self.on_level:
                            self.on_level(0.0)
                        time.sleep(0.1)
                        continue

                    try:
                        with self._mic_lock:
                            if not self._running or self._stop_ev.is_set() or self._one_shot_ev.is_set():
                                continue
                            wav_bytes, rms, heard = record_vad_utterance(
                                stop_event=self._stop_ev,
                                pause_event=self._one_shot_ev,
                                on_level=self.on_level,
                                speech_rms=self.rms_threshold,
                                silence_end_s=0.55,
                                max_utterance_s=4.5 if self.is_armed else 3.2,
                                idle_timeout_s=1.5,
                            )
                        now = time.monotonic()
                        self._watch.on_pcm(now)
                        if not self._running or self._stop_ev.is_set():
                            break
                        if self._one_shot_ev.is_set() or self.ignore_while_acting:
                            continue
                        if self.tts.is_speaking or (now - self.tts.last_spoken_end) < self.echo_guard_s:
                            continue
                        if not heard or rms < self.rms_threshold:
                            if self.state == "armed" and not self.is_armed:
                                self.state = "listening"
                                if self.on_status:
                                    self.on_status('Listening for "Chief"...')
                            continue

                        txt = transcribe_wav(wav_bytes, min_confidence=0.40)
                        if not txt:
                            continue
                        norm = autocorrect_voice_text(txt)
                        if self.on_transcript:
                            self.on_transcript(norm)
                        low = norm.lower()
                        if low == last_text and (now - last_ts) < 1.8:
                            continue
                        last_text = low
                        last_ts = now

                        event, payload = self.process_transcript(norm, now=now)
                        if event == "stop":
                            self.tts.stop()
                            if self.on_stop:
                                self.on_stop()
                        elif event == "wake_ack":
                            if self.on_status:
                                self.on_status('Heard "Chief" — speak command...')
                            if self.on_wake:
                                self.on_wake(payload)
                            self.tts.speak(payload)
                        elif event == "command":
                            if self.on_status:
                                self.on_status(f"Command: {payload[:36]}")
                            if self.on_command:
                                self.on_command(payload)
                    except OSError as exc:
                        # No mic / hardware error: report cleanly and stop retrying forever.
                        self._running = False
                        self.state = "idle"
                        if self.on_error:
                            self.on_error(str(exc))
                        break
                    except Exception as exc:
                        wstate = self._watch.check(time.monotonic())
                        if self.on_error:
                            self.on_error(redact(str(exc)))
                        if wstate == "stop":
                            break
                        time.sleep(0.35)
            finally:
                self._running = False
                self._watch.stop()
                self.state = "idle"
                if self.on_status:
                    self.on_status("Voice OFF")

        threading.Thread(target=_loop, daemon=True).start()

    def stop(self) -> None:
        self._running = False
        self._armed_until = 0.0
        self._stop_ev.set()
        self.state = "idle"
        if self.on_status:
            self.on_status("Voice OFF")
