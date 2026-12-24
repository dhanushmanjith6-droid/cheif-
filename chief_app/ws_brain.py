"""P0.5 — Local WebSocket Brain Server (`ws://127.0.0.1:8765/v1/session`) & Headless Client.

Allows the native Windows WPF shell (`ChiefShell.exe`), CI pipelines, and remote
or headless clients (`chief client`) to drive Chief's planner, decider, and
safety gate over WebSockets.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import os
from typing import Any, Callable

from PIL import Image
from websockets.asyncio.client import connect as ws_connect
from websockets.asyncio.server import serve as ws_serve

from freefall.redact import redact

from .mcp_stdio import ChiefMCPServer


class ChiefBrainServer:
    """Async WebSocket brain server backed by `ChiefMCPServer` safety/execution engine."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        provider: str = "fake:demo",
        decider: str = "local",
        mode: str = "dry-run",
        capture_fn: Callable[[], Image.Image] | None = None,
        execute_fn: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        if host not in ("127.0.0.1", "::1", "localhost") and not os.environ.get("CHIEF_BRAIN_TOKEN"):
            raise ValueError("Non-loopback brain bind requires CHIEF_BRAIN_TOKEN for authentication.")
        self.host = host
        self.port = int(port)
        self.engine = ChiefMCPServer(
            mode=mode,
            provider=provider,
            decider=decider,
            capture_fn=capture_fn,
            execute_fn=execute_fn,
        )

    async def _handle_conn(self, websocket) -> None:
        required_token = os.environ.get("CHIEF_BRAIN_TOKEN", "")
        authed = not bool(required_token)

        async for raw in websocket:
            try:
                msg = json.loads(raw)
            except ValueError:
                await websocket.send(json.dumps({"ok": False, "error": "invalid JSON"}))
                continue

            op = str(msg.get("op") or msg.get("type") or "")
            req_id = msg.get("id")

            if not authed:
                tok = str(msg.get("token") or "")
                if not hmac.compare_digest(tok.encode("utf-8"), required_token.encode("utf-8")):
                    await websocket.send(json.dumps({"id": req_id, "ok": False, "error": "unauthorized"}))
                    await websocket.close()
                    return
                authed = True

            try:
                if op in ("session.create", "hello"):
                    req_mode = str(msg.get("mode") or self.engine.mode)
                    if req_mode:
                        self.engine.call_tool("freefall_set_mode", {"mode": req_mode})
                    res = {
                        "id": req_id,
                        "type": "session.created",
                        "ok": True,
                        "mode": self.engine.mode,
                        "provider": self.engine.provider,
                        "decider": self.engine.decider_spec,
                        "message": f"Session ready in {self.engine.mode} mode.",
                    }
                elif op == "observe":
                    obs = self.engine.call_tool("freefall_observe", {})
                    res = {"id": req_id, **obs}
                elif op == "run_task":
                    out = self.engine.call_tool(
                        "freefall_run_task",
                        {"text": msg.get("text", ""), "mode": msg.get("mode", self.engine.mode)},
                    )
                    res = {"id": req_id, **out}
                elif op == "act":
                    out = self.engine.call_tool("freefall_act", {"action": msg.get("action") or {}})
                    res = {"id": req_id, **out}
                elif op == "decide":
                    out = self.engine.call_tool(
                        "freefall_decide",
                        {"question": msg.get("question", ""), "context": msg.get("context", "")},
                    )
                    res = {"id": req_id, **out}
                elif op == "set_mode":
                    out = self.engine.call_tool("freefall_set_mode", {"mode": msg.get("mode", "dry-run")})
                    res = {"id": req_id, **out}
                elif op == "stop":
                    out = self.engine.call_tool("freefall_stop", {})
                    res = {"id": req_id, **out}
                else:
                    res = {"id": req_id, "ok": False, "error": f"unknown op {op!r}"}
            except Exception as exc:
                res = {"id": req_id, "ok": False, "error": redact(str(exc))}

            await websocket.send(json.dumps(res, ensure_ascii=False))

    async def start(self):
        return await ws_serve(self._handle_conn, self.host, self.port)

    async def serve_forever(self) -> None:
        async with await self.start():
            await asyncio.Future()


class HeadlessClient:
    """Headless WebSocket client (`chief client`) for CI, scripts, and remote brain control."""

    def __init__(self, url: str = "ws://127.0.0.1:8765/v1/session", token: str = "") -> None:
        self.url = url
        self.token = token or os.environ.get("CHIEF_BRAIN_TOKEN", "")

    async def connect_and_run(
        self,
        *,
        text: str = "",
        mode: str = "dry-run",
        observe_only: bool = False,
    ) -> dict[str, Any]:
        async with ws_connect(self.url) as ws:
            hello = {"id": "1", "op": "session.create", "mode": mode}
            if self.token:
                hello["token"] = self.token
            await ws.send(json.dumps(hello))
            created = json.loads(await ws.recv())
            if not created.get("ok"):
                return created
            if observe_only:
                await ws.send(json.dumps({"id": "2", "op": "observe"}))
                return json.loads(await ws.recv())
            if not text:
                return created
            await ws.send(json.dumps({"id": "2", "op": "run_task", "text": text, "mode": mode}))
            return json.loads(await ws.recv())
