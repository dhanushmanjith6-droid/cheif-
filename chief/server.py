"""Chief v2.0 Servers & OS Integration:
- Win32 Global Hotkeys (`Ctrl+Shift+Space` summon, `Ctrl+Alt+Space` Push-to-Talk)
- Windows Login Auto-Start (`HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run`)
- Freefall MCP Server (stdio JSON-RPC 2.0 + optional bearer-auth HTTP)
- Local WebSocket Brain Server (`ws://127.0.0.1:8765/v1/session`) + HeadlessClient
"""

from __future__ import annotations

import asyncio
import ctypes
import ctypes.wintypes
import http.server
import json
import os
import secrets
import sys
import threading
from pathlib import Path
from typing import Any, Callable

from . import CHIEF_VERSION
from .contracts import PermissionScope
from .executor import ChiefEngine
from .policy import is_trusted_local_origin
from .providers import select_best_model
from .router import MODES
from .storage import redact_secrets
from .vision import active_window_title, capture_screen

_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012
_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_NOREPEAT = 0x4000
_VK_SPACE = 0x20


class GlobalHotkeyManager:
    """Dedicated Win32 message-pump thread for global Ctrl+Shift+Space & Ctrl+Alt+Space hotkeys."""

    def __init__(self, *, on_summon: Callable[[], None] | None = None, on_ptt: Callable[[], None] | None = None) -> None:
        self.on_summon = on_summon
        self.on_ptt = on_ptt
        self._thread: threading.Thread | None = None
        self._tid: int = 0
        self._stop_ev = threading.Event()

    def start(self) -> None:
        if os.name != "nt" or self._thread is not None:
            return
        self._stop_ev.clear()

        def _pump() -> None:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            self._tid = int(kernel32.GetCurrentThreadId())
            user32.RegisterHotKey(None, 0xC1EF, _MOD_CONTROL | _MOD_SHIFT | _MOD_NOREPEAT, _VK_SPACE)
            user32.RegisterHotKey(None, 0xC1F0, _MOD_CONTROL | _MOD_ALT | _MOD_NOREPEAT, _VK_SPACE)
            msg = ctypes.wintypes.MSG()
            try:
                while not self._stop_ev.is_set() and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    if msg.message == _WM_HOTKEY:
                        if msg.wParam == 0xC1EF and self.on_summon:
                            self.on_summon()
                        elif msg.wParam == 0xC1F0 and self.on_ptt:
                            self.on_ptt()
            finally:
                user32.UnregisterHotKey(None, 0xC1EF)
                user32.UnregisterHotKey(None, 0xC1F0)

        self._thread = threading.Thread(target=_pump, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_ev.set()
        if os.name == "nt" and self._tid:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._tid, _WM_QUIT, 0, 0)
            except Exception:
                pass
        self._thread = None


# ---------------------------------------------------------------------------
# Windows Auto-Start Registry Helper
# ---------------------------------------------------------------------------
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_NAME = "ChiefAssistant"


def is_autostart_enabled() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as k:
            val, _ = winreg.QueryValueEx(k, _RUN_NAME)
            return bool(str(val).strip())
    except Exception:
        return False


def set_autostart(enabled: bool, repo_root: Path | None = None) -> bool:
    if os.name != "nt":
        return False
    import winreg

    root = repo_root or Path(__file__).resolve().parent.parent
    vbs = root / "start_chief.vbs"
    cmd = f'wscript.exe "{vbs}"'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, _RUN_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(k, _RUN_NAME)
            except FileNotFoundError:
                pass
    return is_autostart_enabled()


# ---------------------------------------------------------------------------
# Freefall-Compatible MCP Server (Stdio JSON-RPC 2.0 + Bearer HTTP)
# ---------------------------------------------------------------------------
MCP_TOOLS: list[dict[str, Any]] = [
    {"name": "freefall_observe", "description": "Observe current screen dimensions, active window, and mode.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "chief_get_ui_tree", "description": "Inspect timestamped DesktopState and semantic Windows UI Automation controls.", "inputSchema": {"type": "object", "properties": {"max_items": {"type": "integer"}}}},
    {"name": "freefall_run_task", "description": "Run a desktop or multi-step task in Chief.", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}, "mode": {"type": "string"}}, "required": ["text"]}},
    {"name": "freefall_set_mode", "description": "Switch Chief mode (drive | dry-run | guide).", "inputSchema": {"type": "object", "properties": {"mode": {"type": "string"}}, "required": ["mode"]}},
    {"name": "freefall_stop", "description": "Emergency stop all Chief actions and release inputs.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "chief_explain_screen", "description": "Capture and explain what is currently visible on screen.", "inputSchema": {"type": "object", "properties": {"question": {"type": "string"}}}},
    {"name": "chief_list_tools", "description": "List CHIEF 4.0 typed ToolRegistry schemas, risk levels, and idempotency metadata.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "chief_run_plan", "description": "Decompose and run a multi-step desktop goal via ClosedLoopOrchestrator with postcondition verification.", "inputSchema": {"type": "object", "properties": {"goal": {"type": "string"}, "mode": {"type": "string"}}, "required": ["goal"]}},
]


MCP_TOOL_SCOPES: dict[str, PermissionScope] = {
    "freefall_observe": PermissionScope.OBSERVE,
    "chief_get_ui_tree": PermissionScope.OBSERVE,
    "chief_explain_screen": PermissionScope.OBSERVE,
    "chief_list_tools": PermissionScope.OBSERVE,
    "freefall_run_task": PermissionScope.CONTROL_UI,
    "chief_run_plan": PermissionScope.CONTROL_UI,
    "freefall_set_mode": PermissionScope.CONTROL_UI,
}


class ChiefMCPServer:
    def __init__(self, *, mode: str = "dry-run", provider: str | None = None, engine: ChiefEngine | None = None) -> None:
        self.mode = mode if mode in MODES else "dry-run"
        self.provider = provider or select_best_model()
        self.engine = engine or ChiefEngine()
        self.bearer_token = secrets.token_hex(16)

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any]:
        rid = req.get("id")
        method = str(req.get("method", ""))
        params = req.get("params") or {}
        if method == "initialize":
            return {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2024-11-05", "serverInfo": {"name": "chief", "version": CHIEF_VERSION}, "capabilities": {"tools": {}}}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": rid, "result": {"tools": MCP_TOOLS}}
        if method == "tools/call":
            name = str(params.get("name", ""))
            args = params.get("arguments") or {}
            out = self._call_tool(name, args)
            return {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": json.dumps(out)}]}}
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}}

    def _call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        # Local per-tool PermissionScope validation (§3.F & §6 Page 7 — `freefall_stop` is ALWAYS allowed!)
        req_scope = MCP_TOOL_SCOPES.get(name)
        if req_scope is not None and not self.engine.session_mgr.has_scope(req_scope):
            reason = f"MCP tool '{name}' denied locally: missing permission scope '{req_scope.value}'."
            self.engine.session_mgr.record_audit("mcp_scope_denied", risk_level="medium", status="denied", summary=reason)
            return {"ok": False, "error": reason, "required_scope": req_scope.value}
        if name == "freefall_observe":
            im = capture_screen()
            fg = self.engine.perception._window_fn()
            return {
                "ok": True,
                "mode": self.mode,
                "provider": self.provider,
                "width": im.width,
                "height": im.height,
                "active_window": fg.title or active_window_title(),
                "process_name": fg.process_name,
                "dpi_scale": fg.dpi_scale,
            }
        if name == "chief_get_ui_tree":
            max_items = max(1, min(60, int(args.get("max_items", 25) or 25)))
            bundle = self.engine.perception.observe(include_screenshot=False, include_uia=True, run_ocr="never")
            snap = bundle.uia_snapshot
            return {
                "ok": True,
                "foreground_window": bundle.state.foreground_window,
                "process_name": bundle.state.process_name,
                "active_browser_tab": bundle.state.active_browser_tab,
                "focus_ambiguous": bundle.focus_ambiguous,
                "access_denied": bool(snap.access_denied) if snap else False,
                "controls": snap.to_summary_dicts(max_items=max_items) if snap else [],
                "compact": snap.format_compact(max_items=max_items) if snap else "",
            }
        if name == "freefall_set_mode":
            m = str(args.get("mode", "")).strip()
            if m not in MODES:
                return {"ok": False, "error": f"Invalid mode: {m}"}
            self.mode = m
            return {"ok": True, "mode": self.mode}
        if name == "freefall_stop":
            n = self.engine.stop()
            return {"ok": True, "released": n}
        if name == "freefall_run_task":
            res = self.engine.execute(str(args.get("text", "")), mode=str(args.get("mode") or self.mode), provider=self.provider)
            return {"ok": res.ok, "status": res.status, "answer": res.answer, "steps": len(res.steps)}
        if name == "chief_explain_screen":
            q = str(args.get("question") or "Explain what is on my screen.")
            res = self.engine.execute(q, mode="dry-run", provider=self.provider)
            return {"ok": res.ok, "explanation": res.answer}
        if name == "chief_list_tools":
            return {"ok": True, "tools": self.engine.tools.list_schemas()}
        if name == "chief_run_plan":
            rep = self.engine.run_plan(
                str(args.get("goal") or ""),
                mode=str(args.get("mode") or self.mode),
                provider=self.provider,
            )
            return {
                "ok": rep.ok,
                "task_id": rep.task_id,
                "status": rep.status,
                "truth": rep.truth.value,
                "summary": rep.summary,
                "steps": [
                    {
                        "step_id": s.step_id,
                        "tool": s.tool_name,
                        "status": s.status,
                        "attempts": s.attempts,
                        "used_fallback": s.used_fallback,
                    }
                    for s in rep.steps
                ],
            }
        return {"ok": False, "error": f"Unknown tool: {name}"}

    def serve_stdio(self) -> None:
        for line in sys.stdin:
            s = line.strip()
            if not s:
                continue
            try:
                resp = self.handle_request(json.loads(s))
            except Exception as exc:
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()

    def build_http_server(self, host: str = "127.0.0.1", port: int = 8766) -> http.server.HTTPServer:
        parent = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_POST(self):
                length = max(0, min(int(self.headers.get("Content-Length", "0")), 1_048_576))
                body_bytes = self.rfile.read(length) if length else b""
                if not is_trusted_local_origin(self.headers.get("Origin")):
                    err = b'{"error":"untrusted_origin"}'
                    self.send_response(403)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err)))
                    self.end_headers()
                    self.wfile.write(err)
                    return
                if self.headers.get("Authorization") != f"Bearer {parent.bearer_token}":
                    err = b'{"error":"unauthorized"}'
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err)))
                    self.end_headers()
                    self.wfile.write(err)
                    return
                body = body_bytes.decode("utf-8", errors="replace")
                resp = parent.handle_request(json.loads(body))
                data = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return http.server.HTTPServer((host, port), _Handler)


# ---------------------------------------------------------------------------
# Local WebSocket Brain Server (`ws://127.0.0.1:8765/v1/session`)
# ---------------------------------------------------------------------------
class ChiefBrainServer:
    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        mode: str = "dry-run",
        provider: str | None = None,
        auth_token: str = "",
        engine: ChiefEngine | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.mode = mode if mode in MODES else "dry-run"
        self.provider = provider or select_best_model()
        self.auth_token = str(auth_token or "")
        self.engine = engine or ChiefEngine()

    @staticmethod
    def _extract_ws_header(ws: Any, header_name: str) -> str:
        req = getattr(ws, "request", None)
        if req is not None and getattr(req, "headers", None) is not None:
            return str(req.headers.get(header_name, "") or "")
        hdrs = getattr(ws, "request_headers", None)
        if hdrs is not None:
            return str(hdrs.get(header_name, "") or "")
        return ""

    async def _handler(self, ws) -> None:
        origin = self._extract_ws_header(ws, "Origin")
        if not is_trusted_local_origin(origin):
            await ws.send(json.dumps({"ok": False, "error": "Untrusted Origin denied."}))
            await ws.close()
            return
        hdr_auth = self._extract_ws_header(ws, "Authorization")
        bearer_ok = bool(self.auth_token) and hdr_auth == f"Bearer {self.auth_token}"

        async for raw in ws:
            try:
                if len(raw) > 262_144:
                    await ws.send(json.dumps({"ok": False, "error": "Payload too large."}))
                    continue
                msg = json.loads(raw)
                if not isinstance(msg, dict):
                    await ws.send(json.dumps({"ok": False, "error": "Expected JSON object."}))
                    continue
                if self.auth_token and not (bearer_ok or secrets.compare_digest(str(msg.get("token") or ""), self.auth_token)):
                    await ws.send(json.dumps({"ok": False, "error": "Unauthorized: invalid session token."}))
                    continue
                kind = str(msg.get("type", "run")).lower()
                if kind == "observe":
                    im = capture_screen()
                    await ws.send(
                        json.dumps(
                            {
                                "ok": True,
                                "mode": self.mode,
                                "width": im.width,
                                "height": im.height,
                                "active_window": active_window_title(),
                                "control_plane": self.engine.session_mgr.snapshot_control_plane(),
                            }
                        )
                    )
                elif kind == "stop":
                    n = self.engine.stop()
                    await ws.send(json.dumps({"ok": True, "stopped": True, "released": n}))
                elif kind == "approve":
                    apr = self.engine.session_mgr.resolve_pending_approval(
                        bool(msg.get("approved", False)),
                        approval_id=str(msg.get("approval_id") or ""),
                    )
                    await ws.send(json.dumps({"ok": apr is not None, "decision": apr.decision if apr else "not_found"}))
                elif kind == "run":
                    req_mode = str(msg.get("mode") or self.mode)
                    if req_mode not in MODES:
                        await ws.send(json.dumps({"ok": False, "error": f"Invalid mode: {req_mode}"}))
                        continue
                    res = self.engine.execute(str(msg.get("text", "")), mode=req_mode, provider=self.provider)
                    await ws.send(json.dumps({"ok": res.ok, "status": res.status, "answer": res.answer, "steps": len(res.steps)}))
                else:
                    await ws.send(json.dumps({"ok": False, "error": f"Unknown message type: {kind}"}))
            except Exception as exc:
                await ws.send(json.dumps({"ok": False, "error": redact_secrets(str(exc))}))

    async def serve_forever(self) -> None:
        import websockets

        async with websockets.serve(self._handler, self.host, self.port):
            await asyncio.Future()


class HeadlessClient:
    def __init__(self, url: str = "ws://127.0.0.1:8765/v1/session", *, auth_token: str = "") -> None:
        self.url = url
        self.auth_token = str(auth_token or "")

    async def send(self, payload: dict[str, Any]) -> dict[str, Any]:
        import websockets

        msg = dict(payload or {})
        if self.auth_token and "token" not in msg:
            msg["token"] = self.auth_token
        async with websockets.connect(self.url) as ws:
            await ws.send(json.dumps(msg))
            return json.loads(await ws.recv())
