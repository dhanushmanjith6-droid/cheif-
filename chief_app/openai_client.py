"""Thin stdlib HTTP client for OpenAI Chat Completions JSON + vision calls.

Reads API keys only from environment variables (or Windows HKCU\\Environment
when a running process hasn't reloaded user env vars). Never logs or writes key values.
"""

from __future__ import annotations

import base64
import io
import json
import os
import urllib.error
import urllib.request
from typing import Any

from PIL import Image

from freefall.redact import redact

DEFAULT_OPENAI_MODELS: tuple[str, ...] = (
    "openai:gpt-4.1-mini",
    "openai:gpt-4o-mini",
    "openai:gpt-4.1",
    "openai:gpt-4o",
)


def get_env_key(name: str) -> str:
    """Read an API key from process env, falling back to Windows HKCU\\Environment."""
    val = os.environ.get(name, "").strip()
    if val:
        return val
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
                reg_val, _reg_type = winreg.QueryValueEx(key, name)
                if isinstance(reg_val, str):
                    return reg_val.strip()
        except OSError:
            return ""
    return ""


def is_openai_model(model_name: str) -> bool:
    """Return True when `model_name` selects an OpenAI model (`openai:...`)."""
    return str(model_name or "").strip().lower().startswith("openai:")


def strip_openai_prefix(model_name: str) -> str:
    """Strip leading `openai:` prefix (case-insensitive)."""
    raw = str(model_name or "").strip()
    if raw.lower().startswith("openai:"):
        return raw[len("openai:") :].strip()
    return raw


def build_openai_payload(
    model: str,
    system_instruction: str,
    prompt: str,
    image: Image.Image | None = None,
    jpeg_quality: int = 75,
) -> dict[str, Any]:
    """Build a standard `/chat/completions` JSON payload with optional JPEG vision input."""
    model_id = strip_openai_prefix(model)
    user_content: str | list[dict[str, Any]]
    if image is None:
        user_content = prompt
    else:
        buf = io.BytesIO()
        image.convert("RGB").save(buf, format="JPEG", quality=int(jpeg_quality))
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        user_content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
        ]
    return {
        "model": model_id,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": user_content},
        ],
    }


def call_openai_json(
    model_name: str,
    *,
    system_instruction: str,
    prompt: str,
    image: Image.Image | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    timeout_s: float = 45.0,
    opener=None,
) -> str:
    """Call an OpenAI-compatible `/chat/completions` endpoint and return the JSON content string."""
    key = (api_key if api_key is not None else get_env_key("OPENAI_API_KEY")).strip()
    if not key:
        raise ValueError("OPENAI_API_KEY is not set.")

    root = (base_url or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    url = f"{root}/chat/completions"
    payload = build_openai_payload(model_name, system_instruction, prompt, image=image)
    body = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
    )
    open_fn = opener if opener is not None else urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout_s) as resp:
            raw_bytes = resp.read()
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        detail = redact(err_body or str(exc.reason), extra=(key,))
        raise RuntimeError(f"{exc.code} {detail}") from exc
    except Exception as exc:
        raise RuntimeError(redact(str(exc), extra=(key,))) from exc

    try:
        data = json.loads(raw_bytes.decode("utf-8"))
        content = data["choices"][0]["message"]["content"]
        if isinstance(content, list):
            parts = [str(p.get("text", "")) for p in content if isinstance(p, dict)]
            return "".join(parts)
        return str(content)
    except Exception as exc:
        raise RuntimeError(f"Unexpected OpenAI response format: {redact(str(exc), extra=(key,))}") from exc
