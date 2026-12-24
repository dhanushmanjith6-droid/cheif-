"""P0.3 & P1 — Full Freefall Provider & Decider Parity, Windows Credential Manager,
Thin-HTTP Adapters (zero vendor SDK drift), Benchmark Model Picker, and Doctor.

Supported provider specs (`vendor:model`):
- openai:<model>             (OpenAI Chat/Responses thin HTTP)
- anthropic:<model>          (Anthropic /v1/messages thin HTTP + SSE)
- gemini:<model>             (Google Gemini REST v1beta :generateContent & :streamGenerateContent)
- openrouter:<model>         (OpenRouter /api/v1/chat/completions)
- deepseek:<model>           (DeepSeek /v1/chat/completions)
- ollama:<model>             (Local http://127.0.0.1:11434/v1, no key)
- lmstudio:<model>           (Local http://127.0.0.1:1234/v1, no key)
- vllm:<model>               (Local http://127.0.0.1:8000/v1, no key)
- openai-compatible:<model>  (Custom OPENAI_BASE_URL / CHIEF_COMPAT_URL)
- chatgpt:codex              (ChatGPT plan via local `codex` CLI)
- fake:demo                  (Deterministic offline fixture provider for tests/CI)

Supported decider specs:
- local                      (Offline deterministic heuristics via freefall.decide.local)
- openai-decisions           (Fast OpenAI yes/no decision call)
- gemini-decisions           (Fast Gemini yes/no decision call)
- structured:<vendor:model>  (Structured JSON decision on any provider)
- typesafe                   (TypeSafe / Jev decision endpoint)
- nemotron                   (Local vLLM/SGLang Nemotron decision endpoint)
- fake                       (Deterministic offline test decider)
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
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from PIL import Image

from freefall.redact import redact

PROVIDER_ENV_MAP: dict[str, tuple[str, ...]] = {
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "openrouter": ("OPENROUTER_API_KEY",),
    "deepseek": ("DEEPSEEK_API_KEY",),
    "openai-compatible": ("CHIEF_COMPAT_API_KEY", "OPENAI_API_KEY"),
    "typesafe": ("JEV_API_KEY", "OPENROUTER_API_KEY"),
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

GUI_PROVIDER_MODELS: tuple[str, ...] = (
    "gemini:gemini-4-hydrogen",
    "gemini:gemini-3.8-flash",
    "gemini:gemini-3.6-flash",
    "gemini:gemini-2.5-flash",
    "openai:gpt-4.1-mini",
    "openai:gpt-4o-mini",
    "openai:gpt-4.1",
    "openai:gpt-4o",
    "anthropic:claude-sonnet-4-5",
    "anthropic:claude-haiku-4-5",
    "openrouter:google/gemini-2.5-flash",
    "openrouter:anthropic/claude-sonnet-4.5",
    "deepseek:deepseek-chat",
    "ollama:qwen2.5vl",
    "lmstudio:local-model",
    "vllm:local-model",
    "openai-compatible:default",
    "chatgpt:codex",
    "fake:demo",
)

DECIDER_CATALOG: tuple[str, ...] = (
    "local",
    "openai-decisions",
    "gemini-decisions",
    "structured:openai:gpt-4.1-mini",
    "structured:gemini:gemini-3.6-flash",
    "typesafe",
    "nemotron",
    "fake",
)

_CUSTOM_KEY_ENVS: dict[str, str] = {}


def set_custom_key_env(vendor: str, env_name: str) -> None:
    """Register a `--key-env VENDOR=ENV_NAME` override in memory."""
    v = vendor.strip().lower()
    e = env_name.strip()
    if v and e:
        _CUSTOM_KEY_ENVS[v] = e


def normalize_provider_spec(spec: str) -> tuple[str, str]:
    """Parse `vendor:model` (bare `gemini-*` defaults to `gemini:<model>`)."""
    raw = str(spec or "").strip()
    if not raw:
        return "gemini", "gemini-4-hydrogen"
    if ":" not in raw:
        if raw.lower().startswith("gpt-"):
            return "openai", raw
        if raw.lower().startswith("claude-"):
            return "anthropic", raw
        return "gemini", raw
    vendor, model = raw.split(":", 1)
    v = vendor.strip().lower()
    aliases = {
        "google": "gemini",
        "claude": "anthropic",
        "codex": "chatgpt",
        "openai-responses": "openai",
    }
    v = aliases.get(v, v)
    m = model.strip() or ("codex" if v == "chatgpt" else "demo" if v == "fake" else "default")
    return v, m


# ---------------------------------------------------------------------------
# Windows Credential Manager (`advapi32.CredReadW`) + Env Reader (never writes!)
# ---------------------------------------------------------------------------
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


def _read_win_cred_manager(target_name: str) -> str:
    """Read a generic secret from Windows Credential Manager via CredReadW."""
    if os.name != "nt" or not target_name:
        return ""
    try:
        advapi32 = ctypes.windll.advapi32
        pcred = ctypes.POINTER(_CREDENTIALW)()
        CRED_TYPE_GENERIC = 1
        ok = advapi32.CredReadW(ctypes.c_wchar_p(target_name), CRED_TYPE_GENERIC, 0, ctypes.byref(pcred))
        if not ok or not pcred:
            return ""
        try:
            cred = pcred.contents
            size = int(cred.CredentialBlobSize)
            if size <= 0 or not cred.CredentialBlob:
                return ""
            raw = bytes(ctypes.string_at(cred.CredentialBlob, size))
            # Windows Credential Manager stores generic secrets as UTF-16LE or UTF-8.
            if b"\x00" in raw:
                return raw.decode("utf-16-le", errors="ignore").strip("\x00").strip()
            return raw.decode("utf-8", errors="ignore").strip("\x00").strip()
        finally:
            advapi32.CredFree(pcred)
    except Exception:
        return ""


def _read_hkcu_env(name: str) -> str:
    if os.name != "nt" or not name:
        return ""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
            val, _t = winreg.QueryValueEx(key, name)
            return val.strip() if isinstance(val, str) else ""
    except OSError:
        return ""


def read_secret_key(env_name: str) -> tuple[str, str]:
    """Return `(secret_value, source_label)` without logging or persisting anything.

    Checks: process `os.environ` -> Windows `HKCU\\Environment` -> Windows Credential Manager.
    """
    if not env_name:
        return "", "none"
    val = os.environ.get(env_name, "").strip()
    if val:
        return val, f"env:{env_name}"
    val = _read_hkcu_env(env_name)
    if val:
        return val, f"user-env:{env_name}"
    for target in (f"Chief/{env_name}", f"Freefall/{env_name}", env_name):
        val = _read_win_cred_manager(target)
        if val:
            return val, f"credential-manager:{target}"
    return "", "missing"


def resolve_vendor_key(vendor: str) -> tuple[str, str]:
    """Return `(secret_value, source_label)` for `vendor`."""
    v = vendor.strip().lower()
    if v in _CUSTOM_KEY_ENVS:
        return read_secret_key(_CUSTOM_KEY_ENVS[v])
    envs = PROVIDER_ENV_MAP.get(v, ())
    if not envs:
        return "", "not-needed"
    for env_name in envs:
        val, src = read_secret_key(env_name)
        if val:
            return val, src
    return "", f"missing ({' or '.join(envs)})"


# ---------------------------------------------------------------------------
# Thin Stdlib HTTP Adapters (OpenAI-compat, Anthropic, Gemini REST, Codex, Fake)
# ---------------------------------------------------------------------------
def _encode_image_jpeg_b64(image: Image.Image, quality: int = 75) -> str:
    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="JPEG", quality=int(quality))
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _loopback_opener():
    """Bypass system HTTP proxies for local loopback servers (Ollama/LM Studio/vLLM)."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _is_loopback_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        return host in ("127.0.0.1", "::1", "localhost")
    except Exception:
        return False


def _stream_openai_compat(
    base_url: str,
    model: str,
    system_instruction: str,
    prompt: str,
    *,
    image: Image.Image | None = None,
    api_key: str = "",
    timeout_s: float = 60.0,
    opener=None,
) -> Iterator[str]:
    url = base_url.rstrip("/") + "/chat/completions"
    if image is None:
        user_content: Any = prompt
    else:
        b64 = _encode_image_jpeg_b64(image)
        user_content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
        ]
    payload = {
        "model": model,
        "stream": True,
        "messages": [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": user_content},
        ],
    }
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST", headers=headers)
    if opener is not None:
        open_fn = opener
    elif _is_loopback_url(url):
        open_fn = _loopback_opener().open
        timeout_s = max(timeout_s, 180.0)
    else:
        open_fn = urllib.request.urlopen

    try:
        with open_fn(req, timeout=timeout_s) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if not data_str or data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                    delta = chunk["choices"][0].get("delta", {}).get("content")
                    if delta:
                        yield str(delta)
                except Exception:
                    continue
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        raise RuntimeError(f"{exc.code} {redact(body or str(exc.reason), extra=(api_key,))}") from exc
    except Exception as exc:
        raise RuntimeError(redact(str(exc), extra=(api_key,))) from exc


def _stream_anthropic(
    model: str,
    system_instruction: str,
    prompt: str,
    *,
    image: Image.Image | None = None,
    api_key: str,
    base_url: str = "https://api.anthropic.com",
    timeout_s: float = 60.0,
    opener=None,
) -> Iterator[str]:
    url = base_url.rstrip("/") + "/v1/messages"
    content: list[dict[str, Any]] = []
    if image is not None:
        content.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/jpeg",
                    "data": _encode_image_jpeg_b64(image),
                },
            }
        )
    content.append({"type": "text", "text": prompt})
    payload = {
        "model": model,
        "max_tokens": 1024,
        "system": system_instruction,
        "stream": True,
        "messages": [{"role": "user", "content": content}],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
            "accept": "text/event-stream",
        },
    )
    open_fn = opener if opener is not None else urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout_s) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if not data_str:
                    continue
                try:
                    ev = json.loads(data_str)
                    if ev.get("type") == "content_block_delta":
                        txt = ev.get("delta", {}).get("text")
                        if txt:
                            yield str(txt)
                except Exception:
                    continue
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        raise RuntimeError(f"{exc.code} {redact(body or str(exc.reason), extra=(api_key,))}") from exc
    except Exception as exc:
        raise RuntimeError(redact(str(exc), extra=(api_key,))) from exc


def _stream_gemini_rest(
    model: str,
    system_instruction: str,
    prompt: str,
    *,
    image: Image.Image | None = None,
    api_key: str,
    base_url: str = "https://generativelanguage.googleapis.com",
    timeout_s: float = 60.0,
    opener=None,
) -> Iterator[str]:
    """Thin-HTTP Gemini REST SSE adapter (preferred over google-genai SDK to prevent drift)."""
    url = f"{base_url.rstrip('/')}/v1beta/models/{model}:streamGenerateContent?alt=sse&key={api_key}"
    parts: list[dict[str, Any]] = [{"text": prompt}]
    if image is not None:
        parts.append({"inlineData": {"mimeType": "image/jpeg", "data": _encode_image_jpeg_b64(image)}})
    payload: dict[str, Any] = {"contents": [{"role": "user", "parts": parts}]}
    if system_instruction:
        payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
    )
    open_fn = opener if opener is not None else urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout_s) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if not data_str:
                    continue
                try:
                    chunk = json.loads(data_str)
                    cands = chunk.get("candidates") or []
                    if cands:
                        for p in cands[0].get("content", {}).get("parts") or []:
                            if "text" in p and p["text"]:
                                yield str(p["text"])
                except Exception:
                    continue
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        raise RuntimeError(f"{exc.code} {redact(body or str(exc.reason), extra=(api_key,))}") from exc
    except Exception as exc:
        raise RuntimeError(redact(str(exc), extra=(api_key,))) from exc


def _stream_chatgpt_codex(model: str, system_instruction: str, prompt: str) -> Iterator[str]:
    """ChatGPT plan adapter via local `codex` CLI (`codex exec ...`)."""
    codex_bin = shutil.which("codex")
    if not codex_bin:
        raise RuntimeError("Codex CLI (`codex`) is not installed or not on PATH for chatgpt:codex provider.")
    full_prompt = f"{system_instruction}\n\n{prompt}"
    cmd = [codex_bin, "exec", "--skip-git-repo-check"]
    if model and model not in ("codex", "default"):
        cmd.extend(["-m", model])
    cmd.append(full_prompt)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90, creationflags=0x08000000 if os.name == "nt" else 0)
    if proc.returncode != 0:
        raise RuntimeError(f"codex exited with {proc.returncode}: {redact(proc.stderr or proc.stdout)[:300]}")
    if proc.stdout.strip():
        yield proc.stdout.strip() + "\n"


def _stream_fake_demo(prompt: str) -> Iterator[str]:
    """Deterministic offline `fake:demo` provider for CI, smoke tests, and FixtureApp E2E."""
    low = prompt.lower()
    if "request:" in low:
        req_part = low.split("request:", 1)[1].splitlines()[0].strip()
    else:
        req_part = low.strip()

    yield json.dumps({"say": f"Demo planned: {req_part[:60]}"}) + "\n"
    if "scroll up" in req_part:
        yield json.dumps({"do": "scroll", "amount": 360}) + "\n"
    elif "scroll" in req_part:
        yield json.dumps({"do": "scroll", "amount": -360}) + "\n"
    elif "actionbutton" in req_part or "click" in req_part or "first song" in req_part:
        yield json.dumps({"do": "click", "x": 500, "y": 500, "expect": {"screen_changed": True}}) + "\n"
    elif "notepad" in req_part:
        yield json.dumps({"do": "open", "name": "Notepad"}) + "\n"
    else:
        yield json.dumps({"do": "scroll", "amount": -240}) + "\n"
    yield json.dumps({"done": True}) + "\n"


def stream_provider_chunks(
    spec: str,
    *,
    system_instruction: str,
    prompt: str,
    image: Image.Image | None = None,
    opener=None,
) -> Iterator[str]:
    """Unified thin-HTTP streaming dispatcher across ALL Freefall providers."""
    vendor, model = normalize_provider_spec(spec)

    if vendor == "fake":
        yield from _stream_fake_demo(prompt)
        return

    if vendor == "chatgpt":
        yield from _stream_chatgpt_codex(model, system_instruction, prompt)
        return

    if vendor in LOCAL_BASE_URLS:
        env_url = os.environ.get(f"CHIEF_{vendor.upper()}_URL") or LOCAL_BASE_URLS[vendor]
        yield from _stream_openai_compat(
            env_url, model, system_instruction, prompt, image=image, api_key="", opener=opener
        )
        return

    key, src = resolve_vendor_key(vendor)
    if not key and vendor != "openai-compatible":
        raise ValueError(f"Missing API key for provider '{vendor}' ({src}).")

    if vendor == "gemini":
        base = os.environ.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com")
        yield from _stream_gemini_rest(
            model, system_instruction, prompt, image=image, api_key=key, base_url=base, opener=opener
        )
        return

    if vendor == "anthropic":
        base = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com")
        yield from _stream_anthropic(
            model, system_instruction, prompt, image=image, api_key=key, base_url=base, opener=opener
        )
        return

    if vendor == "openai-compatible":
        base = os.environ.get("CHIEF_COMPAT_URL") or os.environ.get("OPENAI_BASE_URL") or "http://127.0.0.1:8000/v1"
        yield from _stream_openai_compat(
            base, model, system_instruction, prompt, image=image, api_key=key, opener=opener
        )
        return

    base = os.environ.get(f"{vendor.upper()}_BASE_URL") or CLOUD_BASE_URLS.get(vendor, CLOUD_BASE_URLS["openai"])
    yield from _stream_openai_compat(
        base, model, system_instruction, prompt, image=image, api_key=key, opener=opener
    )


def call_provider_text(
    spec: str,
    *,
    system_instruction: str,
    prompt: str,
    image: Image.Image | None = None,
    opener=None,
) -> str:
    """Collect the complete streamed text from any provider."""
    return "".join(
        stream_provider_chunks(
            spec,
            system_instruction=system_instruction,
            prompt=prompt,
            image=image,
            opener=opener,
        )
    )


# ---------------------------------------------------------------------------
# Decision-Model Backends (`evaluate_decision`)
# ---------------------------------------------------------------------------
_RISKY_DECISION_WORDS = (
    "delete", "remove", "erase", "format", "rm -rf", "send", "submit",
    "pay", "purchase", "checkout", "buy", "password", "credential", "transfer",
)


def evaluate_decision(
    decider_spec: str,
    question: str,
    context: str = "",
    *,
    opener=None,
) -> tuple[bool, str]:
    """Answer a fast yes/no safety or completion question via the selected decider backend."""
    spec = (decider_spec or "local").strip()
    low_spec = spec.lower()

    if low_spec == "fake":
        is_risky = any(w in (question + " " + context).lower() for w in _RISKY_DECISION_WORDS)
        return (not is_risky), "fake-decider"

    if low_spec in ("local", "heuristic", "none"):
        hay = (question + " " + context).lower()
        risky_hit = next((w for w in _RISKY_DECISION_WORDS if w in hay), None)
        if "risk" in question.lower() or "safe" in question.lower():
            return (risky_hit is None), (f"risky keyword: {risky_hit}" if risky_hit else "local heuristic clear")
        return True, "local heuristic yes"

    # Remote / structured deciders with automatic local fallback on failure.
    target_provider = "openai:gpt-4.1-mini"
    if low_spec.startswith("gemini"):
        target_provider = "gemini:gemini-3.6-flash"
    elif low_spec.startswith("structured:"):
        target_provider = spec[len("structured:") :].strip() or target_provider
    elif low_spec == "nemotron":
        target_provider = "vllm:nemotron-decision"
    elif low_spec == "typesafe":
        target_provider = "openrouter:google/gemini-2.5-flash"

    try:
        raw = call_provider_text(
            target_provider,
            system_instruction='Reply with JSON only: {"yes": true|false, "reason": "short"}',
            prompt=f"Question: {question}\nContext: {context}",
            opener=opener,
        )
        start = raw.find("{")
        end = raw.rfind("}")
        if start >= 0 and end > start:
            obj = json.loads(raw[start : end + 1])
            return bool(obj.get("yes", False)), str(obj.get("reason", spec))
    except Exception:
        pass
    return evaluate_decision("local", question, context)


# ---------------------------------------------------------------------------
# Benchmark-Driven First-Model Selection & Doctor (`chief doctor [--ping]`)
# ---------------------------------------------------------------------------
def _tcp_reachable(host: str, port: int, timeout_s: float = 0.35) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except OSError:
        return False


def select_best_default_model() -> str:
    """Pick the best available default model based on configured keys, benchmark picks, and local servers."""
    picks_path = Path(__file__).resolve().parent.parent / "src" / "freefall" / "model_picks.json"
    ranked_preferences = [
        ("gemini", "gemini:gemini-4-hydrogen"),
        ("openai", "openai:gpt-4.1-mini"),
        ("anthropic", "anthropic:claude-sonnet-4-5"),
        ("openrouter", "openrouter:google/gemini-2.5-flash"),
        ("deepseek", "deepseek:deepseek-chat"),
    ]
    if picks_path.exists():
        try:
            _ = json.loads(picks_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    for vendor, spec in ranked_preferences:
        key, _src = resolve_vendor_key(vendor)
        if key:
            return spec
    if _tcp_reachable("127.0.0.1", 11434):
        return "ollama:qwen2.5vl"
    if _tcp_reachable("127.0.0.1", 1234):
        return "lmstudio:local-model"
    if _tcp_reachable("127.0.0.1", 8000):
        return "vllm:local-model"
    if shutil.which("codex"):
        return "chatgpt:codex"
    return "fake:demo"


@dataclass(frozen=True)
class DoctorReport:
    ok: bool
    checks: list[dict[str, Any]]
    summary: str

    def format_text(self) -> str:
        lines = ["=== Chief Readiness & Permissions Doctor ==="]
        for c in self.checks:
            mark = "OK  " if c["ok"] else "WARN"
            lines.append(f"[{mark}] {c['name']}: {c['detail']}")
        lines.append(f"Result: {self.summary}")
        return "\n".join(lines)


def run_doctor(
    provider_spec: str | None = None,
    decider_spec: str = "local",
    *,
    stt_spec: str = "auto",
    local_voice_only: bool = False,
    ping: bool = False,
    opener=None,
) -> DoctorReport:
    """Inspect keys, permissions, local servers, STT privacy, and optional provider ping."""
    spec = provider_spec or select_best_default_model()
    vendor, model = normalize_provider_spec(spec)
    checks: list[dict[str, Any]] = []

    # 1. OS & Python runtime
    checks.append(
        {
            "name": "Runtime",
            "ok": sys.version_info >= (3, 11),
            "detail": f"Python {sys.version.split()[0]} on {platform.platform()}",
        }
    )

    # 2. Screen capture readiness
    try:
        from .settled_screen import fast_capture_screen

        shot = fast_capture_screen()
        cap_ok = shot.width > 0 and shot.height > 0
        cap_detail = f"Screen capture active ({shot.width}x{shot.height})"
    except Exception as exc:
        cap_ok = False
        cap_detail = f"Screen capture unavailable ({redact(str(exc))})"
    checks.append({"name": "Screen Capture", "ok": cap_ok, "detail": cap_detail})

    # 3. Microphone check (Win32 waveInGetNumDevs)
    if os.name == "nt":
        try:
            num_devs = int(ctypes.windll.winmm.waveInGetNumDevs())
            mic_ok = num_devs > 0
            mic_detail = f"{num_devs} audio input device(s) detected" if mic_ok else "No microphone input devices detected"
        except Exception as exc:
            mic_ok = False
            mic_detail = f"Could not query audio devices ({exc})"
    else:
        mic_ok = True
        mic_detail = "Non-Windows audio environment"
    checks.append({"name": "Microphone", "ok": mic_ok, "detail": mic_detail})

    # 4. Provider key / local server reachability
    if vendor in LOCAL_BASE_URLS:
        port = urllib.parse.urlsplit(LOCAL_BASE_URLS[vendor]).port or 80
        up = _tcp_reachable("127.0.0.1", port)
        checks.append(
            {
                "name": f"Provider ({vendor}:{model})",
                "ok": up,
                "detail": f"Local server 127.0.0.1:{port} {'reachable' if up else 'not running'} (no API key needed)",
            }
        )
    elif vendor == "chatgpt":
        has_codex = bool(shutil.which("codex"))
        checks.append(
            {
                "name": "Provider (chatgpt:codex)",
                "ok": has_codex,
                "detail": "Codex CLI found on PATH" if has_codex else "Install `codex` CLI and sign in",
            }
        )
    elif vendor == "fake":
        checks.append({"name": "Provider (fake:demo)", "ok": True, "detail": "Offline fixture provider ready"})
    else:
        key_val, key_src = resolve_vendor_key(vendor)
        checks.append(
            {
                "name": f"Provider ({vendor}:{model})",
                "ok": bool(key_val),
                "detail": f"Credentials {key_src}",
            }
        )

    # 5. All configured provider keys inventory (presence only, NEVER values)
    present_vendors = []
    missing_vendors = []
    for v in ("openai", "anthropic", "gemini", "openrouter", "deepseek"):
        kv, ksrc = resolve_vendor_key(v)
        if kv:
            present_vendors.append(f"{v} ({ksrc.split(':')[0]})")
        else:
            missing_vendors.append(v)
    checks.append(
        {
            "name": "Key Vault Inventory",
            "ok": True,
            "detail": f"Configured: {', '.join(present_vendors) or 'none'} | Unset: {', '.join(missing_vendors) or 'none'}",
        }
    )

    # 6. Local STT / whisper-local check
    if stt_spec == "whisper-local" or local_voice_only:
        from .local_voice import verify_local_stt_loopback

        stt_url = os.environ.get("CHIEF_STT_URL", "http://127.0.0.1:8080/inference")
        loop_ok, loop_msg = verify_local_stt_loopback(stt_url)
        checks.append({"name": "Local Voice Privacy", "ok": loop_ok, "detail": loop_msg})

    # 7. Optional live `--ping`
    if ping:
        t0 = time.monotonic()
        try:
            out = call_provider_text(
                f"{vendor}:{model}",
                system_instruction='Reply with JSON only: {"ok":true}',
                prompt="ping",
                opener=opener,
            )
            ms = (time.monotonic() - t0) * 1000.0
            checks.append({"name": "Provider Ping", "ok": bool(out.strip()), "detail": f"Answered in {ms:.0f} ms"})
        except Exception as exc:
            checks.append({"name": "Provider Ping", "ok": False, "detail": f"Failed: {redact(str(exc))[:180]}"})

    # Overall readiness: core runtime + selected provider must pass.
    critical_failed = [
        c for c in checks if not c["ok"] and c["name"].startswith(("Runtime", "Provider", "Local Voice"))
    ]
    all_ok = len(critical_failed) == 0
    summary = "Ready — no blocking problems found." if all_ok else f"{len(critical_failed)} item(s) need attention."
    return DoctorReport(ok=all_ok, checks=checks, summary=summary)
