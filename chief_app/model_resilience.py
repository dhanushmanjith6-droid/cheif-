"""Retry and automatic model failover for transient Gemini API errors (503/429/404)."""

from __future__ import annotations

import time
from typing import Any, Callable, Iterable

DEFAULT_FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash",
)

DEFAULT_IMAGE_FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-nano-banana-2.1",
    "gemini-3.1-flash-image",
    "gemini-2.5-flash-image",
)

_NOT_FOUND_MARKERS: tuple[str, ...] = (
    "404",
    "not_found",
    "not found",
    "is not supported for generatecontent",
)

_TRANSIENT_MARKERS: tuple[str, ...] = (
    "503",
    "429",
    "500",
    "504",
    "unavailable",
    "resource_exhausted",
    "high demand",
    "overloaded",
    "temporarily",
    "timed out",
    "timeout",
    "deadline exceeded",
)


def is_model_not_found_error(exc: BaseException) -> bool:
    """Return True when an exception indicates the model ID is unavailable or unsupported."""
    text = str(exc).lower()
    return any(m in text for m in _NOT_FOUND_MARKERS)


def is_zero_quota_error(exc: BaseException) -> bool:
    """Return True when an error indicates 0 Free Tier quota (no point retrying)."""
    text = str(exc).lower()
    if "limit: 0" in text or "limit:0" in text:
        return True
    return "free_tier" in text and ("429" in text or "resource_exhausted" in text)


def is_transient_model_error(exc: BaseException) -> bool:
    """Return True when an exception is a temporary capacity/rate/timeout failure."""
    text = str(exc).lower()
    return any(m in text for m in _TRANSIENT_MARKERS)


def build_model_chain(
    preferred: str,
    fallbacks: Iterable[str] = DEFAULT_FALLBACK_MODELS,
) -> list[str]:
    """Return a deduplicated model list starting with `preferred`."""
    chain: list[str] = []
    seen: set[str] = set()
    for name in (preferred, *fallbacks):
        clean = str(name or "").strip()
        if clean and clean not in seen:
            seen.add(clean)
            chain.append(clean)
    return chain


def build_provider_model_chain(
    preferred: str,
    *,
    has_gemini: bool,
    has_openai: bool,
    gemini_models: Iterable[str] = DEFAULT_FALLBACK_MODELS,
    openai_models: Iterable[str] | None = None,
) -> list[str]:
    """Build a failover chain across available providers, keeping `preferred` first."""
    if openai_models is None:
        from .openai_client import DEFAULT_OPENAI_MODELS

        openai_models = DEFAULT_OPENAI_MODELS

    pref = str(preferred or "").strip()
    pref_is_openai = pref.lower().startswith("openai:")
    candidates: list[str] = []
    if pref:
        candidates.append(pref)
    if pref_is_openai:
        if has_openai:
            candidates.extend(openai_models)
        if has_gemini:
            candidates.extend(gemini_models)
    else:
        if has_gemini:
            candidates.extend(gemini_models)
        if has_openai:
            candidates.extend(openai_models)

    chain: list[str] = []
    seen: set[str] = set()
    for name in candidates:
        clean = str(name or "").strip()
        if clean and clean not in seen:
            seen.add(clean)
            chain.append(clean)
    return chain


def generate_with_fallback(
    call_fn: Callable[[str], Any],
    preferred_model: str,
    *,
    fallback_models: Iterable[str] = DEFAULT_FALLBACK_MODELS,
    retries_per_model: int = 1,
    backoff_s: float = 0.8,
    abort_event: Any = None,
    on_switch: Callable[[str, str, str], None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[Any, str]:
    """Invoke `call_fn(model_name)` with retry and automatic failover across models.

    Returns `(result, used_model)`. Non-transient errors (e.g. 401/403 auth errors)
    are raised immediately.
    """
    chain = build_model_chain(preferred_model, fallback_models)
    if not chain:
        raise ValueError("At least one model name is required.")

    attempts_limit = max(1, int(retries_per_model) + 1)
    last_exc: BaseException | None = None

    for idx, model in enumerate(chain):
        next_model = chain[idx + 1] if idx + 1 < len(chain) else None
        for attempt in range(attempts_limit):
            if abort_event is not None and abort_event.is_set():
                raise RuntimeError("Aborted by user.")
            try:
                return call_fn(model), model
            except BaseException as exc:
                last_exc = exc
                if is_model_not_found_error(exc):
                    if next_model and on_switch is not None:
                        on_switch(model, next_model, "model unavailable (404)")
                    break
                if is_zero_quota_error(exc):
                    if next_model and on_switch is not None:
                        on_switch(model, next_model, "zero Free Tier quota (429)")
                    break
                if is_transient_model_error(exc):
                    if attempt + 1 < attempts_limit:
                        if abort_event is not None and abort_event.is_set():
                            raise RuntimeError("Aborted by user.")
                        sleep_fn(backoff_s * (attempt + 1))
                        continue
                    if next_model and on_switch is not None:
                        on_switch(model, next_model, "high demand / temporary error")
                    break
                # Non-transient error (e.g. invalid API key 401/403): fail immediately.
                raise

    tried = ", ".join(chain)
    msg = f"All models failed ({tried}): {last_exc}"
    raise RuntimeError(msg) from last_exc
