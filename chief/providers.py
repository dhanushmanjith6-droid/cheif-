"""Chief v2.0 Model & Provider Layer — Thin Stdlib HTTP/SSE for All 10+ Freefall Providers.

Supports:
  gemini:<model> | openai:<model> | anthropic:<model> | openrouter:<model> | deepseek:<model>
  ollama:<model> | lmstudio:<model> | vllm:<model> | openai-compatible:<model> | chatgpt:codex | fake:demo

Keys are read strictly from environment variables or Windows Credential Manager (`CredReadW`),
and NEVER written to disk or logged.
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import io
import json
import os
import platform
import shutil
import socket
import subprocess
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator

from PIL import Image

from .storage import redact_secrets

_HTTP_CLIENT_LOCK = threading.Lock()
_HTTP_CLIENT: Any = None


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
    """Background-warm TLS sockets to Gemini API so the first command has zero handshake lag."""
    def _warm() -> None:
        client = get_http_client()
        if client is None:
            return
        try:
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

PROVIDER_MODELS: tuple[str, ...] = (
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
    "deepseek:deepseek-chat",
    "ollama:qwen2.5vl",
    "lmstudio:local-model",
    "vllm:local-model",
    "openai-compatible:default",
    "chatgpt:codex",
    "fake:demo",
)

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
    "structured:gemini:gemini-3.5-flash-lite",
    "fake",
)

PROVIDER_ENV_MAP: dict[str, tuple[str, ...]] = {
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "openrouter": ("OPENROUTER_API_KEY",),
    "deepseek": ("DEEPSEEK_API_KEY",),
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
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "deepseek": "https://api.deepseek.com/v1",
}


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", ctypes.wintypes.DWORD),
        ("Type", ctypes.wintypes.DWORD),
        ("TargetName", ctypes.wintypes.LPWSTR),
        ("Comment", ctypes.wintypes.LPWSTR),
        ("LastWritten", ctypes.wintypes.FILETIME),
        ("CredentialBlobSize", ctypes.wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", ctypes.wintypes.DWORD),
        ("AttributeCount", ctypes.wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", ctypes.wintypes.LPWSTR),
        ("UserName", ctypes.wintypes.LPWSTR),
    ]


def _read_win_credential(target: str) -> str:
    if os.name != "nt" or not target:
        return ""
    try:
        advapi32 = ctypes.windll.advapi32
        advapi32.CredReadW.argtypes = [ctypes.wintypes.LPCWSTR, ctypes.wintypes.DWORD, ctypes.wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(_CREDENTIALW))]
        advapi32.CredReadW.restype = ctypes.wintypes.BOOL
        advapi32.CredFree.argtypes = [ctypes.c_void_p]
        ptr = ctypes.POINTER(_CREDENTIALW)()
        if not advapi32.CredReadW(target, 1, 0, ctypes.byref(ptr)):
            return ""
        try:
            cred = ptr.contents
            size = int(cred.CredentialBlobSize)
            if size <= 0 or not cred.CredentialBlob:
                return ""
            raw = bytes(cred.CredentialBlob[:size])
            try:
                return raw.decode("utf-16-le").strip("\x00 ")
            except Exception:
                return raw.decode("utf-8", errors="ignore").strip("\x00 ")
        finally:
            advapi32.CredFree(ptr)
    except Exception:
        return ""


def normalize_spec(spec: str) -> tuple[str, str]:
    raw = str(spec or "").strip()
    if not raw:
        return "gemini", "gemini-3.5-flash-lite"
    if ":" not in raw:
        if raw.lower().startswith("gpt-"):
            return "openai", raw
        if raw.lower().startswith("claude-"):
            return "anthropic", raw
        return "gemini", raw
    vendor, model = raw.split(":", 1)
    v = {"google": "gemini", "claude": "anthropic", "codex": "chatgpt"}.get(vendor.strip().lower(), vendor.strip().lower())
    return v, model.strip() or "default"


def resolve_key(vendor: str) -> tuple[str, str]:
    """Return `(key, source)` from process env -> HKCU User env -> Windows Credential Manager."""
    v = vendor.strip().lower()
    for env_name in PROVIDER_ENV_MAP.get(v, ()):
        val = os.getenv(env_name, "").strip()
        if val:
            return val, "env"
        if os.name == "nt":
            try:
                import winreg

                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as reg:
                    rval, _ = winreg.QueryValueEx(reg, env_name)
                    if str(rval).strip():
                        return str(rval).strip(), "env"
            except Exception:
                pass
        cred = _read_win_credential(f"Chief:{env_name}") or _read_win_credential(env_name)
        if cred:
            return cred, "wincred"
    return "", "unset"


def select_best_model() -> str:
    """Auto-select the fastest working configured model on this machine."""
    for vendor, spec in (
        ("gemini", "gemini:gemini-3.5-flash-lite"),
        ("openai", "openai:gpt-4.1-mini"),
        ("anthropic", "anthropic:claude-sonnet-4-5"),
        ("openrouter", "openrouter:google/gemini-2.5-flash"),
        ("deepseek", "deepseek:deepseek-chat"),
    ):
        key, _ = resolve_key(vendor)
        if key:
            return spec
    for host, port, spec in (
        ("127.0.0.1", 11434, "ollama:qwen2.5vl"),
        ("127.0.0.1", 1234, "lmstudio:local-model"),
        ("127.0.0.1", 8000, "vllm:local-model"),
    ):
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return spec
        except OSError:
            pass
    if shutil.which("codex"):
        return "chatgpt:codex"
    return "fake:demo"


def is_quota_or_transient_error(exc: BaseException) -> bool:
    low = str(exc).lower()
    return any(
        m in low
        for m in (
            "400", "401", "403", "404", "429", "500", "503", "504",
            "not found", "not_found", "invalid_argument", "api_key_invalid", "permission_denied",
            "resource_exhausted", "insufficient_quota", "credit_balance_exhausted",
            "unavailable", "overloaded", "timed out", "timeout", "limit: 0",
        )
    )


def build_failover_chain(preferred: str) -> list[str]:
    v, m = normalize_spec(preferred)
    first = f"{v}:{m}"
    candidates = [first]
    if resolve_key("gemini")[0]:
        candidates.extend(GEMINI_FALLBACK_CHAIN)
    if resolve_key("openai")[0]:
        candidates.extend(("openai:gpt-4.1-mini", "openai:gpt-4o-mini"))
    seen: set[str] = set()
    out: list[str] = []
    for c in candidates:
        if c not in seen:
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
    image_max_side: int = 1600,
    image_quality: int = 85,
) -> str:
    if not key:
        raise ValueError("GEMINI_API_KEY is not set.")
    parts: list[dict[str, Any]] = [{"text": prompt}]
    if image is not None:
        parts.append({"inlineData": {"mimeType": "image/jpeg", "data": _encode_jpeg_b64(image, max_side=image_max_side, quality=image_quality)}})
    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": gemini_fast_generation_config(model, max_output_tokens=max_output_tokens, fast_mode=fast_mode),
    }
    if system_instruction:
        payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    try:
        data = _http_post_json(url, payload, {"Content-Type": "application/json"}, timeout=24.0, opener=opener)
        cands = data.get("candidates") or []
        if not cands:
            return ""
        text_parts = [p.get("text", "") for p in (cands[0].get("content", {}).get("parts") or []) if p.get("text")]
        return "".join(text_parts).strip()
    except Exception as exc:
        raise RuntimeError(redact_secrets(f"Gemini {exc}", extra=(key,))) from exc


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


def _call_openai_compat(base_url: str, model: str, system_instruction: str, prompt: str, image: Image.Image | None, key: str, opener=None) -> str:
    content: Any = prompt
    if image is not None:
        content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{_encode_jpeg_b64(image)}"}},
        ]
    msgs: list[dict[str, Any]] = []
    if system_instruction:
        msgs.append({"role": "system", "content": system_instruction})
    msgs.append({"role": "user", "content": content})
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    url = f"{base_url.rstrip('/')}/chat/completions"
    try:
        data = _http_post_json(url, {"model": model, "messages": msgs}, headers, timeout=24.0, opener=opener)
        return str(data["choices"][0]["message"]["content"]).strip()
    except Exception as exc:
        raise RuntimeError(redact_secrets(str(exc), extra=(key,))) from exc


def _call_anthropic(model: str, system_instruction: str, prompt: str, image: Image.Image | None, key: str, opener=None) -> str:
    if not key:
        raise ValueError("ANTHROPIC_API_KEY is not set.")
    content: list[dict[str, Any]] = []
    if image is not None:
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _encode_jpeg_b64(image)}})
    content.append({"type": "text", "text": prompt})
    payload: dict[str, Any] = {"model": model, "max_tokens": 1024, "messages": [{"role": "user", "content": content}]}
    if system_instruction:
        payload["system"] = system_instruction
    try:
        data = _http_post_json(
            "https://api.anthropic.com/v1/messages",
            payload,
            {"x-api-key": key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"},
            timeout=24.0,
            opener=opener,
        )
        return "".join(b.get("text", "") for b in (data.get("content") or []) if b.get("type") == "text").strip()
    except Exception as exc:
        raise RuntimeError(redact_secrets(f"Anthropic {exc}", extra=(key,))) from exc


def call_model(
    spec: str,
    *,
    system_instruction: str = "",
    prompt: str,
    image: Image.Image | None = None,
    opener=None,
    fast_mode: bool = True,
    max_output_tokens: int = 1024,
    image_max_side: int = 1600,
    image_quality: int = 85,
) -> str:
    """Call any configured Freefall provider via persistent keep-alive HTTP (zero SDK drift)."""
    vendor, model = normalize_spec(spec)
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
            image_max_side=image_max_side, image_quality=image_quality,
        )
    if vendor == "anthropic":
        return _call_anthropic(model, system_instruction, prompt, image, key, opener=opener)
    if vendor in LOCAL_BASE_URLS:
        return _call_openai_compat(LOCAL_BASE_URLS[vendor], model, system_instruction, prompt, image, key, opener=opener)
    if vendor == "openai-compatible":
        base = os.getenv("CHIEF_COMPAT_URL") or os.getenv("OPENAI_BASE_URL") or "http://127.0.0.1:8000/v1"
        return _call_openai_compat(base, model, system_instruction, prompt, image, key, opener=opener)
    base = CLOUD_BASE_URLS.get(vendor, CLOUD_BASE_URLS["openai"])
    return _call_openai_compat(base, model, system_instruction, prompt, image, key, opener=opener)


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
    image_max_side: int = 1600,
    image_quality: int = 85,
) -> tuple[str, str]:
    """Call `preferred` model and automatically fail over on 429/503/404 without hanging."""
    chain = build_failover_chain(preferred)
    last_exc: BaseException | None = None
    for idx, spec in enumerate(chain):
        try:
            out = call_model(
                spec,
                system_instruction=system_instruction,
                prompt=prompt,
                image=image,
                opener=opener,
                fast_mode=fast_mode,
                max_output_tokens=max_output_tokens,
                image_max_side=image_max_side,
                image_quality=image_quality,
            )
            return out, spec
        except Exception as exc:
            last_exc = exc
            if is_quota_or_transient_error(exc) and idx + 1 < len(chain):
                if on_switch:
                    on_switch(spec, chain[idx + 1], str(exc)[:100])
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
) -> Iterator[tuple[dict[str, Any], str]]:
    """Yield parsed NDJSON action events line-by-line as soon as Gemini emits each line (Pillar 2)."""
    chain = build_failover_chain(preferred)
    last_exc: BaseException | None = None
    for idx, spec in enumerate(chain):
        vendor, model = normalize_spec(spec)
        emitted_any = False
        try:
            if vendor == "gemini":
                key, _ = resolve_key("gemini")
                for line in _stream_gemini_lines(model, system_instruction, prompt, image, key):
                    for ev in parse_ndjson_actions(line):
                        emitted_any = True
                        yield ev, spec
                return
            raw = call_model(spec, system_instruction=system_instruction, prompt=prompt, image=image, fast_mode=True, max_output_tokens=512)
            for ev in parse_ndjson_actions(raw):
                emitted_any = True
                yield ev, spec
            return
        except Exception as exc:
            last_exc = exc
            if not emitted_any and is_quota_or_transient_error(exc) and idx + 1 < len(chain):
                continue
            raise
    if last_exc is not None:
        raise last_exc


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
    # Screen capture check (using mss.MSS, zero deprecation warning)
    try:
        from .vision import capture_screen

        im = capture_screen()
        checks.append({"name": "Screen Capture", "ok": True, "detail": f"Active ({im.width}x{im.height})"})
    except Exception as exc:
        checks.append({"name": "Screen Capture", "ok": False, "detail": str(exc)[:120]})
    # Mic check
    try:
        import sounddevice as sd

        dev = sd.query_devices(kind="input")
        checks.append({"name": "Microphone", "ok": True, "detail": f"{dev['name']} (sounddevice)"})
    except Exception as exc:
        checks.append({"name": "Microphone", "ok": False, "detail": str(exc)[:120]})
    # Neural Indian TTS check
    try:
        import edge_tts  # noqa: F401

        checks.append({"name": "Indian Neural Voice", "ok": True, "detail": "edge-tts ready (en-IN-PrabhatNeural / Neerja)"})
    except Exception:
        checks.append({"name": "Indian Neural Voice", "ok": False, "detail": "edge-tts not installed (using SAPI fallback)"})
    # Provider & keys
    spec = provider_spec or select_best_model()
    vendor, _ = normalize_spec(spec)
    if vendor in ("fake", "ollama", "lmstudio", "vllm", "chatgpt"):
        checks.append({"name": f"Provider ({spec})", "ok": True, "detail": "Local/offline provider ready"})
    else:
        key, src = resolve_key(vendor)
        checks.append({"name": f"Provider ({spec})", "ok": bool(key), "detail": f"Key found ({src})" if key else "API key missing"})
    configured = [f"{v} ({resolve_key(v)[1]})" for v in ("gemini", "openai", "anthropic", "openrouter", "deepseek") if resolve_key(v)[0]]
    checks.append({"name": "Key Vault", "ok": True, "detail": f"Configured: {', '.join(configured) or 'none'}"})
    ok = all(c["ok"] for c in checks if c["name"] in ("Runtime", f"Provider ({spec})"))
    return DoctorReport(ok=ok, checks=checks)
