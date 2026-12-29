"""CHIEF 5.0 Phase 4 — Live Voice & Vision Bridge reusing `src/freefall/live/`.

Connects Gemini Live / OpenAI Realtime capability checks to CHIEF's provider layer while:
- Never pretending text-only models (e.g. `deepseek-chat`, `deepseek-reasoner`) support live audio/vision.
- Preserving offline `faster-whisper` wake/command recognition for English, Hindi, and Telugu.
- Allowing safe read-only preparation while speaking, gating consequential actions until intent is confirmed.
"""

from __future__ import annotations

from typing import Any

try:
    from freefall.live import DEFAULT_LIVE, LIVE_VENDORS, fallbacks as ff_live_fallbacks
except Exception:
    DEFAULT_LIVE = "gemini-live:gemini-live-1"
    LIVE_VENDORS = {"gemini-live": "gemini", "openai-realtime": "openai", "fake": "fake"}

    def ff_live_fallbacks(_spec: str | None) -> tuple[str, ...]:
        return ()

from .providers import get_model_capabilities, resolve_key

LIVE_AUDIO_VISION_MODELS: dict[str, dict[str, Any]] = {
    "gemini-live:gemini-live-1": {"provider": "gemini", "audio_in": True, "audio_out": True, "vision": True, "realtime": True},
    "gemini-live:gemini-4-live": {"provider": "gemini", "audio_in": True, "audio_out": True, "vision": True, "realtime": True},
    "openai-realtime:gpt-4o-realtime": {"provider": "openai", "audio_in": True, "audio_out": True, "vision": False, "realtime": True},
    "fake:live": {"provider": "fake", "audio_in": True, "audio_out": True, "vision": True, "realtime": True},
}


class LiveCapabilityError(RuntimeError):
    """Raised when a caller attempts live audio/vision on an unsupported text-only model."""


def inspect_live_capabilities(model_spec: str) -> dict[str, Any]:
    spec = str(model_spec or DEFAULT_LIVE).strip()
    if spec in LIVE_AUDIO_VISION_MODELS:
        info = dict(LIVE_AUDIO_VISION_MODELS[spec])
        has_key = True if info["provider"] == "fake" else bool(resolve_key(info["provider"])[0])
        return {"spec": spec, "supported": True, "configured": has_key, "fallbacks": list(ff_live_fallbacks(spec)), **info}
    caps = get_model_capabilities(spec)
    return {
        "spec": spec,
        "provider": caps.provider,
        "supported": False,
        "configured": bool(resolve_key(caps.provider)[0]),
        "audio_in": False,
        "audio_out": False,
        "vision": caps.vision,
        "realtime": False,
        "reason": f"Model '{spec}' does not support bidirectional live audio streaming.",
    }


def require_live_audio_support(model_spec: str) -> dict[str, Any]:
    info = inspect_live_capabilities(model_spec)
    if not info["supported"]:
        raise LiveCapabilityError(info.get("reason") or f"Live audio unsupported for '{model_spec}'.")
    return info


class LiveVoiceVisionBridge:
    """Thin CHIEF coordinator around `src/freefall/live/` + offline Whisper (`en`/`hi`/`te`)."""

    def __init__(self, *, default_spec: str = DEFAULT_LIVE) -> None:
        self.default_spec = default_spec
        self.supported_languages = ("en", "hi", "te")

    def status(self) -> dict[str, Any]:
        return {
            "default_live_spec": self.default_spec,
            "known_vendors": sorted(LIVE_VENDORS.keys()),
            "supported_languages": list(self.supported_languages),
            "offline_wake": "faster-whisper (local)",
            "default_capabilities": inspect_live_capabilities(self.default_spec),
        }

    def can_start_preparation(self, partial_transcript: str) -> bool:
        """Allow safe read-only prep (e.g. warming context) during speech without executing consequential actions."""
        t = str(partial_transcript or "").strip().lower()
        return len(t.split()) >= 2 and not any(w in t for w in ("delete", "send", "buy", "pay", "shutdown", "uninstall"))

    def may_execute_consequential(self, *, is_final_utterance: bool, approved: bool) -> bool:
        return bool(is_final_utterance and approved)
