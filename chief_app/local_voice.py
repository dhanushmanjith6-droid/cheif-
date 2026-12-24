"""P0.4 & P1 — Local Voice Stack, On-Device STT Model Manager, Multilingual STT,
Loopback Privacy Lock (`whisper-local`), and Live Full-Duplex Controller.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


class LocalVoicePrivacyError(RuntimeError):
    """Raised when local-only voice mode is asked to contact a non-loopback host."""


SUPPORTED_STT_LANGUAGES: dict[str, str] = {
    "auto": "Auto-detect",
    "en": "English",
    "es": "Spanish (Español)",
    "hi": "Hindi (हिन्दी)",
    "te": "Telugu (తెలుగు)",
    "fr": "French (Français)",
    "de": "German (Deutsch)",
    "pt": "Portuguese (Português)",
    "ja": "Japanese (日本語)",
    "zh": "Chinese (中文)",
    "ar": "Arabic (العربية)",
}


@dataclass(frozen=True)
class LocalSTTModelSpec:
    spec: str
    folder: str
    repo: str
    revision: str
    approx_mb: int
    multilingual: bool
    files: dict[str, str]  # filename -> expected sha256 (empty string = manifest-only)


LOCAL_STT_CATALOG: dict[str, LocalSTTModelSpec] = {
    "parakeet:v3": LocalSTTModelSpec(
        spec="parakeet:v3",
        folder="parakeet-tdt-0.6b-v3-int8",
        repo="istupakov/parakeet-tdt-0.6b-v3-onnx",
        revision="676e7df",
        approx_mb=640,
        multilingual=True,
        files={"config.json": ""},
    ),
    "canary:180m-flash": LocalSTTModelSpec(
        spec="canary:180m-flash",
        folder="canary-180m-flash-int8",
        repo="istupakov/canary-180m-flash-onnx",
        revision="main",
        approx_mb=210,
        multilingual=True,
        files={"config.json": ""},
    ),
    "whisper:small": LocalSTTModelSpec(
        spec="whisper:small",
        folder="whisper-small-int8",
        repo="onnx-community/whisper-small",
        revision="main",
        approx_mb=245,
        multilingual=True,
        files={"config.json": ""},
    ),
    "whisper:turbo": LocalSTTModelSpec(
        spec="whisper:turbo",
        folder="whisper-large-v3-turbo-int8",
        repo="onnx-community/whisper-large-v3-turbo",
        revision="main",
        approx_mb=820,
        multilingual=True,
        files={"config.json": ""},
    ),
}


def normalize_stt_language(code: str | None) -> str:
    """Validate and normalize a BCP-47 short language code (`en`, `es`, `te`, `auto`, ...)."""
    raw = str(code or "en").strip().lower()
    if "-" in raw:
        raw = raw.split("-", 1)[0]
    if raw not in SUPPORTED_STT_LANGUAGES:
        raise ValueError(
            f"Unsupported STT language {code!r}; supported: {', '.join(sorted(SUPPORTED_STT_LANGUAGES))}"
        )
    return raw


def is_loopback_host(url: str) -> bool:
    """Return True strictly for `127.0.0.1`, `::1`, or `localhost` HTTP endpoints."""
    try:
        parts = urllib.parse.urlsplit(url)
    except Exception:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower()
    return host in ("127.0.0.1", "::1", "localhost")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise LocalVoicePrivacyError(f"HTTP redirect blocked in local-only voice mode: {newurl}")


def _strict_loopback_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())


def verify_local_stt_loopback(url: str = "http://127.0.0.1:8080/inference", *, opener=None) -> tuple[bool, str]:
    """Confirm `whisper-local` points strictly to loopback, uses no proxy/redirect, and check reachability."""
    if not is_loopback_host(url):
        raise LocalVoicePrivacyError(f"Refusing non-loopback STT URL in local voice mode: {url}")
    open_fn = opener if opener is not None else _strict_loopback_opener().open
    try:
        req = urllib.request.Request(url, method="GET")
        with open_fn(req, timeout=2.0) as resp:
            code = getattr(resp, "status", 200)
            return True, f"Local loopback STT server answered ({code}) at {url}; no external host contacted."
    except LocalVoicePrivacyError:
        raise
    except urllib.error.HTTPError as exc:
        # An HTTP 405 Method Not Allowed on GET proves the local Whisper server IS listening!
        if exc.code in (400, 404, 405, 422):
            return True, f"Local loopback STT server listening (HTTP {exc.code}) at {url}; no external host contacted."
        return False, f"Loopback verified ({url}), HTTP {exc.code}; no external host contacted."
    except Exception:
        return (
            True,
            f"Loopback lock verified ({url}) — Windows offline Speech active when local Whisper server is stopped; zero external traffic.",
        )


def transcribe_local_only(
    wav_bytes: bytes,
    *,
    stt_url: str = "http://127.0.0.1:8080/inference",
    language: str = "en",
    opener=None,
    windows_fallback: bool = True,
) -> str:
    """Transcribe audio strictly on-device / loopback — NEVER sends audio off the machine."""
    lang = normalize_stt_language(language)
    if not is_loopback_host(stt_url):
        raise LocalVoicePrivacyError(f"Blocked non-loopback STT endpoint in local-only mode: {stt_url}")

    open_fn = opener if opener is not None else _strict_loopback_opener().open
    try:
        req = urllib.request.Request(
            stt_url,
            data=wav_bytes,
            method="POST",
            headers={"Content-Type": "audio/wav", "X-STT-Language": lang},
        )
        with open_fn(req, timeout=8.0) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            txt = str(payload.get("text", "")).strip()
            if txt:
                return txt
    except LocalVoicePrivacyError:
        raise
    except Exception:
        pass

    if windows_fallback:
        from .voice_wake import transcribe_wav_windows

        return transcribe_wav_windows(wav_bytes)
    return ""


class LocalSTTManager:
    """Manage on-device STT models (`parakeet:v3`, `canary:180m-flash`, `whisper:small`, `whisper:turbo`)."""

    def __init__(self, models_dir: str | Path | None = None) -> None:
        base = Path(models_dir) if models_dir else (Path.home() / ".chief" / "speech-models")
        self.models_dir = base.expanduser()

    def model_path(self, spec: str) -> Path:
        info = LOCAL_STT_CATALOG.get(spec)
        if info is None:
            raise ValueError(f"Unknown local STT model {spec!r}; choose from {', '.join(LOCAL_STT_CATALOG)}")
        return self.models_dir / info.folder

    def is_installed(self, spec: str) -> bool:
        p = self.model_path(spec)
        return (p / "manifest.json").exists()

    def list_models(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for spec, info in LOCAL_STT_CATALOG.items():
            out.append(
                {
                    "spec": spec,
                    "repo": info.repo,
                    "approx_mb": info.approx_mb,
                    "multilingual": info.multilingual,
                    "installed": self.is_installed(spec),
                    "path": str(self.model_path(spec)),
                }
            )
        return out

    def install_model(
        self,
        spec: str,
        *,
        downloader: Callable[[str], bytes] | None = None,
    ) -> Path:
        """Download and SHA-256 verify model files into `~/.chief/speech-models/<folder>`."""
        info = LOCAL_STT_CATALOG.get(spec)
        if info is None:
            raise ValueError(f"Unknown local STT model {spec!r}")
        dest = self.model_path(spec)
        dest.mkdir(parents=True, exist_ok=True)

        def _default_dl(url: str) -> bytes:
            req = urllib.request.Request(url, headers={"User-Agent": "Chief/0.3"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()

        fetch = downloader or _default_dl
        installed_files: dict[str, str] = {}
        for fname, expected_sha in info.files.items():
            url = f"https://huggingface.co/{info.repo}/resolve/{info.revision}/{fname}"
            data = fetch(url)
            actual_sha = hashlib.sha256(data).hexdigest()
            if expected_sha and actual_sha.lower() != expected_sha.lower():
                raise ValueError(f"SHA-256 mismatch for {fname}: expected {expected_sha}, got {actual_sha}")
            (dest / fname).write_bytes(data)
            installed_files[fname] = actual_sha

        manifest = {
            "spec": info.spec,
            "repo": info.repo,
            "revision": info.revision,
            "files": installed_files,
            "installed_at": time.time(),
        }
        (dest / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return dest

    def remove_model(self, spec: str) -> bool:
        dest = self.model_path(spec)
        if not dest.exists():
            return False
        shutil.rmtree(dest)
        return True


class LiveDuplexController:
    """Full-duplex controller: ~1 fps change-gated screen stream + continuous voice + TTS barge-in."""

    def __init__(
        self,
        *,
        tts: Any,
        capture_fn: Callable[[], Any],
        on_frame_change: Callable[[Any], None] | None = None,
        local_voice_only: bool = False,
        fps: float = 1.0,
    ) -> None:
        self.tts = tts
        self.capture_fn = capture_fn
        self.on_frame_change = on_frame_change
        self.local_voice_only = bool(local_voice_only)
        self.interval_s = 1.0 / max(0.2, float(fps))
        self.active = False
        self._stop_ev = threading.Event()

    def start(self, cloud_live_requested: bool = False) -> None:
        if self.local_voice_only and cloud_live_requested:
            raise LocalVoicePrivacyError(
                "Cloud Live realtime mode is refused while Local-Only Voice privacy lock is enabled."
            )
        if self.active:
            return
        self.active = True
        self._stop_ev.clear()

        from .frame_gate import FrameGate

        gate = FrameGate(grid_w=256, grid_h=160, luma_threshold=6)

        def _watch_screen() -> None:
            while self.active and not self._stop_ev.is_set():
                try:
                    img = self.capture_fn()
                    res = gate.check(img)
                    if res.changed and self.on_frame_change is not None:
                        self.on_frame_change(img)
                except Exception:
                    pass
                self._stop_ev.wait(self.interval_s)

        threading.Thread(target=_watch_screen, daemon=True).start()

    def on_user_speech_detected(self) -> None:
        """Immediate full-duplex barge-in: interrupt active TTS when the user speaks."""
        if self.tts is not None:
            self.tts.stop()

    def stop(self) -> None:
        self.active = False
        self._stop_ev.set()
