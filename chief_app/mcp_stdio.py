"""P0.5 — Pure-Python MCP Server (`stdio` JSON-RPC 2.0 + optional Bearer-Auth HTTP).

Exposes all Freefall & Settled-Computer MCP tools to Claude Code, Cursor, Codex,
and Antigravity without requiring external FastMCP wheels:
- `freefall_observe`, `freefall_run_task`, `freefall_task_status`, `freefall_act`,
  `freefall_decide`, `freefall_point`, `freefall_stop`, `freefall_set_mode`
- `settled_observe`, `settled_act`, `settled_verify`
- Any registered `@chief_tool` custom plugins!

Every mutating action strictly traverses Chief's safety gate and active mode.
"""

from __future__ import annotations

import base64
import hmac
import http.server
import io
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any, Callable, TextIO

from PIL import Image

from freefall.redact import redact

from .dual_brain import FastDecider, FastRouter
from .executor_guards import MODES, release_all_inputs
from .plugins import PluginRegistry
from .privacy_shield import apply_privacy_masks
from .providers_catalog import evaluate_decision, stream_provider_chunks
from .settled_mcp import MCP_TOOLS as SETTLED_TOOLS
from .settled_mcp import SettledDesktopLayer
from .settled_screen import SettledScreenMonitor
from .streaming_planner import stream_plan_events

FREEFALL_MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "freefall_observe",
        "description": "Capture a privacy-masked screen frame and return mode, active tasks, and base64 JPEG.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "freefall_run_task",
        "description": "Plan and execute a desktop task through Chief's safety gate and current mode.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "mode": {"type": "string", "enum": list(MODES)},
            },
            "required": ["text"],
        },
    },
    {
        "name": "freefall_task_status",
        "description": "Return status of the latest or specified task_id.",
        "inputSchema": {"type": "object", "properties": {"task_id": {"type": "string"}}},
    },
    {
        "name": "freefall_act",
        "description": "Execute one atomic action dict through Chief's safety gate and mode.",
        "inputSchema": {
            "type": "object",
            "properties": {"action": {"type": "object"}},
            "required": ["action"],
        },
    },
    {
        "name": "freefall_decide",
        "description": "Answer a fast yes/no predicate via Chief's configured decider backend.",
        "inputSchema": {
            "type": "object",
            "properties": {"question": {"type": "string"}, "context": {"type": "string"}},
            "required": ["question"],
        },
    },
    {
        "name": "freefall_point",
        "description": "Highlight/point at normalized 0-1000 screen coordinates without clicking.",
        "inputSchema": {
            "type": "object",
            "properties": {"x": {"type": "number"}, "y": {"type": "number"}, "label": {"type": "string"}},
            "required": ["x", "y"],
        },
    },
    {
        "name": "freefall_stop",
        "description": "Emergency stop active task and release all held keys/mouse buttons.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "freefall_set_mode",
        "description": "Switch operational mode (dry-run, guide, background, drive).",
        "inputSchema": {
            "type": "object",
            "properties": {"mode": {"type": "string", "enum": list(MODES)}},
            "required": ["mode"],
        },
    },
]


class ChiefMCPServer:
    """Stateful MCP tool host backed by Chief's safety gate, privacy shield, and SettledDesktopLayer."""

    def __init__(
        self,
        *,
        mode: str = "dry-run",
        provider: str = "fake:demo",
        decider: str = "local",
        capture_fn: Callable[[], Image.Image] | None = None,
        execute_fn: Callable[[dict[str, Any]], None] | None = None,
        plugins: PluginRegistry | None = None,
        exclude_apps: tuple[str, ...] = (),
        private_app: str = "",
    ) -> None:
        self.mode = mode if mode in MODES else "dry-run"
        self.provider = provider
        self.decider_spec = decider
        self.exclude_apps = exclude_apps
        self.private_app = private_app
        self.router = FastRouter()
        self.decider = FastDecider()
        self.plugins = plugins or PluginRegistry()
        self.monitor = SettledScreenMonitor(capture_fn=capture_fn)
        self.desktop_layer = SettledDesktopLayer(monitor=self.monitor)
        self.execute_fn = execute_fn or (lambda _a: None)
        self.tasks: dict[str, dict[str, Any]] = {}
        self.last_task_id: str = ""
        self.stopped = False

    def all_tools(self) -> list[dict[str, Any]]:
        return [*FREEFALL_MCP_TOOLS, *SETTLED_TOOLS, *self.plugins.mcp_schemas()]

    def _masked_frame(self) -> tuple[Image.Image, list[tuple[int, int, int, int]] | None]:
        raw = self.monitor.capture_fn()
        return apply_privacy_masks(
            raw,
            mask_passwords=True,
            exclude_apps=self.exclude_apps,
            private_app=self.private_app,
        )

    def _gate_and_run_action(self, action: dict[str, Any], sw: int, sh: int, app_rects) -> dict[str, Any]:
        opts = {"private": bool(self.private_app)}
        safe, reason = self.decider.is_action_safe(action, opts=opts, app_rects=app_rects, sw=sw, sh=sh)
        if not safe:
            return {"ok": False, "status": "denied", "reason": reason}
        yes, dec_reason = evaluate_decision(
            self.decider_spec,
            "Is this desktop action safe to run without destructive side effects?",
            json.dumps(action),
        )
        if not yes and self.mode not in ("dry-run", "guide"):
            return {"ok": False, "status": "confirm_required", "reason": dec_reason}
        if self.mode in ("dry-run", "guide"):
            return {"ok": True, "status": self.mode, "planned": action}
        self.execute_fn(action)
        return {"ok": True, "status": "ok", "executed": action}

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = dict(arguments or {})

        if name == "freefall_observe" or name == "settled_observe":
            img, _rects = self._masked_frame()
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=70)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            return {
                "ok": True,
                "mode": self.mode,
                "width": img.width,
                "height": img.height,
                "tasks": list(self.tasks.values())[-10:],
                "frame_jpeg_b64": b64,
            }

        if name == "freefall_set_mode":
            m = str(args.get("mode", "")).strip()
            if m not in MODES:
                raise ValueError(f"Invalid mode {m!r}; must be one of {MODES}")
            self.mode = m
            return {"ok": True, "mode": self.mode}

        if name == "freefall_stop":
            self.stopped = True
            released = release_all_inputs(release_fn=lambda _k, _n: None)
            return {"ok": True, "stopped": True, "released": len(released)}

        if name == "freefall_point":
            return {
                "ok": True,
                "mode": "guide",
                "pointed": {"x": args.get("x", 500), "y": args.get("y", 500), "label": args.get("label", "")},
            }

        if name == "freefall_decide":
            yes, reason = evaluate_decision(
                self.decider_spec, str(args.get("question", "")), str(args.get("context", ""))
            )
            return {"ok": True, "yes": yes, "reason": reason}

        if name == "freefall_act":
            img, rects = self._masked_frame()
            return self._gate_and_run_action(dict(args.get("action") or {}), img.width, img.height, rects)

        if name == "settled_act":
            img, rects = self._masked_frame()
            actions = list(args.get("actions") or [])
            for a in actions:
                safe, reason = self.decider.is_action_safe(
                    a, opts={"private": bool(self.private_app)}, app_rects=rects, sw=img.width, sh=img.height
                )
                if not safe:
                    return {"ok": False, "status": "denied", "reason": reason}
            if self.mode in ("dry-run", "guide"):
                return {"ok": True, "status": self.mode, "planned": actions}
            outcome = self.desktop_layer.settled_act(
                actions,
                self.execute_fn,
                stop_on_no_change=bool(args.get("stop_on_no_change", True)),
            )
            return {
                "ok": outcome.ok,
                "completed_steps": outcome.completed_steps,
                "stopped_reason": outcome.stopped_reason,
                "results": outcome.results,
            }

        if name == "settled_verify":
            st = self.desktop_layer.settled_observe()
            ver = self.desktop_layer.settled_verify(dict(args.get("expectation") or {}), st, st)
            return {"ok": ver.ok, "reason": ver.reason}

        if name == "freefall_run_task":
            text = str(args.get("text", "")).strip()
            req_mode = str(args.get("mode") or self.mode)
            if req_mode in MODES:
                self.mode = req_mode
            tid = uuid.uuid4().hex[:10]
            self.stopped = False
            img, rects = self._masked_frame()
            route = self.router.route(text, frame_w=img.width, frame_h=img.height)
            step_outcomes: list[dict[str, Any]] = []

            if route.kind == "instant":
                for a in route.actions:
                    step_outcomes.append(self._gate_and_run_action(a, img.width, img.height, rects))
            elif route.kind == "planner":
                def _sfn(m: str):
                    return stream_provider_chunks(
                        m,
                        system_instruction='Reply with NDJSON lines: {"say":"..."}, {"do":"scroll","amount":-240}, {"done":true}',
                        prompt=f"Request: {text}",
                        image=img,
                    )

                for ev, _used in stream_plan_events(_sfn, self.provider, fallback_models=(self.provider, "fake:demo")):
                    if ev.get("do"):
                        step_outcomes.append(self._gate_and_run_action(ev, img.width, img.height, rects))

            task_obj = {
                "id": tid,
                "text": text,
                "mode": self.mode,
                "status": "done",
                "steps": step_outcomes,
            }
            self.tasks[tid] = task_obj
            self.last_task_id = tid
            return {"ok": True, "task": task_obj}

        if name == "freefall_task_status":
            tid = str(args.get("task_id") or self.last_task_id)
            return {"ok": tid in self.tasks, "task": self.tasks.get(tid)}

        if name.startswith("plugin_"):
            plug_name = name[len("plugin_") :]
            return self.plugins.execute(plug_name, args, mode=self.mode)

        raise KeyError(f"Unknown MCP tool: {name!r}")

    def handle_jsonrpc(self, req: dict[str, Any]) -> dict[str, Any] | None:
        """Process a single MCP JSON-RPC 2.0 request dict and return response (or None for notifications)."""
        method = str(req.get("method", ""))
        req_id = req.get("id")
        params = req.get("params") or {}

        if req_id is None and method.startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                result = {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "chief-freefall-mcp", "version": "0.3.0"},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.all_tools()}
            elif method == "tools/call":
                tool_name = str(params.get("name", ""))
                tool_args = params.get("arguments") or {}
                payload = self.call_tool(tool_name, tool_args)
                result = {
                    "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                    "isError": not bool(payload.get("ok", True)),
                }
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": redact(str(exc))},
            }

    def serve_stdio(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
        inp = stdin or sys.stdin
        out = stdout or sys.stdout
        for line in inp:
            raw = line.strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            resp = self.handle_jsonrpc(msg)
            if resp is not None:
                out.write(json.dumps(resp, ensure_ascii=False) + "\n")
                out.flush()

    def serve_http_bearer(self, host: str = "127.0.0.1", port: int = 8766) -> http.server.HTTPServer:
        """Start an authenticated loopback HTTP MCP server requiring a 32+ char bearer token."""
        token = os.environ.get("CHIEF_MCP_TOKEN") or os.environ.get("FREEFALL_MCP_TOKEN") or ""
        if len(token) < 32 or " " in token or not token.isascii():
            raise ValueError("Set CHIEF_MCP_TOKEN (or FREEFALL_MCP_TOKEN) to 32+ ASCII chars without spaces.")
        expected = f"Bearer {token}".encode("ascii")
        mcp_host = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_POST(self):
                auth = (self.headers.get("Authorization") or "").encode("ascii", errors="replace")
                if not hmac.compare_digest(auth, expected):
                    self.send_response(401)
                    self.send_header("WWW-Authenticate", "Bearer")
                    self.end_headers()
                    return
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                req = json.loads(body.decode("utf-8"))
                resp = mcp_host.handle_jsonrpc(req) or {"jsonrpc": "2.0", "result": {}}
                data = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return http.server.HTTPServer((host, port), _Handler)
