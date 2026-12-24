"""Pillar 2 — Streaming Line-by-Line Planner & Incremental Action Parser.

Overlaps LLM inference with desktop execution: as soon as one complete action
object (`{"do": ...}` or an item inside `"actions": [{...}, ...]`) arrives in
the stream, it is yielded and dispatched immediately without waiting for the
rest of the response payload.
"""

from __future__ import annotations

import base64
import io
import json
import os
import urllib.error
import urllib.request
from typing import Any, Callable, Iterable, Iterator

from PIL import Image

from freefall.redact import redact

from .model_resilience import (
    DEFAULT_FALLBACK_MODELS,
    build_model_chain,
    is_model_not_found_error,
    is_transient_model_error,
    is_zero_quota_error,
)
from .openai_client import get_env_key, strip_openai_prefix


class IncrementalActionParser:
    """Parse streamed NDJSON lines AND incremental JSON `actions:[...]` objects live."""

    def __init__(self) -> None:
        self._buf = ""
        self._line_buf = ""
        self._in_actions_array = False
        self._brace_depth = 0
        self._in_str = False
        self._escape = False
        self._obj_start = -1
        self._emitted_say = False
        self._emitted_any = False

    def feed(self, chunk: str) -> list[dict[str, Any]]:
        if not chunk:
            return []
        events: list[dict[str, Any]] = []
        self._buf += chunk
        self._line_buf += chunk

        # Path A: NDJSON line-by-line (primary low-latency format).
        while "\n" in self._line_buf:
            line, self._line_buf = self._line_buf.split("\n", 1)
            ev = self._parse_ndjson_line(line)
            if ev is not None:
                self._emitted_any = True
                events.append(ev)

        if events:
            return events

        # Path B: single JSON object containing `"actions": [{...}, {...}]`.
        events.extend(self._scan_embedded_actions())
        return events

    def flush(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        tail = self._line_buf.strip()
        self._line_buf = ""
        if tail:
            ev = self._parse_ndjson_line(tail)
            if ev is not None:
                self._emitted_any = True
                events.append(ev)
                return events

        # Fallback: try parsing the whole buffer once if nothing was emitted yet.
        if not self._emitted_any and self._buf.strip():
            obj = self._try_json_obj(self._buf.strip())
            if obj is not None:
                if obj.get("say"):
                    events.append({"say": str(obj["say"])})
                for act in obj.get("actions") or []:
                    if isinstance(act, dict) and act.get("do"):
                        events.append(act)
                if obj.get("do"):
                    events.append(obj)
                if obj.get("done") is True:
                    events.append({"done": True})
        return events

    @staticmethod
    def _try_json_obj(raw: str) -> dict[str, Any] | None:
        s = raw.strip()
        if not s or s.startswith("```"):
            return None
        if s.endswith("```"):
            s = s[:-3].strip()
        if not (s.startswith("{") and s.endswith("}")):
            return None
        try:
            data = json.loads(s)
            return data if isinstance(data, dict) else None
        except ValueError:
            return None

    def _parse_ndjson_line(self, line: str) -> dict[str, Any] | None:
        obj = self._try_json_obj(line)
        if obj is None:
            return None
        # Ignore full wrapper objects containing "actions" here (handled in embedded scan/flush).
        if "actions" in obj and isinstance(obj["actions"], list):
            return None
        if "do" in obj or "say" in obj or "done" in obj:
            return obj
        return None

    def _scan_embedded_actions(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        s = self._buf

        if not self._in_actions_array:
            marker = s.find('"actions"')
            if marker < 0:
                return events
            bracket = s.find("[", marker)
            if bracket < 0:
                return events
            self._in_actions_array = True
            self._scan_pos = bracket + 1
            self._brace_depth = 0
            self._in_str = False
            self._escape = False
            self._obj_start = -1

        pos = getattr(self, "_scan_pos", 0)
        while pos < len(s):
            ch = s[pos]
            if self._in_str:
                if self._escape:
                    self._escape = False
                elif ch == "\\":
                    self._escape = True
                elif ch == '"':
                    self._in_str = False
            else:
                if ch == '"':
                    self._in_str = True
                elif ch == "{":
                    if self._brace_depth == 0:
                        self._obj_start = pos
                    self._brace_depth += 1
                elif ch == "}":
                    if self._brace_depth > 0:
                        self._brace_depth -= 1
                        if self._brace_depth == 0 and self._obj_start >= 0:
                            raw_obj = s[self._obj_start : pos + 1]
                            self._obj_start = -1
                            obj = self._try_json_obj(raw_obj)
                            if obj is not None and obj.get("do"):
                                self._emitted_any = True
                                events.append(obj)
                elif ch == "]" and self._brace_depth == 0:
                    # Actions array closed.
                    break
            pos += 1
        self._scan_pos = pos
        return events


def stream_openai_chunks(
    model_name: str,
    *,
    system_instruction: str,
    prompt: str,
    image: Image.Image | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    timeout_s: float = 45.0,
    jpeg_quality: int = 75,
    opener=None,
) -> Iterator[str]:
    """Stream SSE text deltas from OpenAI `/chat/completions` (`stream: true`)."""
    key = (api_key if api_key is not None else get_env_key("OPENAI_API_KEY")).strip()
    if not key:
        raise ValueError("OPENAI_API_KEY is not set.")

    root = (base_url or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    url = f"{root}/chat/completions"

    if image is None:
        user_content: Any = prompt
    else:
        buf = io.BytesIO()
        image.convert("RGB").save(buf, format="JPEG", quality=int(jpeg_quality))
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        user_content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
        ]

    payload = {
        "model": strip_openai_prefix(model_name),
        "stream": True,
        "messages": [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": user_content},
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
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
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        detail = redact(err_body or str(exc.reason), extra=(key,))
        raise RuntimeError(f"{exc.code} {detail}") from exc
    except Exception as exc:
        raise RuntimeError(redact(str(exc), extra=(key,))) from exc


def stream_gemini_chunks(
    client: Any,
    model_name: str,
    *,
    system_instruction: str,
    prompt: str,
    image: Image.Image | None = None,
) -> Iterator[str]:
    """Stream text deltas from Gemini `generate_content_stream`."""
    from google.genai import types

    if client is None:
        raise ValueError("GEMINI_API_KEY is not set.")
    contents = [prompt, image] if image is not None else [prompt]
    cfg = types.GenerateContentConfig(system_instruction=system_instruction or None)
    for chunk in client.models.generate_content_stream(model=model_name, contents=contents, config=cfg):
        text = getattr(chunk, "text", None)
        if text:
            yield str(text)


def stream_plan_events(
    stream_fn: Callable[[str], Iterable[str]],
    preferred_model: str,
    *,
    fallback_models: Iterable[str] = DEFAULT_FALLBACK_MODELS,
    abort_event: Any = None,
    on_switch: Callable[[str, str, str], None] | None = None,
) -> Iterator[tuple[dict[str, Any], str]]:
    """Stream parsed `(event, used_model)` tuples with automatic model failover."""
    chain = build_model_chain(preferred_model, fallback_models)
    last_exc: BaseException | None = None

    for idx, model in enumerate(chain):
        next_model = chain[idx + 1] if idx + 1 < len(chain) else None
        parser = IncrementalActionParser()
        emitted_any = False
        try:
            for chunk in stream_fn(model):
                if abort_event is not None and abort_event.is_set():
                    return
                for ev in parser.feed(chunk):
                    emitted_any = True
                    yield ev, model
            for ev in parser.flush():
                emitted_any = True
                yield ev, model
            return
        except BaseException as exc:
            last_exc = exc
            # Once an action has already been yielded, never replay on another model.
            if emitted_any:
                raise
            if is_model_not_found_error(exc):
                if next_model and on_switch is not None:
                    on_switch(model, next_model, "model unavailable (404)")
                continue
            if is_zero_quota_error(exc):
                if next_model and on_switch is not None:
                    on_switch(model, next_model, "zero quota (429)")
                continue
            if is_transient_model_error(exc):
                if next_model and on_switch is not None:
                    on_switch(model, next_model, "high demand / temporary error")
                continue
            raise

    raise RuntimeError(f"All streaming models failed ({', '.join(chain)}): {last_exc}") from last_exc
