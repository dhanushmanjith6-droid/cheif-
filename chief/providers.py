"""CHIEF 5.0 Model & Provider Layer — DeepSeek Default, Capability Registry, Model Discovery & Failover.

Supports:
  deepseek:deepseek-chat | deepseek:deepseek-reasoner (default provider)
  gemini:<model> | openai:<model> | anthropic:<model> | openrouter:<model>
  ollama:<model> | lmstudio:<model> | vllm:<model> | openai-compatible:<model> | chatgpt:codex | fake:demo

Security & capability invariants:
- API keys are retrieved strictly inside the backend from `SecretVault` (Windows Credential Manager
  or DPAPI vault), process env, or HKCU User env — NEVER written to source, logs, or frontend JS.
- `deepseek-chat` and `deepseek-reasoner` declare `vision=False`. Image payloads are NEVER sent
  to non-vision models (`VisionCapabilityError` / automatic vision-model routing).
- Temperature is sent ONLY to models that support it (`supports_temperature=True`).
"""

from __future__ import annotations

import base64
import io
import json
import os
import platform
import socket
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from typing import Any, Callable, Iterator

from PIL import Image

from .secret_vault import _wincred_read, get_default_vault, sanitize_api_key_input
from .storage import redact_secrets

_HTTP_CLIENT_LOCK = threading.Lock()
_HTTP_CLIENT: Any = None
_TELEMETRY_LOCK = threading.Lock()
_PROVIDER_TELEMETRY: dict[str, dict[str, Any]] = {}


def get_http_client() -> Any:
    """Return a shared persistent keep-alive httpx.Client (eliminates 250-450ms TLS handshakes)."""
    global _HTTP_CLIENT
    with _HTTP_CLIENT_LOCK:
        if _HTTP_CLIENT is None:
            try:
                import httpx

                _HTTP_CLIENT = httpx.Client(
                    timeout=httpx.Timeout(22.0, connect=6.0),
                    limits=httpx.Limits(max_keepalive_connections=10, max_connections=20, keepalive_expiry=90.0),
                    follow_redirects=True,
                )
            except Exception:
                return None
        return _HTTP_CLIENT


def prewarm_connections() -> None:
    """Background-warm TLS sockets to DeepSeek / Gemini API so the first command has zero handshake lag."""

    def _warm() -> None:
        client = get_http_client()
        if client is None:
            return
        try:
            if resolve_key("deepseek")[0]:
                client.head("https://api.deepseek.com/", timeout=3.5)
            if resolve_key("gemini")[0]:
                client.head("https://generativelanguage.googleapis.com/", timeout=3.5)
        except Exception:
            pass

    threading.Thread(target=_warm, daemon=True, name="chief-prewarm").start()


def gemini_fast_generation_config(
    model: str,
    *,
    max_output_tokens: int = 512,
    temperature: float = 0.1,
    fast_mode: bool = True,
) -> dict[str, Any]:
    """Return low-latency Gemini generationConfig (~40% faster via minimal thinking on Gemini 3/3.5)."""
    cfg: dict[str, Any] = {"maxOutputTokens": int(max_output_tokens), "temperature": float(temperature)}
    if fast_mode:
        low = model.lower()
        if "gemini-3" in low or "gemini-4" in low or "flash-lite-latest" in low:
            cfg["thinkingConfig"] = {"thinkingLevel": "minimal"}
        elif "2.5" in low:
            cfg["thinkingConfig"] = {"thinkingBudget": 0}
    return cfg


class VisionCapabilityError(RuntimeError):
    """Raised when an image is passed to a text-only model that does not support vision."""


@dataclass(frozen=True)
class ModelCapabilities:
    provider: str
    model: str
    display_name: str
    text: bool = True
    vision: bool = False
    tools: bool = True
    reasoning: bool = False
    streaming: bool = True
    supports_temperature: bool = True
    context_window: int = 128000

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


PROVIDER_MODELS: tuple[str, ...] = (
    "deepseek:deepseek-chat",
    "deepseek:deepseek-flash",
    "deepseek:deepseek-v4-pro",
    "deepseek:deepseek-reasoner",
    "gemini:gemini-3.5-flash-lite",
    "gemini:gemini-3-flash-preview",
    "gemini:gemini-flash-lite-latest",
    "gemini:gemini-4-hydrogen",
    "gemini:gemini-3.8-flash",
    "openai:gpt-4.1-mini",
    "openai:gpt-4o-mini",
    "openai:gpt-4.1",
    "anthropic:claude-sonnet-4-5",
    "anthropic:claude-haiku-4-5",
    "openrouter:google/gemini-2.5-flash",
    "ollama:qwen2.5vl",
    "lmstudio:local-model",
    "vllm:local-model",
    "openai-compatible:default",
    "chatgpt:codex",
    "fake:demo",
)

MODEL_CAPABILITIES: dict[str, ModelCapabilities] = {
    "deepseek:deepseek-chat": ModelCapabilities("deepseek", "deepseek-chat", "DeepSeek Chat (V3)", text=True, vision=False, tools=True, reasoning=False, streaming=True, supports_temperature=True, context_window=64000),
    "deepseek:deepseek-flash": ModelCapabilities("deepseek", "deepseek-flash", "DeepSeek V4.1 Flash", text=True, vision=True, tools=True, reasoning=False, streaming=True, supports_temperature=True, context_window=1048576),
    "deepseek:deepseek-v4-pro": ModelCapabilities("deepseek", "deepseek-v4-pro", "DeepSeek V4 Pro", text=True, vision=False, tools=True, reasoning=True, streaming=True, supports_temperature=False, context_window=1048576),
    "deepseek:deepseek-reasoner": ModelCapabilities("deepseek", "deepseek-reasoner", "DeepSeek Reasoner (R1)", text=True, vision=False, tools=True, reasoning=True, streaming=True, supports_temperature=False, context_window=64000),
    "gemini:gemini-3.5-flash-lite": ModelCapabilities("gemini", "gemini-3.5-flash-lite", "Gemini 3.5 Flash Lite", text=True, vision=True, tools=True, reasoning=False, streaming=True, supports_temperature=True, context_window=1048576),
    "gemini:gemini-3-flash-preview": ModelCapabilities("gemini", "gemini-3-flash-preview", "Gemini 3 Flash Preview", text=True, vision=True, tools=True, reasoning=True, streaming=True, supports_temperature=True, context_window=1048576),
    "gemini:gemini-flash-lite-latest": ModelCapabilities("gemini", "gemini-flash-lite-latest", "Gemini Flash Lite Latest", text=True, vision=True, tools=True, reasoning=False, streaming=True, supports_temperature=True, context_window=1048576),
    "gemini:gemini-4-hydrogen": ModelCapabilities("gemini", "gemini-4-hydrogen", "Gemini 4 Hydrogen", text=True, vision=True, tools=True, reasoning=True, streaming=True, supports_temperature=True, context_window=1048576),
    "gemini:gemini-3.8-flash": ModelCapabilities("gemini", "gemini-3.8-flash", "Gemini 3.8 Flash", text=True, vision=True, tools=True, reasoning=True, streaming=True, supports_temperature=True, context_window=1048576),
    "openai:gpt-4.1-mini": ModelCapabilities("openai", "gpt-4.1-mini", "GPT-4.1 Mini", text=True, vision=True, tools=True, reasoning=False, streaming=True, supports_temperature=True, context_window=1048576),
    "openai:gpt-4o-mini": ModelCapabilities("openai", "gpt-4o-mini", "GPT-4o Mini", text=True, vision=True, tools=True, reasoning=False, streaming=True, supports_temperature=True, context_window=128000),
    "openai:gpt-4.1": ModelCapabilities("openai", "gpt-4.1", "GPT-4.1", text=True, vision=True, tools=True, reasoning=True, streaming=True, supports_temperature=True, context_window=1048576),
    "anthropic:claude-sonnet-4-5": ModelCapabilities("anthropic", "claude-sonnet-4-5", "Claude Sonnet 4.5", text=True, vision=True, tools=True, reasoning=True, streaming=True, supports_temperature=True, context_window=200000),
    "anthropic:claude-haiku-4-5": ModelCapabilities("anthropic", "claude-haiku-4-5", "Claude Haiku 4.5", text=True, vision=True, tools=True, reasoning=False, streaming=True, supports_temperature=True, context_window=200000),
    "openrouter:google/gemini-2.5-flash": ModelCapabilities("openrouter", "google/gemini-2.5-flash", "OpenRouter Gemini 2.5 Flash", text=True, vision=True, tools=True, reasoning=True, streaming=True, supports_temperature=True, context_window=1048576),
    "ollama:qwen2.5vl": ModelCapabilities("ollama", "qwen2.5vl", "Ollama Qwen 2.5 VL (Local)", text=True, vision=True, tools=False, reasoning=False, streaming=True, supports_temperature=True, context_window=32768),
    "lmstudio:local-model": ModelCapabilities("lmstudio", "local-model", "LM Studio Local Model", text=True, vision=False, tools=True, reasoning=False, streaming=True, supports_temperature=True, context_window=32768),
    "vllm:local-model": ModelCapabilities("vllm", "local-model", "vLLM Local Model", text=True, vision=False, tools=True, reasoning=False, streaming=True, supports_temperature=True, context_window=32768),
    "openai-compatible:default": ModelCapabilities("openai-compatible", "default", "OpenAI-Compatible Custom", text=True, vision=False, tools=True, reasoning=False, streaming=True, supports_temperature=True, context_window=128000),
    "chatgpt:codex": ModelCapabilities("chatgpt", "codex", "Codex CLI", text=True, vision=False, tools=True, reasoning=True, streaming=False, supports_temperature=False, context_window=128000),
    "fake:demo": ModelCapabilities("fake", "demo", "Offline Demo", text=True, vision=True, tools=True, reasoning=False, streaming=False, supports_temperature=True, context_window=32000),
}

GEMINI_FALLBACK_CHAIN: tuple[str, ...] = (
    "gemini:gemini-3.5-flash-lite",
    "gemini:gemini-3-flash-preview",
    "gemini:gemini-flash-lite-latest",
    "gemini:gemini-4-hydrogen",
    "gemini:gemini-3.8-flash",
)

GEMINI_IMAGE_MODELS: tuple[str, ...] = (
    "gemini-3.1-flash-image",
    "gemini-2.5-flash-image",
    "gemini-3.1-flash-lite-image",
    "gemini-nano-banana-3",
)

DECIDER_CATALOG: tuple[str, ...] = (
    "local",
    "gemini-decisions",
    "openai-decisions",
    "structured:deepseek:deepseek-chat",
    "structured:gemini:gemini-3.5-flash-lite",
    "fake",
)

PROVIDER_ENV_MAP: dict[str, tuple[str, ...]] = {
    "deepseek": ("DEEPSEEK_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "openrouter": ("OPENROUTER_API_KEY",),
    "openai-compatible": ("CHIEF_COMPAT_API_KEY", "OPENAI_API_KEY"),
    "ollama": (),
    "lmstudio": (),
    "vllm": (),
    "chatgpt": (),
    "fake": (),
}

LOCAL_BASE_URLS: dict[str, str] = {
    "ollama": "http://127.0.0.1:11434/v1",
    "lmstudio": "http://127.0.0.1:1234/v1",
    "vllm": "http://127.0.0.1:8000/v1",
}

CLOUD_BASE_URLS: dict[str, str] = {
    "deepseek": "https://api.deepseek.com",
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
}


def normalize_openai_base_url(base_url: str, endpoint: str = "chat/completions") -> str:
    """Build clean endpoint URL for both `https://api.deepseek.com` and `https://host/v1` without double `/v1/v1`."""
    base = str(base_url or "").strip().rstrip("/")
    ep = str(endpoint or "").strip().lstrip("/")
    if not base:
        return f"https://api.deepseek.com/{ep}"
    # If base is specifically DeepSeek root (`https://api.deepseek.com`), DeepSeek supports both `/chat/completions` & `/v1/chat/completions`.
    return f"{base}/{ep}"


def normalize_spec(spec: str) -> tuple[str, str]:
    raw = str(spec or "").strip()
    if not raw:
        return "deepseek", "deepseek-chat"
    if ":" not in raw:
        low = raw.lower()
        if low.startswith("deepseek"):
            return "deepseek", raw
        if low.startswith("gpt-"):
            return "openai", raw
        if low.startswith("claude-"):
            return "anthropic", raw
        return "gemini", raw
    vendor, model = raw.split(":", 1)
    v = {"google": "gemini", "claude": "anthropic", "codex": "chatgpt"}.get(vendor.strip().lower(), vendor.strip().lower())
    return v, model.strip() or "default"


def get_model_capabilities(spec: str) -> ModelCapabilities:
    """Return authoritative modality/feature capabilities for `spec` (safe conservative defaults for unknown IDs)."""
    vendor, model = normalize_spec(spec)
    key = f"{vendor}:{model}"
    if key in MODEL_CAPABILITIES:
        return MODEL_CAPABILITIES[key]
    low = model.lower()
    if vendor == "deepseek":
        is_reason = any(tok in low for tok in ("reasoner", "r1", "v4-pro"))
        has_vis = any(tok in low for tok in ("flash", "vision", "vl"))
        ctx = 1048576 if any(tok in low for tok in ("v4", "flash")) else 64000
        return ModelCapabilities(
            provider="deepseek",
            model=model,
            display_name=f"DeepSeek ({model})",
            text=True,
            vision=has_vis,
            tools=True,
            reasoning=is_reason,
            streaming=True,
            supports_temperature=not is_reason,
            context_window=ctx,
        )
    has_vis = any(tok in low for tok in ("vl", "vision", "gpt-4o", "gpt-4.1", "gemini", "claude-"))
    is_reason = any(tok in low for tok in ("reason", "r1", "o1", "o3", "o4", "thinking"))
    return ModelCapabilities(
        provider=vendor,
        model=model,
        display_name=f"{vendor.title()} ({model})",
        text=True,
        vision=has_vis,
        tools=vendor not in ("ollama",),
        reasoning=is_reason,
        streaming=vendor not in ("chatgpt", "fake"),
        supports_temperature=not is_reason,
        context_window=128000,
    )


def _record_telemetry(
    vendor: str,
    model: str,
    *,
    latency_ms: float,
    ok: bool,
    usage: dict[str, Any] | None = None,
    error: str = "",
) -> None:
    v = normalize_spec(f"{vendor}:{model}")[0]
    with _TELEMETRY_LOCK:
        st = _PROVIDER_TELEMETRY.setdefault(
            v,
            {
                "vendor": v,
                "last_model": "",
                "last_latency_ms": 0.0,
                "last_status": "idle",
                "last_error": "",
                "requests": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
            },
        )
        st["last_model"] = model
        st["last_latency_ms"] = round(max(0.0, float(latency_ms)), 1)
        st["last_status"] = "connected" if ok else "error"
        st["last_error"] = redact_secrets(error)[:180] if error else ""
        st["requests"] = int(st["requests"]) + 1
        if isinstance(usage, dict):
            st["prompt_tokens"] = int(st["prompt_tokens"]) + int(usage.get("prompt_tokens") or 0)
            st["completion_tokens"] = int(st["completion_tokens"]) + int(usage.get("completion_tokens") or 0)
            st["total_tokens"] = int(st["total_tokens"]) + int(usage.get("total_tokens") or 0)


def get_provider_telemetry(vendor: str = "") -> dict[str, Any]:
    with _TELEMETRY_LOCK:
        if vendor:
            v = normalize_spec(f"{vendor}:x")[0]
            return dict(
                _PROVIDER_TELEMETRY.get(
                    v,
                    {
                        "vendor": v,
                        "last_model": "",
                        "last_latency_ms": 0.0,
                        "last_status": "idle",
                        "last_error": "",
                        "requests": 0,
                        "prompt_tokens": 0,
                        "completion_tokens": 0,
                        "total_tokens": 0,
                    },
                )
            )
        return {k: dict(v) for k, v in _PROVIDER_TELEMETRY.items()}


def resolve_key(vendor: str, *, vault: Any = None) -> tuple[str, str]:
    """Return `(key, source)` from SecretVault (WinCred/DPAPI) -> process env -> HKCU User env."""
    v = str(vendor or "").strip().lower()
    if v not in PROVIDER_ENV_MAP:
        return "", "unset"
    target_vault = vault or get_default_vault()
    key, src = target_vault.get_key(v, include_env=True)
    if key:
        return key, src
    # Legacy fallback for direct `<ENV_NAME>` credential entries on Windows
    for env_name in PROVIDER_ENV_MAP.get(v, ()):
        cred = _wincred_read(env_name)
        if cred:
            return cred, "wincred"
    return "", "unset"


def select_best_model(
    *,
    enabled_providers: dict[str, bool] | None = None,
    default_model: str = "",
) -> str:
    """Auto-select the best configured model (defaulting to DeepSeek when configured)."""
    enabled = enabled_providers or {}

    def _is_on(vendor: str) -> bool:
        return bool(enabled.get(vendor, True))

    if default_model:
        dv, _dm = normalize_spec(default_model)
        if _is_on(dv) and (dv in ("fake", "ollama", "lmstudio", "vllm", "chatgpt") or resolve_key(dv)[0]):
            return f"{dv}:{_dm}"

    for vendor, spec in (
        ("deepseek", "deepseek:deepseek-chat"),
        ("gemini", "gemini:gemini-3.5-flash-lite"),
        ("openai", "openai:gpt-4.1-mini"),
        ("anthropic", "anthropic:claude-sonnet-4-5"),
        ("openrouter", "openrouter:google/gemini-2.5-flash"),
    ):
        if _is_on(vendor) and resolve_key(vendor)[0]:
            return spec
    for host, port, spec in (
        ("127.0.0.1", 11434, "ollama:qwen2.5vl"),
        ("127.0.0.1", 1234, "lmstudio:local-model"),
        ("127.0.0.1", 8000, "vllm:local-model"),
    ):
        v = spec.split(":", 1)[0]
        if not _is_on(v):
            continue
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return spec
        except OSError:
            pass
    if _is_on("chatgpt") and shutil.which("codex"):
        return "chatgpt:codex"
    return "fake:demo"


def select_vision_model(preferred: str = "") -> str:
    """Return a configured vision-capable model, NEVER returning a text-only model like DeepSeek."""
    if preferred:
        pv, pm = normalize_spec(preferred)
        spec = f"{pv}:{pm}"
        if get_model_capabilities(spec).vision and (pv == "fake" or pv in LOCAL_BASE_URLS or resolve_key(pv)[0]):
            return spec
    for vendor, spec in (
        ("gemini", "gemini:gemini-3.5-flash-lite"),
        ("openai", "openai:gpt-4.1-mini"),
        ("anthropic", "anthropic:claude-sonnet-4-5"),
        ("openrouter", "openrouter:google/gemini-2.5-flash"),
    ):
        if resolve_key(vendor)[0]:
            return spec
    try:
        with socket.create_connection(("127.0.0.1", 11434), timeout=0.2):
            return "ollama:qwen2.5vl"
    except OSError:
        pass
    return ""


def is_quota_or_transient_error(exc: BaseException) -> bool:
    low = str(exc).lower()
    return any(
        m in low
        for m in (
            "400", "401", "402", "403", "404", "429", "500", "503", "504",
            "not found", "not_found", "invalid_argument", "api_key_invalid", "permission_denied",
            "resource_exhausted", "insufficient_quota", "insufficient balance", "insufficient_balance",
            "credit_balance_exhausted", "not configured",
            "unavailable", "overloaded", "timed out", "timeout", "limit: 0",
        )
    )


def _is_vendor_auth_or_billing_error(exc: BaseException) -> bool:
    low = str(exc).lower()
    return any(
        m in low
        for m in (
            "401", "402", "authentication_error", "api_key_invalid",
            "insufficient_balance", "insufficient balance", "not configured",
        )
    )


def build_failover_chain(preferred: str, *, require_vision: bool = False) -> list[str]:
    v, m = normalize_spec(preferred)
    first = f"{v}:{m}"
    candidates: list[str] = [first]
    if not require_vision and resolve_key("deepseek")[0]:
        candidates.extend(("deepseek:deepseek-chat", "deepseek:deepseek-flash", "deepseek:deepseek-v4-pro", "deepseek:deepseek-reasoner"))
    elif require_vision and resolve_key("deepseek")[0]:
        candidates.append("deepseek:deepseek-flash")
    if resolve_key("gemini")[0]:
        candidates.extend(GEMINI_FALLBACK_CHAIN)
    if resolve_key("openai")[0]:
        candidates.extend(("openai:gpt-4.1-mini", "openai:gpt-4o-mini"))
    if resolve_key("anthropic")[0]:
        candidates.append("anthropic:claude-sonnet-4-5")
    seen: set[str] = set()
    out: list[str] = []
    for c in candidates:
        if c in seen:
            continue
        if require_vision and not get_model_capabilities(c).vision:
            continue
        seen.add(c)
        out.append(c)
    return out


def _encode_jpeg_b64(img: Image.Image, max_side: int = 1600, quality: int = 85) -> str:
    copy = img.copy().convert("RGB")
    if max(copy.size) > max_side:
        copy.thumbnail((max_side, max_side), Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    copy.save(buf, format="JPEG", quality=quality, optimize=False)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _http_post_json(url: str, payload: dict[str, Any], headers: dict[str, str], *, timeout: float = 22.0, opener=None) -> dict[str, Any]:
    if opener is None:
        client = get_http_client()
        if client is not None:
            resp = client.post(url, json=payload, headers=headers, timeout=timeout)
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:260]}")
            return resp.json()
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    open_fn = opener or urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:260]
        raise RuntimeError(f"HTTP {exc.code}: {body}") from exc


def _http_get_json(url: str, headers: dict[str, str], *, timeout: float = 12.0, opener=None) -> dict[str, Any]:
    if opener is None:
        client = get_http_client()
        if client is not None:
            resp = client.get(url, headers=headers, timeout=timeout)
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:260]}")
            return resp.json()
    req = urllib.request.Request(url, headers=headers, method="GET")
    open_fn = opener or urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:260]
        raise RuntimeError(f"HTTP {exc.code}: {body}") from exc


def _call_gemini(
    model: str,
    system_instruction: str,
    prompt: str,
    image: Image.Image | None,
    key: str,
    *,
    opener=None,
    fast_mode: bool = True,
    max_output_tokens: int = 1024,
    temperature: float | None = 0.1,
    image_max_side: int = 1600,
    image_quality: int = 85,
) -> str:
    if not key:
        raise ValueError("GEMINI_API_KEY is not set.")
    t0 = time.monotonic()
    parts: list[dict[str, Any]] = [{"text": prompt}]
    if image is not None:
        parts.append({"inlineData": {"mimeType": "image/jpeg", "data": _encode_jpeg_b64(image, max_side=image_max_side, quality=image_quality)}})
    temp_val = 0.1 if temperature is None else float(temperature)
    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": gemini_fast_generation_config(model, max_output_tokens=max_output_tokens, temperature=temp_val, fast_mode=fast_mode),
    }
    if system_instruction:
        payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    try:
        data = _http_post_json(url, payload, {"Content-Type": "application/json"}, timeout=24.0, opener=opener)
        um = data.get("usageMetadata") or {}
        _record_telemetry(
            "gemini",
            model,
            latency_ms=(time.monotonic() - t0) * 1000.0,
            ok=True,
            usage={
                "prompt_tokens": um.get("promptTokenCount", 0),
                "completion_tokens": um.get("candidatesTokenCount", 0),
                "total_tokens": um.get("totalTokenCount", 0),
            },
        )
        cands = data.get("candidates") or []
        if not cands:
            return ""
        text_parts = [p.get("text", "") for p in (cands[0].get("content", {}).get("parts") or []) if p.get("text")]
        return "".join(text_parts).strip()
    except Exception as exc:
        err = redact_secrets(f"Gemini {exc}", extra=(key,))
        _record_telemetry("gemini", model, latency_ms=(time.monotonic() - t0) * 1000.0, ok=False, error=err)
        raise RuntimeError(err) from exc


def _stream_gemini_lines(
    model: str,
    system_instruction: str,
    prompt: str,
    image: Image.Image | None,
    key: str,
) -> Iterator[str]:
    """True line-by-line SSE streaming from Gemini so step 1 executes while step 2 is still generating."""
    if not key:
        raise ValueError("GEMINI_API_KEY is not set.")
    client = get_http_client()
    if client is None:
        yield from _call_gemini(model, system_instruction, prompt, image, key, fast_mode=True, max_output_tokens=512).splitlines()
        return
    parts: list[dict[str, Any]] = [{"text": prompt}]
    if image is not None:
        parts.append({"inlineData": {"mimeType": "image/jpeg", "data": _encode_jpeg_b64(image, max_side=1600, quality=85)}})
    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": gemini_fast_generation_config(model, max_output_tokens=512, fast_mode=True),
    }
    if system_instruction:
        payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse&key={key}"
    buf = ""
    try:
        with client.stream("POST", url, json=payload, headers={"Content-Type": "application/json"}, timeout=22.0) as resp:
            if resp.status_code >= 400:
                body = resp.read().decode("utf-8", errors="replace")[:260]
                raise RuntimeError(redact_secrets(f"Gemini HTTP {resp.status_code}: {body}", extra=(key,)))
            for raw_line in resp.iter_lines():
                if not raw_line or not raw_line.startswith("data:"):
                    continue
                chunk_str = raw_line[5:].strip()
                if not chunk_str or chunk_str == "[DONE]":
                    continue
                try:
                    data = json.loads(chunk_str)
                except Exception:
                    continue
                cands = data.get("candidates") or []
                if not cands:
                    continue
                for p in cands[0].get("content", {}).get("parts") or []:
                    txt = p.get("text")
                    if not txt:
                        continue
                    buf += txt
                    while "\n" in buf:
                        line, buf = buf.split("\n", 1)
                        cleaned = line.strip()
                        if cleaned and not cleaned.startswith("```"):
                            yield cleaned
        if buf.strip() and not buf.strip().startswith("```"):
            yield buf.strip()
    except Exception as exc:
        raise RuntimeError(redact_secrets(f"Gemini {exc}", extra=(key,))) from exc


def _call_openai_compat(
    vendor: str,
    base_url: str,
    model: str,
    system_instruction: str,
    prompt: str,
    image: Image.Image | None,
    key: str,
    *,
    opener=None,
    temperature: float | None = None,
    max_output_tokens: int = 1024,
    image_max_side: int = 1600,
    image_quality: int = 85,
) -> str:
    caps = get_model_capabilities(f"{vendor}:{model}")
    if image is not None and not caps.vision:
        raise VisionCapabilityError(
            f"Model '{vendor}:{model}' does not support image/vision inputs. Select a vision-capable model."
        )
    if vendor in ("deepseek", "openai", "openrouter") and not key:
        env_hint = PROVIDER_ENV_MAP.get(vendor, ("API_KEY",))[0]
        raise ValueError(f"{env_hint} is not configured. Add it in CHIEF Settings -> API Settings.")

    t0 = time.monotonic()
    content: Any = prompt
    if image is not None:
        content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{_encode_jpeg_b64(image, max_side=image_max_side, quality=image_quality)}"}},
        ]
    msgs: list[dict[str, Any]] = []
    if system_instruction:
        msgs.append({"role": "system", "content": system_instruction})
    msgs.append({"role": "user", "content": content})

    payload: dict[str, Any] = {"model": model, "messages": msgs, "max_tokens": int(max_output_tokens)}
    if temperature is not None and caps.supports_temperature:
        payload["temperature"] = float(temperature)

    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    url = normalize_openai_base_url(base_url, "chat/completions")
    try:
        data = _http_post_json(url, payload, headers, timeout=28.0, opener=opener)
        _record_telemetry(
            vendor,
            model,
            latency_ms=(time.monotonic() - t0) * 1000.0,
            ok=True,
            usage=data.get("usage"),
        )
        return str(data["choices"][0]["message"]["content"]).strip()
    except Exception as exc:
        err = redact_secrets(f"{vendor.title()} {exc}", extra=(key,))
        _record_telemetry(vendor, model, latency_ms=(time.monotonic() - t0) * 1000.0, ok=False, error=err)
        raise RuntimeError(err) from exc


def _stream_openai_compat_lines(
    vendor: str,
    base_url: str,
    model: str,
    system_instruction: str,
    prompt: str,
    image: Image.Image | None,
    key: str,
    *,
    temperature: float | None = None,
    max_output_tokens: int = 512,
) -> Iterator[str]:
    """SSE line-by-line streaming for DeepSeek and OpenAI-compatible chat/completions endpoints."""
    caps = get_model_capabilities(f"{vendor}:{model}")
    if image is not None and not caps.vision:
        raise VisionCapabilityError(f"Model '{vendor}:{model}' does not support image/vision inputs.")
    client = get_http_client()
    if client is None:
        yield from _call_openai_compat(
            vendor, base_url, model, system_instruction, prompt, image, key,
            temperature=temperature, max_output_tokens=max_output_tokens,
        ).splitlines()
        return
    msgs: list[dict[str, Any]] = []
    if system_instruction:
        msgs.append({"role": "system", "content": system_instruction})
    msgs.append({"role": "user", "content": prompt})
    payload: dict[str, Any] = {"model": model, "messages": msgs, "max_tokens": int(max_output_tokens), "stream": True}
    if temperature is not None and caps.supports_temperature:
        payload["temperature"] = float(temperature)
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    url = normalize_openai_base_url(base_url, "chat/completions")
    buf = ""
    t0 = time.monotonic()
    try:
        with client.stream("POST", url, json=payload, headers=headers, timeout=28.0) as resp:
            if resp.status_code >= 400:
                body = resp.read().decode("utf-8", errors="replace")[:260]
                raise RuntimeError(redact_secrets(f"{vendor.title()} HTTP {resp.status_code}: {body}", extra=(key,)))
            for raw_line in resp.iter_lines():
                if not raw_line or not raw_line.startswith("data:"):
                    continue
                chunk_str = raw_line[5:].strip()
                if not chunk_str or chunk_str == "[DONE]":
                    continue
                try:
                    data = json.loads(chunk_str)
                except Exception:
                    continue
                choices = data.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                txt = delta.get("content")
                if not txt:
                    continue
                buf += txt
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    cleaned = line.strip()
                    if cleaned and not cleaned.startswith("```"):
                        yield cleaned
        if buf.strip() and not buf.strip().startswith("```"):
            yield buf.strip()
        _record_telemetry(vendor, model, latency_ms=(time.monotonic() - t0) * 1000.0, ok=True)
    except Exception as exc:
        err = redact_secrets(f"{vendor.title()} {exc}", extra=(key,))
        _record_telemetry(vendor, model, latency_ms=(time.monotonic() - t0) * 1000.0, ok=False, error=err)
        raise RuntimeError(err) from exc


def _call_anthropic(model: str, system_instruction: str, prompt: str, image: Image.Image | None, key: str, *, opener=None, temperature: float | None = None) -> str:
    if not key:
        raise ValueError("ANTHROPIC_API_KEY is not set.")
    t0 = time.monotonic()
    content: list[dict[str, Any]] = []
    if image is not None:
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _encode_jpeg_b64(image)}})
    content.append({"type": "text", "text": prompt})
    payload: dict[str, Any] = {"model": model, "max_tokens": 1024, "messages": [{"role": "user", "content": content}]}
    if system_instruction:
        payload["system"] = system_instruction
    if temperature is not None:
        payload["temperature"] = float(temperature)
    try:
        data = _http_post_json(
            "https://api.anthropic.com/v1/messages",
            payload,
            {"x-api-key": key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"},
            timeout=24.0,
            opener=opener,
        )
        _record_telemetry("anthropic", model, latency_ms=(time.monotonic() - t0) * 1000.0, ok=True, usage=data.get("usage"))
        return "".join(b.get("text", "") for b in (data.get("content") or []) if b.get("type") == "text").strip()
    except Exception as exc:
        err = redact_secrets(f"Anthropic {exc}", extra=(key,))
        _record_telemetry("anthropic", model, latency_ms=(time.monotonic() - t0) * 1000.0, ok=False, error=err)
        raise RuntimeError(err) from exc


def call_model(
    spec: str,
    *,
    system_instruction: str = "",
    prompt: str,
    image: Image.Image | None = None,
    opener=None,
    fast_mode: bool = True,
    max_output_tokens: int = 1024,
    temperature: float | None = None,
    base_url: str = "",
    image_max_side: int = 1600,
    image_quality: int = 85,
) -> str:
    """Call any configured provider via persistent keep-alive HTTP with strict vision-capability guard."""
    vendor, model = normalize_spec(spec)
    caps = get_model_capabilities(f"{vendor}:{model}")
    if image is not None and not caps.vision:
        raise VisionCapabilityError(
            f"Model '{vendor}:{model}' does not support image/vision inputs. Use a vision-capable model."
        )
    if vendor == "fake":
        if "scroll" in prompt.lower():
            return '{"say":"Scrolling down"}\n{"do":"scroll","amount":-360}\n{"done":true}'
        return '{"say":"Offline demo response."}\n{"done":true}'
    if vendor == "chatgpt":
        res = subprocess.run(["codex", "exec", prompt], capture_output=True, text=True, timeout=40)
        return (res.stdout or res.stderr).strip()
    key, _ = resolve_key(vendor)
    if vendor == "gemini":
        return _call_gemini(
            model, system_instruction, prompt, image, key,
            opener=opener, fast_mode=fast_mode, max_output_tokens=max_output_tokens,
            temperature=temperature, image_max_side=image_max_side, image_quality=image_quality,
        )
    if vendor == "anthropic":
        return _call_anthropic(model, system_instruction, prompt, image, key, opener=opener, temperature=temperature)
    if vendor in LOCAL_BASE_URLS:
        target_base = base_url or LOCAL_BASE_URLS[vendor]
        return _call_openai_compat(
            vendor, target_base, model, system_instruction, prompt, image, key,
            opener=opener, temperature=temperature, max_output_tokens=max_output_tokens,
            image_max_side=image_max_side, image_quality=image_quality,
        )
    if vendor == "openai-compatible":
        target_base = base_url or os.getenv("CHIEF_COMPAT_URL") or os.getenv("OPENAI_BASE_URL") or "http://127.0.0.1:8000/v1"
        return _call_openai_compat(
            vendor, target_base, model, system_instruction, prompt, image, key,
            opener=opener, temperature=temperature, max_output_tokens=max_output_tokens,
            image_max_side=image_max_side, image_quality=image_quality,
        )
    target_base = base_url or CLOUD_BASE_URLS.get(vendor, CLOUD_BASE_URLS["deepseek"])
    return _call_openai_compat(
        vendor, target_base, model, system_instruction, prompt, image, key,
        opener=opener, temperature=temperature, max_output_tokens=max_output_tokens,
        image_max_side=image_max_side, image_quality=image_quality,
    )


def call_with_failover(
    preferred: str,
    *,
    system_instruction: str = "",
    prompt: str,
    image: Image.Image | None = None,
    on_switch: Callable[[str, str, str], None] | None = None,
    opener=None,
    fast_mode: bool = True,
    max_output_tokens: int = 1024,
    temperature: float | None = None,
    base_url: str = "",
    image_max_side: int = 1600,
    image_quality: int = 85,
) -> tuple[str, str]:
    """Call `preferred` model and fail over cleanly across compatible providers (never sending images to text-only models)."""
    chain = build_failover_chain(preferred, require_vision=image is not None)
    if not chain:
        raise VisionCapabilityError(
            "No vision-capable model is configured for screenshot analysis. Add Gemini, OpenAI, Anthropic, or Ollama VL."
        )
    last_exc: BaseException | None = None
    failed_vendors: set[str] = set()
    for idx, spec in enumerate(chain):
        vendor = normalize_spec(spec)[0]
        if vendor in failed_vendors:
            continue
        try:
            out = call_model(
                spec,
                system_instruction=system_instruction,
                prompt=prompt,
                image=image,
                opener=opener,
                fast_mode=fast_mode,
                max_output_tokens=max_output_tokens,
                temperature=temperature,
                base_url=base_url if idx == 0 else "",
                image_max_side=image_max_side,
                image_quality=image_quality,
            )
            return out, spec
        except Exception as exc:
            last_exc = exc
            if _is_vendor_auth_or_billing_error(exc):
                failed_vendors.add(vendor)
            next_spec = next((c for c in chain[idx + 1 :] if normalize_spec(c)[0] not in failed_vendors), None)
            if is_quota_or_transient_error(exc) and next_spec is not None:
                if on_switch:
                    on_switch(spec, next_spec, str(exc)[:100])
                continue
            raise
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("No model available.")


def stream_actions_with_failover(
    preferred: str,
    *,
    system_instruction: str = "",
    prompt: str,
    image: Image.Image | None = None,
    temperature: float | None = None,
    base_url: str = "",
) -> Iterator[tuple[dict[str, Any], str]]:
    """Yield parsed NDJSON action events line-by-line via SSE for DeepSeek, Gemini, and OpenAI-compatible models."""
    chain = build_failover_chain(preferred, require_vision=image is not None)
    if not chain:
        raise VisionCapabilityError("No vision-capable model is configured for streaming screen analysis.")
    last_exc: BaseException | None = None
    failed_vendors: set[str] = set()
    for idx, spec in enumerate(chain):
        vendor, model = normalize_spec(spec)
        if vendor in failed_vendors:
            continue
        emitted_any = False
        try:
            if vendor == "gemini":
                key, _ = resolve_key("gemini")
                for line in _stream_gemini_lines(model, system_instruction, prompt, image, key):
                    for ev in parse_ndjson_actions(line):
                        emitted_any = True
                        yield ev, spec
                return
            if vendor in ("deepseek", "openai", "openrouter", "ollama", "lmstudio", "vllm", "openai-compatible"):
                key, _ = resolve_key(vendor)
                target_base = (base_url if idx == 0 else "") or LOCAL_BASE_URLS.get(vendor) or CLOUD_BASE_URLS.get(vendor, CLOUD_BASE_URLS["deepseek"])
                for line in _stream_openai_compat_lines(
                    vendor, target_base, model, system_instruction, prompt, image, key,
                    temperature=temperature, max_output_tokens=512,
                ):
                    for ev in parse_ndjson_actions(line):
                        emitted_any = True
                        yield ev, spec
                return
            raw = call_model(spec, system_instruction=system_instruction, prompt=prompt, image=image, fast_mode=True, max_output_tokens=512, temperature=temperature)
            for ev in parse_ndjson_actions(raw):
                emitted_any = True
                yield ev, spec
            return
        except Exception as exc:
            last_exc = exc
            if _is_vendor_auth_or_billing_error(exc):
                failed_vendors.add(vendor)
            has_next = any(normalize_spec(c)[0] not in failed_vendors for c in chain[idx + 1 :])
            if not emitted_any and is_quota_or_transient_error(exc) and has_next:
                continue
            raise
    if last_exc is not None:
        raise last_exc


def discover_provider_models(
    vendor: str = "deepseek",
    *,
    base_url: str = "",
    api_key: str = "",
    opener=None,
    vault: Any = None,
) -> dict[str, Any]:
    """Discover available models live via `/models` API (with curated fallback if offline)."""
    v = normalize_spec(f"{vendor}:x")[0]
    curated = [get_model_capabilities(s).to_dict() for s in PROVIDER_MODELS if s.startswith(f"{v}:")]
    target_base = (base_url or LOCAL_BASE_URLS.get(v) or CLOUD_BASE_URLS.get(v, "")).rstrip("/")
    key = api_key.strip() if api_key else resolve_key(v, vault=vault)[0]

    if v in ("fake", "chatgpt") or not target_base:
        return {"ok": True, "vendor": v, "live": False, "base_url": target_base, "models": curated, "error": ""}

    if v == "gemini":
        if not key:
            return {"ok": False, "vendor": v, "live": False, "base_url": "https://generativelanguage.googleapis.com", "models": curated, "error": "API key not configured."}
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={key}"
        try:
            data = _http_get_json(url, {"Content-Type": "application/json"}, opener=opener)
            items = []
            for row in data.get("models") or []:
                mid = str(row.get("name") or "").removeprefix("models/").strip()
                if mid:
                    items.append(get_model_capabilities(f"gemini:{mid}").to_dict())
            return {"ok": True, "vendor": v, "live": True, "base_url": "https://generativelanguage.googleapis.com", "models": items or curated, "error": ""}
        except Exception as exc:
            return {"ok": False, "vendor": v, "live": False, "base_url": "https://generativelanguage.googleapis.com", "models": curated, "error": redact_secrets(str(exc), extra=(key,))}

    if v == "anthropic":
        return {"ok": bool(key), "vendor": v, "live": False, "base_url": "https://api.anthropic.com", "models": curated, "error": "" if key else "API key not configured."}

    if v in ("deepseek", "openai", "openrouter") and not key:
        return {"ok": False, "vendor": v, "live": False, "base_url": target_base, "models": curated, "error": "API key not configured."}

    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    url = normalize_openai_base_url(target_base, "models")
    try:
        data = _http_get_json(url, headers, opener=opener)
        raw_list = data.get("data") or []
        discovered: list[dict[str, Any]] = []
        for row in raw_list:
            mid = str((row.get("id") if isinstance(row, dict) else row) or "").strip()
            if mid:
                discovered.append(get_model_capabilities(f"{v}:{mid}").to_dict())
        return {
            "ok": True,
            "vendor": v,
            "live": True,
            "base_url": target_base,
            "models": discovered or curated,
            "error": "",
        }
    except Exception as exc:
        return {
            "ok": False,
            "vendor": v,
            "live": False,
            "base_url": target_base,
            "models": curated,
            "error": redact_secrets(str(exc), extra=(key,)),
        }


def test_provider_connection(
    vendor: str = "deepseek",
    *,
    base_url: str = "",
    model: str = "",
    api_key: str = "",
    opener=None,
    vault: Any = None,
) -> dict[str, Any]:
    """Validate API authentication, availability, latency, and active model capability (never leaking secrets)."""
    v = normalize_spec(f"{vendor}:x")[0]
    chosen_model = (model or ("deepseek-chat" if v == "deepseek" else get_model_capabilities(f"{v}:default").model)).strip()
    if ":" in chosen_model:
        _mv, chosen_model = normalize_spec(chosen_model)
    target_base = (base_url or LOCAL_BASE_URLS.get(v) or CLOUD_BASE_URLS.get(v, "")).rstrip("/")
    caps = get_model_capabilities(f"{v}:{chosen_model}")

    t0 = time.monotonic()
    if v == "fake":
        return {
            "ok": True,
            "vendor": v,
            "base_url": "",
            "status": "connected",
            "latency_ms": 0.1,
            "available_models": ["demo"],
            "model_available": True,
            "active_model": chosen_model,
            "active_capabilities": caps.to_dict(),
            "error": "",
        }

    typed_key = sanitize_api_key_input(api_key)
    if typed_key:
        key, key_source = typed_key, "typed input"
    else:
        key, key_source = resolve_key(v, vault=vault)
    if v in ("deepseek", "openai", "anthropic", "gemini", "openrouter") and not key:
        return {
            "ok": False,
            "vendor": v,
            "base_url": target_base,
            "status": "unconfigured",
            "latency_ms": 0.0,
            "available_models": [],
            "model_available": False,
            "active_model": chosen_model,
            "active_capabilities": caps.to_dict(),
            "error": f"No API key configured for {v}.",
        }

    disc = discover_provider_models(v, base_url=target_base, api_key=key, opener=opener, vault=vault)
    latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
    avail_ids = [m["model"] for m in disc.get("models") or []]
    ok = bool(disc.get("ok"))
    model_avail = (chosen_model in avail_ids) if (ok and avail_ids) else ok
    err = redact_secrets(str(disc.get("error") or ""), extra=(key,))
    suggested_model = ""
    is_auth_err = (not ok) and ("401" in err or "authentication" in err.lower() or "api_key_invalid" in err.lower())
    is_billing_err = (not ok) and ("402" in err or "insufficient balance" in err.lower() or "insufficient_balance" in err.lower())
    if ok and not model_avail:
        alias_map = {
            "deepseek-chat": ("deepseek-flash", "deepseek-v4-pro"),
            "deepseek-reasoner": ("deepseek-v4-pro", "deepseek-flash"),
        }
        suggested_model = next((a for a in alias_map.get(chosen_model, ()) if a in avail_ids), avail_ids[0] if avail_ids else "")
        sample = ", ".join(avail_ids[:8])
        err = (
            f"Connected, but model '{chosen_model}' was not listed by {v}. "
            f"Available models: {sample or 'none'}. "
            + (f"Select '{suggested_model}' in Active Model." if suggested_model else "Click 'Discover Models' to refresh.")
        )
    elif is_auth_err:
        err = (
            f"{err} [Key source: {key_source}. Click 'Remove API Key' to clear a stale saved key, "
            "paste a fresh valid key and click 'Save API Key', or switch API Provider to Gemini.]"
        )
    elif is_billing_err:
        err = f"{err} [Key source: {key_source}. DeepSeek API account has zero credit balance — top up or switch to Gemini.]"
    _record_telemetry(v, chosen_model, latency_ms=latency_ms, ok=ok, error=err)
    status_str = (
        "connected"
        if (ok and model_avail)
        else (
            "model_unavailable"
            if ok
            else ("auth_error" if is_auth_err else ("billing_error" if is_billing_err else "error"))
        )
    )
    return {
        "ok": ok and model_avail,
        "vendor": v,
        "base_url": disc.get("base_url") or target_base,
        "status": status_str,
        "key_source": key_source,
        "latency_ms": latency_ms,
        "available_models": avail_ids,
        "model_available": model_avail,
        "suggested_model": suggested_model,
        "active_model": chosen_model,
        "active_capabilities": caps.to_dict(),
        "error": err,
    }


def parse_ndjson_actions(text: str) -> list[dict[str, Any]]:
    """Parse one-JSON-per-line NDJSON (or embedded JSON actions) cleanly."""
    events: list[dict[str, Any]] = []
    raw = str(text or "").strip()
    raw = raw.replace("```json", "").replace("```", "").strip()
    for line in raw.splitlines():
        s = line.strip()
        if not (s.startswith("{") and s.endswith("}")):
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict) and any(k in obj for k in ("do", "say", "done")):
                events.append(obj)
        except ValueError:
            continue
    if not events and raw.startswith("{") and raw.endswith("}"):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                if obj.get("say"):
                    events.append({"say": str(obj["say"])})
                for act in obj.get("actions") or []:
                    if isinstance(act, dict) and act.get("do"):
                        events.append(act)
                if obj.get("do"):
                    events.append(obj)
                if obj.get("done") is True:
                    events.append({"done": True})
        except ValueError:
            pass
    return events


@dataclass
class DoctorReport:
    ok: bool
    checks: list[dict[str, Any]]

    def format_text(self) -> str:
        from . import CHIEF_VERSION

        lines = [f"=== Chief v{CHIEF_VERSION} Readiness Doctor ==="]
        for c in self.checks:
            badge = "OK  " if c["ok"] else "WARN"
            lines.append(f"[{badge}] {c['name']}: {c['detail']}")
        lines.append("Result: Ready — no blocking issues." if self.ok else "Result: Action needed (see WARN items above).")
        return "\n".join(lines)


def run_doctor(provider_spec: str | None = None) -> DoctorReport:
    checks: list[dict[str, Any]] = []
    checks.append({"name": "Runtime", "ok": True, "detail": f"Python {platform.python_version()} on {platform.platform()}"})
    try:
        from .vision import capture_screen

        im = capture_screen()
        checks.append({"name": "Screen Capture", "ok": True, "detail": f"Active ({im.width}x{im.height})"})
    except Exception as exc:
        checks.append({"name": "Screen Capture", "ok": False, "detail": str(exc)[:120]})
    try:
        import sounddevice as sd

        dev = sd.query_devices(kind="input")
        checks.append({"name": "Microphone", "ok": True, "detail": f"{dev['name']} (sounddevice)"})
    except Exception as exc:
        checks.append({"name": "Microphone", "ok": False, "detail": str(exc)[:120]})
    try:
        import edge_tts  # noqa: F401

        checks.append({"name": "Indian Neural Voice", "ok": True, "detail": "edge-tts ready (en-IN-PrabhatNeural / Neerja)"})
    except Exception:
        checks.append({"name": "Indian Neural Voice", "ok": False, "detail": "edge-tts not installed (using SAPI fallback)"})
    spec = provider_spec or select_best_model()
    vendor, _ = normalize_spec(spec)
    if vendor in ("fake", "ollama", "lmstudio", "vllm", "chatgpt"):
        checks.append({"name": f"Provider ({spec})", "ok": True, "detail": "Local/offline provider ready"})
    else:
        key, src = resolve_key(vendor)
        checks.append({"name": f"Provider ({spec})", "ok": bool(key), "detail": f"Key found ({src})" if key else "API key missing"})
    configured = [f"{v} ({resolve_key(v)[1]})" for v in ("deepseek", "gemini", "openai", "anthropic", "openrouter") if resolve_key(v)[0]]
    checks.append({"name": "Key Vault", "ok": True, "detail": f"Configured: {', '.join(configured) or 'none'}"})
    ok = all(c["ok"] for c in checks if c["name"] in ("Runtime", f"Provider ({spec})"))
    return DoctorReport(ok=ok, checks=checks)
