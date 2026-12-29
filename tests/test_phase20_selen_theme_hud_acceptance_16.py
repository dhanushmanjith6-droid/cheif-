"""CHIEF 5.0 Phase 11–12 tests: Selen Cosmic Glass Theme, Orb, 30 Icons, HUD/Menu/Settings & Section 18 Checks."""

from __future__ import annotations

import json
import unittest
import urllib.request
from pathlib import Path

from chief.desktop import ChiefDesktopApp
from chief.glass_icons import GLASS_ICONS, REQUIRED_ICON_NAMES
from chief.glass_menu_html import MENU_HTML, SETTINGS_HTML
from chief.glass_orb import ORB_THEMES, glass_orb_frames
from chief.hud_html import HUD_HTML
from chief.theme import THEME_PRESETS, ThemeManager, extract_palette_from_image

REF_THEME_IMG = Path(r"C:/Users/VICTUS/.gemini/antigravity/brain/48d82ad7-33c2-4e6a-8525-76c2aa0fcb4e/.user_uploaded/media_1798525291345_dc4730ee.jpg")


class TestPhase20SelenThemeHudAcceptance(unittest.TestCase):
    def test_01_selen_theme_engine_and_image_palette_extraction(self) -> None:
        self.assertIn("selen-glass", THEME_PRESETS)
        self.assertIn("dark", THEME_PRESETS)
        self.assertIn("light", THEME_PRESETS)
        self.assertIn("ultron-crimson", THEME_PRESETS)
        tm = ThemeManager("selen-glass")
        self.assertEqual(tm.active.bg, "#0f1d36")
        self.assertEqual(tm.active.accent_bright, "#79bfed")
        self.assertIn("--acc:#65b2e3", tm.active.to_css_vars())
        if REF_THEME_IMG.is_file():
            extracted = extract_palette_from_image(REF_THEME_IMG, name="selen_ref")
            self.assertTrue(extracted.bg.startswith("#"))
            self.assertTrue(extracted.accent_bright.startswith("#"))
        custom = tm.set_theme("custom", custom={"accent": "#00ffcc", "bg": "#0a1020"})
        self.assertEqual(custom.name, "custom")

    def test_02_selen_glass_orb_and_30_unified_glass_icons(self) -> None:
        self.assertIn("selen-glass", ORB_THEMES)
        frames = glass_orb_frames("idle", size=96, n=2, theme="selen-glass")
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[0].mode, "RGBA")
        self.assertEqual(frames[0].getpixel((0, 0))[3], 0)
        self.assertGreater(frames[0].getpixel((48, 46))[3], 100)

        self.assertEqual(len(REQUIRED_ICON_NAMES), 30)
        for name in REQUIRED_ICON_NAMES:
            self.assertIn(name, GLASS_ICONS)
        for office_ico in ("word", "excel", "powerpoint", "research", "calendar", "tasks"):
            self.assertIn(office_ico, GLASS_ICONS)

    def test_03_hud_menu_settings_match_selen_palette_and_preserve_legacy_markers(self) -> None:
        # Selen cosmic navy & ice-cyan markers present across HUD, Menu & Settings
        self.assertIn("#0f1d36", HUD_HTML)
        self.assertIn("#79bfed", HUD_HTML)
        self.assertIn("PowerPoint", HUD_HTML)
        self.assertIn("Excel", HUD_HTML)
        self.assertIn("Word", HUD_HTML)
        self.assertIn("Research", HUD_HTML)
        self.assertIn("Calendar", HUD_HTML)
        self.assertIn("#79bfed", MENU_HTML)
        self.assertIn("#7c87dc", MENU_HTML)
        self.assertIn("#79bfed", SETTINGS_HTML)

        # Required legacy compatibility markers preserved
        for marker in ("C·H·I·E·F", "drawSphere", "#ff2a1f", "#22d3ee", "task-timeline", "approval-card", "set-speed", "set-local-only", "screen-indicator", "next-step-hint"):
            self.assertIn(marker, HUD_HTML, f"Missing HUD marker: {marker}")

    def test_04_desktop_server_exposes_all_chief5_runtime_endpoints(self) -> None:
        app = ChiefDesktopApp(port=0)
        app.server.start()
        try:
            base = f"http://127.0.0.1:{app.server.port}"
            for ep in ("/v1/chief/tasks", "/v1/chief/scheduler", "/v1/chief/digital_twin", "/v1/chief/office/status", "/v1/chief/theme", "/v1/chief/observability", "/v1/chief/undo"):
                with urllib.request.urlopen(base + ep, timeout=10) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(data.get("ok"), f"{ep} failed: {data}")
            self.assertEqual(app.theme_mgr.active.name, "selen-glass")
        finally:
            app.multitask.shutdown()
            app.server.stop()

    def test_05_office_routing_and_orb_only_default_launch(self) -> None:
        from chief.cli import build_parser
        from chief.executor import ChiefEngine
        from chief.router import route_step

        r_ppt = route_step("make a presentation on enviroment pollution")
        self.assertEqual(r_ppt.kind, "office")
        self.assertEqual(r_ppt.hint, "powerpoint")
        self.assertIn("pollution", r_ppt.subject.lower())

        r_xls = route_step("create an excel dashboard for monthly budget")
        self.assertEqual(r_xls.kind, "office")
        self.assertEqual(r_xls.hint, "excel")

        r_doc = route_step("write a leave letter in word")
        self.assertEqual(r_doc.kind, "office")
        self.assertEqual(r_doc.hint, "word")

        # Dry-run MUST plan PowerPoint creation, NOT fall into 3D cube studio art
        res = ChiefEngine().execute("make a presentation on enviroment pollution", mode="dry-run")
        self.assertIn("Powerpoint", res.answer)
        self.assertNotIn("studio artwork", res.answer.lower())
        self.assertIsNone(res.artwork)

        # Default `chief gui` opens ONLY the floating Selen Glass Orb (`hud=False`)
        args_def = build_parser().parse_args(["gui"])
        self.assertFalse(args_def.hud)
        args_hud = build_parser().parse_args(["gui", "--hud"])
        self.assertTrue(args_hud.hud)

    def test_06_quiet_http_server_theme_migration_and_402_failover(self) -> None:
        import contextlib
        import io
        import tempfile
        from unittest.mock import patch

        from chief.desktop import _QuietThreadingHTTPServer, load_desktop_settings
        from chief.providers import is_quota_or_transient_error

        # 1. Suppresses benign WinError 10053 ConnectionAbortedError without writing to stderr
        srv = _QuietThreadingHTTPServer.__new__(_QuietThreadingHTTPServer)
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            try:
                raise ConnectionAbortedError(10053, "aborted")
            except ConnectionAbortedError:
                srv.handle_error(None, ("127.0.0.1", 50000))
        self.assertEqual(buf.getvalue(), "")

        # Still delegates real unexpected exceptions to ThreadingHTTPServer.handle_error
        with patch("http.server.ThreadingHTTPServer.handle_error") as mock_super:
            try:
                raise RuntimeError("boom")
            except RuntimeError:
                srv.handle_error(None, ("127.0.0.1", 50000))
            mock_super.assert_called_once()

        # 2. Legacy desktop.json without theme_version migrates to selen-glass and persists theme_version=5
        with tempfile.TemporaryDirectory() as td:
            fp = Path(td) / "desktop.json"
            fp.write_text(json.dumps({"accent": "neon", "pointer_color": "#22d3ee"}), encoding="utf-8")
            loaded = load_desktop_settings(fp)
            self.assertEqual(loaded["accent"], "selen-glass")
            self.assertEqual(loaded["pointer_color"], "#79bfed")
            self.assertEqual(loaded["theme_version"], 5)
            persisted = json.loads(fp.read_text(encoding="utf-8"))
            self.assertEqual(persisted["theme_version"], 5)
            self.assertEqual(persisted["accent"], "selen-glass")

        # 3. HTTP 402 Insufficient Balance triggers failover
        self.assertTrue(
            is_quota_or_transient_error(
                RuntimeError('HTTP 402: {"error":{"message":"Insufficient Balance","code":"insufficient_balance_error"}}')
            )
        )

    def test_07_single_voice_playback_mutex_legacy_wincred_cleanup_and_vendor_skip(self) -> None:
        import os
        import tempfile
        from unittest.mock import MagicMock, patch

        import numpy as np

        from chief.desktop import _acquire_single_instance_mutex
        from chief.providers import call_with_failover, test_provider_connection
        from chief.secret_vault import SecretVault, sanitize_api_key_input, validate_api_key_format
        from chief.voice import ChiefTTS, _expected_voice_gender

        # 1. Single-voice consistency: gender matching, playback lock, and no MCI/SAPI bleed on interrupt/partial
        self.assertEqual(_expected_voice_gender("en-IN-PrabhatNeural"), "Male")
        self.assertEqual(_expected_voice_gender("ultron:en-US-ChristopherNeural"), "Male")
        self.assertEqual(_expected_voice_gender("en-IN-NeerjaNeural"), "Female")
        self.assertEqual(_expected_voice_gender("hi-IN-SwaraNeural"), "Female")
        self.assertEqual(_expected_voice_gender("te-IN-ShrutiNeural"), "Female")

        tts = ChiefTTS(enabled=False, voice="en-IN-PrabhatNeural")
        self.assertIsNotNone(tts._playback_lock)
        fake_pcm = np.zeros(8000, dtype=np.float32)
        with (
            patch("chief.voice._decode_mp3_to_float32", return_value=(fake_pcm, 16000)),
            patch.object(tts, "_play_pcm_with_meter", return_value="interrupted"),
            patch.object(tts, "_mci") as mock_mci,
        ):
            self.assertTrue(tts._play_mp3(b"fake-mp3", tts._gen, "en-IN-PrabhatNeural"))
            mock_mci.assert_not_called()

        with (
            patch("chief.voice._decode_mp3_to_float32", return_value=(fake_pcm, 16000)),
            patch.object(tts, "_play_pcm_with_meter", return_value="partial"),
            patch.object(tts, "_mci") as mock_mci,
        ):
            self.assertTrue(tts._play_mp3(b"fake-mp3", tts._gen, "en-IN-PrabhatNeural"))
            mock_mci.assert_not_called()

        # Verify edge_tts retry happens once before returning None
        import sys as _sys
        import types as _types

        fake_comm_calls = []

        class _FailOnceComm:
            def __init__(self, text, voice="", rate="", pitch=""):
                fake_comm_calls.append(voice)

            async def stream(self):
                if len(fake_comm_calls) == 1:
                    raise RuntimeError("transient ws hiccup")
                yield {"type": "audio", "data": b"0" * 600}

        fake_edge_mod = _types.SimpleNamespace(Communicate=_FailOnceComm)
        with patch.dict(_sys.modules, {"edge_tts": fake_edge_mod}):
            mp3 = tts.synthesize_mp3("retry check phrase", "en-IN-PrabhatNeural")
            self.assertEqual(mp3, b"0" * 600)
            self.assertEqual(len(fake_comm_calls), 2)

        # 2. Key input sanitization & legacy WinCred deletion
        self.assertEqual(sanitize_api_key_input("<sk-abcd1234567890>"), "sk-abcd1234567890")
        self.assertEqual(sanitize_api_key_input('"sk-abcd1234567890"'), "sk-abcd1234567890")
        self.assertEqual(sanitize_api_key_input("  'sk-abcd1234567890'  "), "sk-abcd1234567890")
        self.assertFalse(validate_api_key_format("bad key with spaces")[0])

        with tempfile.TemporaryDirectory() as td:
            vault = SecretVault(vault_path=Path(td) / "secrets.dpapi", use_wincred=True)
            deleted: list[str] = []
            with patch("chief.secret_vault._wincred_delete", side_effect=lambda t: (deleted.append(t), True)[1]):
                ok_rm, _msg = vault.remove_key("deepseek")
            self.assertTrue(ok_rm)
            self.assertIn("Chief:DEEPSEEK_API_KEY", deleted)
            self.assertIn("DEEPSEEK_API_KEY", deleted)

        # 3. Vendor-wide 401 failover skips deepseek-reasoner and jumps straight to gemini
        calls: list[str] = []

        def _mock_call(spec, **_kw):
            calls.append(spec)
            if spec.startswith("deepseek:"):
                raise RuntimeError('Deepseek HTTP 401: {"error":{"code":"authentication_error"}}')
            return '{"say":"ok from gemini"}'

        with (
            patch("chief.providers.resolve_key", side_effect=lambda v, vault=None: ("mock-k", "env") if v in ("deepseek", "gemini") else ("", "unset")),
            patch("chief.providers.call_model", side_effect=_mock_call),
        ):
            out, used = call_with_failover("deepseek:deepseek-chat", prompt="hello")
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0].startswith("deepseek:"))
        self.assertTrue(calls[1].startswith("gemini:"))
        self.assertTrue(used.startswith("gemini:"))
        self.assertIn("gemini", out)

        # test_provider_connection surfaces non-secret key source hint on 401
        fake_secret = "sk-" + "reject0000111122223333"
        with (
            patch("chief.providers.resolve_key", return_value=(fake_secret, "wincred")),
            patch(
                "chief.providers.discover_provider_models",
                return_value={"ok": False, "base_url": "https://api.deepseek.com", "models": [], "error": "HTTP 401: authentication_error"},
            ),
        ):
            conn = test_provider_connection("deepseek", model="deepseek-chat")
        self.assertFalse(conn["ok"])
        self.assertIn("Key source: wincred", conn["error"])
        self.assertIn("Remove API Key", conn["error"])
        self.assertNotIn("reject0000", conn["error"])

        # 4. Win32 single-instance mutex closes duplicate handle on ERROR_ALREADY_EXISTS (183)
        if os.name == "nt":
            fake_k32 = MagicMock()
            fake_k32.CreateMutexW.return_value = 9876
            with (
                patch("chief.desktop.ctypes.WinDLL", return_value=fake_k32),
                patch("chief.desktop.ctypes.get_last_error", return_value=183),
            ):
                self.assertFalse(_acquire_single_instance_mutex("Local\\TestChiefDup"))
            fake_k32.CloseHandle.assert_called_once_with(9876)

        # 5. DeepSeek V4 models registered & model_unavailable suggests live models
        from chief.providers import PROVIDER_MODELS, get_model_capabilities

        self.assertIn("deepseek:deepseek-flash", PROVIDER_MODELS)
        self.assertIn("deepseek:deepseek-v4-pro", PROVIDER_MODELS)
        caps_flash = get_model_capabilities("deepseek:deepseek-flash")
        self.assertTrue(caps_flash.vision and caps_flash.tools and caps_flash.context_window >= 1000000)
        caps_pro = get_model_capabilities("deepseek:deepseek-v4-pro")
        self.assertTrue(caps_pro.reasoning and not caps_pro.supports_temperature)

        with (
            patch("chief.providers.resolve_key", return_value=(fake_secret, "wincred")),
            patch(
                "chief.providers.discover_provider_models",
                return_value={
                    "ok": True,
                    "base_url": "https://api.deepseek.com",
                    "models": [{"model": "deepseek-flash"}, {"model": "deepseek-v4-pro"}],
                    "error": "",
                },
            ),
        ):
            conn_v4 = test_provider_connection("deepseek", model="deepseek-chat")
        self.assertFalse(conn_v4["ok"])
        self.assertEqual(conn_v4["status"], "model_unavailable")
        self.assertEqual(conn_v4["suggested_model"], "deepseek-flash")
        self.assertIn("deepseek-flash", conn_v4["error"])
        self.assertIn("deepseek-v4-pro", conn_v4["error"])


if __name__ == "__main__":
    unittest.main()
