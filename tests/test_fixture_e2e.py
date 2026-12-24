"""P0.1, P0.3, P0.4, P0.5, P1 & P2 — FixtureApp End-to-End, Providers, MCP, WebSocket Brain,
Local STT Manager, Plugin API, Six-Clock Replay, and Native WPF Shell Verification.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT / "src"), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from chief_app import (
    DECIDER_CATALOG,
    GUI_PROVIDER_MODELS,
    ChiefBrainServer,
    ChiefMCPServer,
    HeadlessClient,
    LocalSTTManager,
    OptInTelemetryStore,
    PluginRegistry,
    StepTiming,
    call_provider_text,
    check_for_updates,
    chief_tool,
    evaluate_decision,
    find_native_shell_exe,
    is_autostart_enabled,
    normalize_provider_spec,
    normalize_stt_language,
    run_doctor,
    set_autostart,
    verify_file_sha256,
)
from chief_app.cli import main as cli_main


class SimulatedFixtureDesktop:
    """Simulated `FixtureApp` desktop with an `ActionButton` that changes color when clicked."""

    def __init__(self) -> None:
        self.clicked = False
        self.actions: list[dict] = []

    def capture(self) -> Image.Image:
        img = Image.new("RGB", (640, 400), (24, 28, 36))
        d = ImageDraw.Draw(img)
        btn_color = (34, 197, 94) if self.clicked else (59, 130, 246)
        d.rectangle((260, 170, 380, 230), fill=btn_color)
        return img

    def execute(self, action: dict) -> None:
        self.actions.append(action)
        if action.get("do") in ("click", "double_click", "scroll"):
            self.clicked = True


class TestFullParityAndFixtureE2E(unittest.TestCase):
    def test_01_all_providers_thin_http_and_deciders(self) -> None:
        # Confirm all 10+ required provider vendors appear in GUI picker catalog.
        vendors = {normalize_provider_spec(s)[0] for s in GUI_PROVIDER_MODELS}
        for expected in (
            "openai", "anthropic", "gemini", "openrouter", "deepseek",
            "ollama", "lmstudio", "vllm", "openai-compatible", "chatgpt", "fake",
        ):
            self.assertIn(expected, vendors)
        self.assertGreaterEqual(len(DECIDER_CATALOG), 6)

        # Offline fake:demo provider works with zero keys or network.
        demo_out = call_provider_text("fake:demo", system_instruction="sys", prompt="Request: click ActionButton")
        self.assertIn('"do": "click"', demo_out)

        # Anthropic SSE stream parser test via mocked opener.
        class _FakeSSE:
            def __init__(self, lines: list[bytes]) -> None:
                self._lines = lines

            def __iter__(self):
                return iter(self._lines)

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        old_ant = os.environ.get("ANTHROPIC_API_KEY")
        old_gem = os.environ.get("GEMINI_API_KEY")
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-dummyTestKey123456"
        os.environ["GEMINI_API_KEY"] = "AIzaDummyGeminiTestKey1234567890"
        try:
            ant_sse = [
                b'data: {"type":"content_block_delta","delta":{"text":"{\\"say\\":\\"hi\\"}"}}\n',
            ]
            out_ant = call_provider_text(
                "anthropic:claude-haiku-4-5",
                system_instruction="sys",
                prompt="hi",
                opener=lambda _r, timeout=0: _FakeSSE(ant_sse),
            )
            self.assertEqual(out_ant, '{"say":"hi"}')

            gem_sse = [
                b'data: {"candidates":[{"content":{"parts":[{"text":"{\\"done\\":true}"}]}}]}\n',
            ]
            out_gem = call_provider_text(
                "gemini:gemini-4-hydrogen",
                system_instruction="sys",
                prompt="hi",
                opener=lambda _r, timeout=0: _FakeSSE(gem_sse),
            )
            self.assertEqual(out_gem, '{"done":true}')
        finally:
            if old_ant is None:
                os.environ.pop("ANTHROPIC_API_KEY", None)
            else:
                os.environ["ANTHROPIC_API_KEY"] = old_ant
            if old_gem is None:
                os.environ.pop("GEMINI_API_KEY", None)
            else:
                os.environ["GEMINI_API_KEY"] = old_gem

        # Decider evaluation (local & fake).
        safe_ok, _ = evaluate_decision("local", "Is this safe?", '{"do":"scroll","amount":-200}')
        self.assertTrue(safe_ok)
        risky_ok, _ = evaluate_decision("local", "Is this safe?", '{"do":"type","text":"rm -rf /"}')
        self.assertFalse(risky_ok)

    def test_02_local_stt_model_manager_and_multilingual(self) -> None:
        self.assertEqual(normalize_stt_language("es-MX"), "es")
        self.assertEqual(normalize_stt_language("TE"), "te")
        with self.assertRaises(ValueError):
            normalize_stt_language("xx-unknown")

        with tempfile.TemporaryDirectory() as td:
            mgr = LocalSTTManager(td)
            self.assertEqual(len(mgr.list_models()), 4)
            self.assertFalse(mgr.is_installed("whisper:small"))
            dest = mgr.install_model("whisper:small", downloader=lambda _url: b'{"model_type":"whisper"}')
            self.assertTrue(mgr.is_installed("whisper:small"))
            self.assertTrue((dest / "manifest.json").exists())
            self.assertTrue(mgr.remove_model("whisper:small"))
            self.assertFalse(mgr.is_installed("whisper:small"))

    def test_03_mcp_stdio_and_http_bearer_and_plugins(self) -> None:
        fixture = SimulatedFixtureDesktop()
        reg = PluginRegistry()

        @chief_tool("echo_upper", "Uppercase text", risk="low")
        def _echo_upper(text: str = "") -> str:
            return text.upper()

        @chief_tool("danger_op", "Needs confirmation", risk="confirm")
        def _danger_op() -> str:
            return "ran"

        for t in list(sys.modules["chief_app.plugins"]._DECORATED_TOOLS[-2:]):
            reg.register(t)

        mcp = ChiefMCPServer(
            mode="drive",
            provider="fake:demo",
            decider="local",
            capture_fn=fixture.capture,
            execute_fn=fixture.execute,
            plugins=reg,
        )

        # JSON-RPC initialize -> tools/list -> freefall_observe -> freefall_run_task -> plugin call.
        stdin_lines = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "freefall_observe", "arguments": {}}}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "freefall_run_task", "arguments": {"text": "click ActionButton", "mode": "drive"}}}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "plugin_echo_upper", "arguments": {"text": "chief"}}}),
            json.dumps({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "plugin_danger_op", "arguments": {}}}),
        ]
        out_buf = io.StringIO()
        mcp.serve_stdio(stdin=io.StringIO("\n".join(stdin_lines) + "\n"), stdout=out_buf)
        responses = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(responses), 6)

        tool_names = {t["name"] for t in responses[1]["result"]["tools"]}
        self.assertIn("freefall_observe", tool_names)
        self.assertIn("settled_act", tool_names)
        self.assertIn("plugin_echo_upper", tool_names)

        obs_payload = json.loads(responses[2]["result"]["content"][0]["text"])
        self.assertTrue(obs_payload["ok"])
        self.assertTrue(len(obs_payload["frame_jpeg_b64"]) > 50)

        # FixtureApp button was clicked in drive mode!
        self.assertTrue(fixture.clicked)

        plug_ok = json.loads(responses[4]["result"]["content"][0]["text"])
        self.assertEqual(plug_ok["output"], "CHIEF")

        # Confirm-risk plugin denied when no interactive confirm callback approved it.
        plug_denied = json.loads(responses[5]["result"]["content"][0]["text"])
        self.assertEqual(plug_denied["status"], "denied")

    def test_04_websocket_brain_and_headless_client_offline_demo(self) -> None:
        fixture = SimulatedFixtureDesktop()

        async def _scenario() -> None:
            brain = ChiefBrainServer(
                host="127.0.0.1",
                port=0,
                provider="fake:demo",
                decider="local",
                mode="dry-run",
                capture_fn=fixture.capture,
                execute_fn=fixture.execute,
            )
            srv = await brain.start()
            try:
                port = srv.sockets[0].getsockname()[1]
                client = HeadlessClient(url=f"ws://127.0.0.1:{port}/v1/session")
                res = await client.connect_and_run(text="scroll down", mode="dry-run")
                self.assertTrue(res["ok"])
                self.assertEqual(res["task"]["mode"], "dry-run")
                # Dry-run MUST NOT inject into the simulated desktop!
                self.assertEqual(len(fixture.actions), 0)

                obs = await client.connect_and_run(observe_only=True)
                self.assertTrue(obs["ok"])
                self.assertEqual(obs["width"], 640)
            finally:
                srv.close()
                await srv.wait_closed()

        asyncio.run(_scenario())

    def test_05_cli_doctor_replay_autostart_update_and_native_shell_exe(self) -> None:
        # Doctor passes on offline fake:demo provider.
        rep = run_doctor("fake:demo", "local")
        self.assertTrue(rep.ok)

        # Six-clock replay table formatting.
        with tempfile.TemporaryDirectory() as td:
            tel = OptInTelemetryStore(td)
            tel.record_run_step(
                "r123",
                command='{"do":"scroll","amount":-360}',
                mode="dry-run",
                status="ok",
                timing=StepTiming(see_ms=8.2, send_ms=0.0, think_ms=0.0, act_ms=0.2, app_ms=1.0, check_ms=0.1),
                provider="fake:demo",
            )
            table = tel.format_replay_table("r123")
            self.assertIn("Run ID: r123", table)
            self.assertIn("dry-run", table)

            # Autostart simulated registry store.
            fake_reg: dict[str, str] = {}
            self.assertFalse(is_autostart_enabled(reg_store=fake_reg))
            set_autostart(True, command='"ChiefShell.exe" --minimized', reg_store=fake_reg)
            self.assertTrue(is_autostart_enabled(reg_store=fake_reg))
            set_autostart(False, reg_store=fake_reg)
            self.assertFalse(is_autostart_enabled(reg_store=fake_reg))

            # SHA-256 verification & update manifest check.
            sample = Path(td) / "pkg.zip"
            sample.write_bytes(b"chief-binary-payload")
            sha = hashlib.sha256(b"chief-binary-payload").hexdigest()
            self.assertTrue(verify_file_sha256(sample, sha))
            self.assertFalse(verify_file_sha256(sample, "0" * 64))

            class _FakeRel:
                def read(self) -> bytes:
                    return json.dumps({"tag_name": "v0.3.1", "html_url": "https://example.com/r"}).encode("utf-8")

                def __enter__(self):
                    return self

                def __exit__(self, *_a):
                    return False

            upd = check_for_updates("0.3.0", opener=lambda _r, timeout=0: _FakeRel())
            self.assertTrue(upd["ok"])
            self.assertTrue(upd["update_available"])
            self.assertEqual(upd["latest"], "0.3.1")

        # CLI `models` exits 0.
        buf = io.StringIO()
        old_stdout = sys.stdout
        sys.stdout = buf
        try:
            rc = cli_main(["models"])
        finally:
            sys.stdout = old_stdout
        self.assertEqual(rc, 0)
        self.assertIn("anthropic:claude-sonnet-4-5", buf.getvalue())

        # Compiled native Windows WPF ChiefShell.exe exists and passes `--self-test`.
        exe = find_native_shell_exe(ROOT)
        self.assertIsNotNone(exe, "Expected compiled ChiefShell.exe in app_win/bin/Release/net10.0-windows")
        proc = subprocess.run([str(exe), "--self-test"], capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
