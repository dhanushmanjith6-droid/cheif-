"""Comprehensive verification suite for Chief v2.0 (zero warnings, offline-safe, 100% deterministic)."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from chief.cli import main as cli_main
from chief.executor import (
    ChiefEngine,
    build_paint_strokes,
    check_action_safe,
    check_key_chord,
    extract_svg,
    find_paint_canvas_rect,
    generate_artwork,
    render_2d_shape_bitmap,
    render_3d_studio_shape,
)
from chief.providers import (
    PROVIDER_MODELS,
    call_with_failover,
    normalize_spec,
    parse_ndjson_actions,
    run_doctor,
)
from chief.router import normalize_command_text, parse_paint_spec, route_step, split_commands
from chief.server import ChiefBrainServer, ChiefMCPServer, HeadlessClient
from chief.storage import (
    AppNotesStore,
    HistoryStore,
    RotatingLog,
    ShareConsentStore,
    StepTiming,
    TaskRecord,
    build_diagnostic_report,
    redact_secrets,
)
from chief.vision import FrameGate, mask_outside_app, mask_rects_black
from chief.voice import INDIAN_VOICES, ChiefTTS, WakeListener, clean_speech_text, parse_wake, resolve_voice


class TestChiefV2(unittest.TestCase):
    def test_01_multi_command_splitting_and_smart_merges(self) -> None:
        self.assertEqual(split_commands("open paint and draw a 3D cube"), ["open paint and draw a 3D cube"])
        self.assertEqual(split_commands("Open YouTube and play a song"), ["play a song on youtube"])
        self.assertEqual(
            split_commands("open notepad and write hello world and open paint and draw a circle and open calculator"),
            ["open notepad", "write hello world", "open paint and draw a circle", "open calculator"],
        )
        self.assertEqual(
            split_commands("open notepad write hello then save"),
            ["open notepad", "write hello", "save"],
        )
        # Preserve noun phrases
        self.assertEqual(split_commands("draw Tom and Jerry in a sunny park"), ["draw Tom and Jerry in a sunny park"])

    def test_02_deterministic_router_and_positional_guard(self) -> None:
        r_scroll = route_step("scroll down")
        self.assertEqual(r_scroll.kind, "instant")
        self.assertEqual(r_scroll.actions[0]["do"], "scroll")

        r_key = route_step("next tab")
        self.assertEqual(r_key.kind, "instant")
        self.assertEqual(r_key.actions[0]["keys"], ["ctrl", "tab"])

        r_type = route_step("write hello chief")
        self.assertEqual(r_type.kind, "instant")
        self.assertEqual(r_type.actions[0], {"do": "type", "text": "hello chief"})

        r_yt = route_step("play a song on youtube", resolve_yt_autoplay=False)
        self.assertEqual(r_yt.kind, "instant")
        self.assertIn("youtube.com", r_yt.actions[0]["name"])

        # Positional screen target MUST go to visual planner (never hijacked to search URL)
        r_pos = route_step("play the first song on screen")
        self.assertEqual(r_pos.kind, "planner")
        self.assertTrue(r_pos.hint)

        self.assertEqual(route_step("explain the content on my screen").kind, "explain")
        self.assertEqual(route_step("make it more accurate").kind, "refine")
        self.assertEqual(route_step("draw Shin-chan in a green meadow").kind, "art")
        self.assertEqual(route_step("draw a circle in paint").kind, "paint")
        self.assertEqual(route_step("dry run mode").mode, "dry-run")
        self.assertEqual(route_step("stop everything").kind, "stop")

    def test_03_safety_and_privacy_matrix(self) -> None:
        # Dangerous chords blocked
        for chord in (["win", "l"], ["ctrl", "alt", "del"], ["ctrl", "alt", "delete"]):
            ok, _ = check_key_chord(chord)
            self.assertFalse(ok)

        # Secure field blocked
        ok, _ = check_action_safe({"do": "type", "text": "secret", "kind": "password"})
        self.assertFalse(ok)

        # Private One-App Mode fail-closed
        ok, _ = check_action_safe({"do": "click", "x": 500, "y": 500}, private_mode=True, app_rects=[])
        self.assertFalse(ok)
        ok_in, _ = check_action_safe({"do": "click", "x": 500, "y": 500}, private_mode=True, app_rects=[(400, 200, 1200, 800)], sw=1600, sh=1000)
        self.assertTrue(ok_in)
        ok_out, _ = check_action_safe({"do": "click", "x": 50, "y": 50}, private_mode=True, app_rects=[(400, 200, 1200, 800)], sw=1600, sh=1000)
        self.assertFalse(ok_out)

        # Blackout masks
        src = Image.new("RGB", (400, 300), (200, 210, 220))
        masked = mask_rects_black(src, [(50, 50, 150, 150)])
        self.assertEqual(masked.getpixel((100, 100)), (0, 0, 0))
        self.assertEqual(masked.getpixel((10, 10)), (200, 210, 220))

        priv = mask_outside_app(src, [(100, 100, 200, 200)])
        self.assertEqual(priv.getpixel((10, 10)), (0, 0, 0))
        self.assertEqual(priv.getpixel((150, 150)), (200, 210, 220))

        # Secret redaction & telemetry defaults OFF
        fake_sk = "sk-" + "proj-fakeUnitTestSecret123456"
        red = redact_secrets(f"failed with {fake_sk}")
        self.assertNotIn(fake_sk, red)
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            h = HistoryStore(base)
            self.assertFalse(h.telemetry_enabled)
            c = ShareConsentStore(base / "consent.json")
            self.assertFalse(c.is_accepted(["gemini:gemini-3.5-flash-lite"]))
            c.accept(["gemini:gemini-3.5-flash-lite"])
            self.assertTrue(c.is_accepted(["gemini:gemini-3.5-flash-lite"]))
            self.assertFalse(c.is_accepted(["openai:gpt-4.1-mini"]))

    def test_04_paint_canvas_detection_and_3d_strokes(self) -> None:
        img = Image.new("RGB", (1280, 800), "#202020")
        ImageDraw.Draw(img).rectangle((200, 250, 1080, 720), fill="#ffffff")
        canvas = find_paint_canvas_rect(img, (0, 0, 1280, 800))
        x1, y1, x2, y2 = canvas
        self.assertGreaterEqual(x1, 200)
        self.assertGreaterEqual(y1, 250)
        self.assertLessEqual(x2, 1080)
        self.assertLessEqual(y2, 720)
        for shape in ("3d cube", "circle", "pyramid", "cylinder", "sphere", "star"):
            strokes = build_paint_strokes(shape, canvas)
            self.assertGreaterEqual(len(strokes), 1)
            for s in strokes:
                for px, py in s:
                    self.assertTrue(x1 <= px <= x2 and y1 <= py <= y2)

    def test_05_studio_svg_and_offline_artwork(self) -> None:
        svg = extract_svg("```svg\n<svg viewBox='0 0 100 100'><g><circle cx='50' cy='50' r='30'/>")
        self.assertTrue(svg.startswith("<svg"))
        self.assertTrue(svg.endswith("</svg>"))
        self.assertIn("xmlns=", svg)

        img, note = generate_artwork("3d cube", preferred_model="fake:demo", try_cloud_raster=False)
        self.assertEqual(img.size, (1200, 750))
        self.assertTrue(note)

    def test_06_indian_neural_voice_and_anti_echo_wake(self) -> None:
        self.assertEqual(resolve_voice("Indian Male (Prabhat)"), "en-IN-PrabhatNeural")
        self.assertEqual(resolve_voice("Indian Female (Neerja Expressive)"), "en-IN-NeerjaExpressiveNeural")
        self.assertIn("Hindi Male (Madhur)", INDIAN_VOICES)
        self.assertIn("Telugu Male (Mohan)", INDIAN_VOICES)

        cleaned = clean_speech_text("**Namaste!** Visit https://example.com `code`")
        self.assertNotIn("*", cleaned)
        self.assertIn("the link", cleaned)

        self.assertEqual(normalize_command_text("hey cheif open ms paint and draw a three d cube"), "hey chief open paint and draw a 3D cube")
        wp = parse_wake("hey chief open youtube and play a song")
        self.assertTrue(wp.triggered and not wp.wake_only)
        self.assertEqual(wp.command, "open youtube and play a song")

        listener = WakeListener(ChiefTTS(enabled=False))
        for echo in ("Yes? I'm listening.", "Yes I am saying", "Listening."):
            self.assertEqual(listener.process_transcript(echo, now=10.0)[0], "ignore")
        self.assertEqual(listener.process_transcript("Hey Chief", now=50.0)[0], "wake_ack")
        self.assertEqual(listener.process_transcript("Hey Chief", now=52.0)[0], "ignore")
        self.assertEqual(listener.process_transcript("open notepad", now=53.0), ("command", "open notepad"))

    def test_07_providers_ndjson_and_4step_engine_replay(self) -> None:
        self.assertGreaterEqual(len(PROVIDER_MODELS), 12)
        self.assertEqual(normalize_spec("gemini:gemini-3.5-flash-lite"), ("gemini", "gemini-3.5-flash-lite"))
        out, used = call_with_failover("fake:demo", prompt="scroll down")
        self.assertEqual(used, "fake:demo")
        evs = parse_ndjson_actions(out)
        self.assertTrue(any(e.get("do") == "scroll" for e in evs))

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            hist = HistoryStore(base)
            notes = AppNotesStore(base / "notes.json")
            notes.add_note("notepad", "Always save as UTF-8")
            self.assertIn("UTF-8", notes.prompt_block("Untitled - Notepad"))
            self.assertEqual(notes.prompt_block("Chrome"), "")

            eng = ChiefEngine(history=hist, notes=notes, logger=RotatingLog(base / "logs"))
            res = eng.execute(
                "open notepad and write hello world and open youtube and scroll down",
                mode="dry-run",
                provider="fake:demo",
            )
            self.assertTrue(res.ok)
            self.assertEqual(len(res.steps), 4)
            table = hist.format_replay_table()
            self.assertIn("Actions: 4", table)

            # Background mode fails closed cleanly
            bg = eng.execute("scroll down", mode="background", provider="fake:demo")
            self.assertFalse(bg.ok)
            self.assertEqual(bg.status, "denied")

    def test_08_frame_gate_and_diagnostic_report(self) -> None:
        gate = FrameGate()
        im1 = Image.new("RGB", (320, 200), (20, 20, 20))
        self.assertTrue(gate.check(im1).changed)
        self.assertFalse(gate.check(im1).changed)
        im2 = im1.copy()
        ImageDraw.Draw(im2).rectangle((40, 40, 120, 120), fill=(250, 250, 250))
        self.assertTrue(gate.check(im2).changed)

        rep = build_diagnostic_report(version="2.0.0", mode="drive", model="gemini:gemini-3.5-flash-lite")
        self.assertIn("Chief v2.0.0", rep)

    def test_09_mcp_server_and_websocket_brain(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            eng = ChiefEngine(history=HistoryStore(Path(td)))
            srv = ChiefMCPServer(mode="dry-run", provider="fake:demo", engine=eng)
            init = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
            self.assertEqual(init["result"]["serverInfo"]["name"], "chief")
            tools = srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            names = {t["name"] for t in tools["result"]["tools"]}
            self.assertIn("freefall_observe", names)
            self.assertIn("chief_explain_screen", names)

            call = srv.handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "freefall_run_task", "arguments": {"text": "scroll down", "mode": "dry-run"}}})
            payload = json.loads(call["result"]["content"][0]["text"])
            self.assertTrue(payload["ok"])

            # Bearer HTTP check
            httpd = srv.build_http_server(host="127.0.0.1", port=0)
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                body = json.dumps({"jsonrpc": "2.0", "id": 9, "method": "tools/list"}).encode()
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}", data=body, method="POST"), timeout=3)
                self.assertEqual(ctx.exception.code, 401)
                req_ok = urllib.request.Request(f"http://127.0.0.1:{port}", data=body, headers={"Authorization": f"Bearer {srv.bearer_token}"}, method="POST")
                with urllib.request.urlopen(req_ok, timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
            finally:
                httpd.shutdown()
                httpd.server_close()

            # WebSocket brain + HeadlessClient
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                ws_port = s.getsockname()[1]

            async def _ws_test():
                import websockets

                brain = ChiefBrainServer(host="127.0.0.1", port=ws_port, mode="dry-run", provider="fake:demo")
                brain.engine = eng
                async with websockets.serve(brain._handler, "127.0.0.1", ws_port):
                    cli = HeadlessClient(url=f"ws://127.0.0.1:{ws_port}")
                    r1 = await cli.send({"type": "observe"})
                    self.assertTrue(r1["ok"])
                    r2 = await cli.send({"type": "run", "text": "scroll down", "mode": "dry-run"})
                    self.assertTrue(r2["ok"])

            asyncio.run(_ws_test())

    def test_10_cli_doctor_and_subcommands(self) -> None:
        rep = run_doctor("fake:demo")
        self.assertTrue(rep.ok)
        with tempfile.TemporaryDirectory() as td:
            old = os.environ.get("CHIEF_DATA_DIR")
            os.environ["CHIEF_DATA_DIR"] = td
            try:
                self.assertEqual(cli_main(["doctor", "--provider", "fake:demo"]), 0)
                self.assertEqual(cli_main(["run", "--dry-run", "--provider", "fake:demo", "--text", "open notepad and write hi"]), 0)
                self.assertEqual(cli_main(["replay"]), 0)
                self.assertEqual(cli_main(["models"]), 0)
            finally:
                if old is None:
                    os.environ.pop("CHIEF_DATA_DIR", None)
                else:
                    os.environ["CHIEF_DATA_DIR"] = old

    def test_11_v21_legacy_consent_phonetics_direct_voice_paint3d_adobe_anime(self) -> None:
        # 1) Legacy boolean consent.json loads cleanly without TypeError
        with tempfile.TemporaryDirectory() as td:
            cpath = Path(td) / "consent.json"
            cpath.write_text(
                json.dumps({"version": 1, "accepted": True, "recipients": ["gemini:gemini-4-hydrogen"]}),
                encoding="utf-8",
            )
            store = ShareConsentStore(cpath)
            self.assertTrue(store.is_accepted(["gemini:gemini-3.5-flash-lite"]))
            self.assertFalse(store.is_accepted(["openai:gpt-4.1-mini"]))

        # 2) Phonetic / Whisper accent corrections
        self.assertEqual(normalize_command_text("open what's up"), "open whatsapp")
        self.assertEqual(normalize_command_text("open what up"), "open whatsapp")
        self.assertEqual(normalize_command_text("chief open watch that"), "chief open whatsapp")
        self.assertEqual(normalize_command_text("open 3d paint"), "open paint 3D")
        self.assertEqual(normalize_command_text("open a dobe fire fly"), "open adobe firefly")
        self.assertEqual(normalize_command_text("open youtube and play a jagant song"), "open youtube and play a telugu song")

        # 3) Direct spoken commands without "Hey Chief" when direct_commands=True
        direct = WakeListener(ChiefTTS(enabled=False), direct_commands=True)
        self.assertEqual(direct.process_transcript("open whatsapp", now=10.0), ("command", "open whatsapp"))
        self.assertEqual(direct.process_transcript("open adobe express", now=11.0), ("command", "open adobe express"))
        self.assertEqual(direct.process_transcript("hmm okay", now=12.0)[0], "ignore")
        self.assertEqual(direct.process_transcript("Yes? I'm listening.", now=13.0)[0], "ignore")

        # 4) Paint (2D) vs Paint 3D routing & filler word stripping
        p_sq = parse_paint_spec("Open paint again with progress square.")
        self.assertIsNotNone(p_sq)
        self.assertEqual(p_sq.shape_kind, "square")
        self.assertFalse(p_sq.use_paint3d)

        p_3d = parse_paint_spec("open 3d paint and draw a 3d sphere")
        self.assertIsNotNone(p_3d)
        self.assertEqual(p_3d.shape_kind, "3d sphere")
        self.assertTrue(p_3d.use_paint3d)

        p_cube = route_step("open paint and draw a 3D cube")
        self.assertEqual(p_cube.kind, "paint")
        self.assertIsNotNone(p_cube.paint)
        self.assertTrue(p_cube.paint.use_paint3d)

        # 5) 2D bitmap + 3D studio renders produce non-uniform shaded images
        bmp = render_2d_shape_bitmap("square", 320, 240)
        self.assertEqual(bmp.size, (320, 240))
        self.assertGreater(len(set(bmp.getdata())), 1)

        s3d_sphere = render_3d_studio_shape("3d sphere", 480, 340)
        s3d_cube = render_3d_studio_shape("3d cube", 480, 340)
        self.assertEqual(s3d_sphere.size, (480, 340))
        self.assertEqual(s3d_cube.size, (480, 340))
        self.assertGreater(len(set(s3d_sphere.getdata())), 20)

        # Densified WinUI3-safe square strokes
        sq_strokes = build_paint_strokes("square", (100, 100, 500, 400))
        self.assertGreater(len(sq_strokes[0]), 12)

        # 6) Adobe Video, Adobe AI & Anime Studio routing
        self.assertEqual(route_step("open adobe for video editing").actions[0]["name"], "adobe express")
        self.assertEqual(route_step("open adobe ai editing").actions[0]["name"], "adobe firefly")
        r_anime = route_step("create anime hero in adobe")
        self.assertEqual(r_anime.kind, "anime")
        self.assertEqual(r_anime.hint, "open_adobe")

        # 7) Full dry-run chain of new features
        with tempfile.TemporaryDirectory() as td:
            eng = ChiefEngine(history=HistoryStore(Path(td)))
            res = eng.execute(
                "open what up and open 3d paint and draw a 3d sphere and open adobe express",
                mode="dry-run",
                provider="fake:demo",
            )
            self.assertTrue(res.ok)
            self.assertGreaterEqual(len(res.steps), 3)

    def test_12_v30_ultron_voice_dsp_gain_fuzzy_wake_and_pc_tools(self) -> None:
        import numpy as np
        from chief.pc_tools import (
            MemoryStore,
            ReminderStore,
            check_pending_confirmation,
            format_battery,
            format_system_status,
            get_system_stats,
            parse_and_set_reminder,
            _PENDING_CONFIRM,
        )
        from chief.voice import (
            _near_wake,
            _strip_wake,
            apply_ultron_fx,
            normalize_audio_gain,
        )

        # 1) Ultron auto-gain lifts quiet laptop bursts (0.02 -> 0.28) without touching loud audio
        quiet = (np.sin(np.linspace(0, 40, 1600)) * 0.02).astype(np.float32)
        lifted = normalize_audio_gain(quiet)
        self.assertGreater(float(np.abs(lifted).max()), 0.25)
        self.assertLessEqual(float(np.abs(lifted).max()), 0.29)
        loud = (np.sin(np.linspace(0, 40, 1600)) * 0.6).astype(np.float32)
        self.assertTrue(np.allclose(normalize_audio_gain(loud), loud))

        # 2) Pure-NumPy Ultron metallic voice DSP
        tone = (np.sin(2 * np.pi * 220 * np.arange(8000) / 24000.0) * 0.5).astype(np.float32)
        fx_out = apply_ultron_fx(tone, 24000, amount=1.0)
        self.assertEqual(fx_out.shape, tone.shape)
        self.assertLessEqual(float(np.max(np.abs(fx_out))), 0.91)
        self.assertFalse(np.allclose(fx_out, tone))
        self.assertTrue(np.allclose(apply_ultron_fx(tone, 24000, amount=0.0), tone))
        self.assertIn("Ultron Deep Metallic (Christopher)", INDIAN_VOICES)

        # 3) Fuzzy wake & stop words (matching Ultron)
        self.assertTrue(_near_wake("cheif") and _near_wake("sheef") and _near_wake("chiefs"))
        self.assertFalse(_near_wake("brief") or _near_wake("relief") or _near_wake("belief"))
        self.assertEqual(_strip_wake("Hey cheef, open whatsapp"), "open whatsapp")
        wl = WakeListener(ChiefTTS(enabled=False))
        self.assertEqual(wl.process_transcript("ruko", now=10.0)[0], "stop")
        self.assertEqual(wl.process_transcript("bas", now=11.0)[0], "stop")

        # 4) System stats, reminders, memory, close-app confirmation gate
        stats = get_system_stats()
        self.assertIn("cpu_pct", stats)
        self.assertIn("ram_pct", stats)
        self.assertTrue(format_battery())
        self.assertIn("CPU is at", format_system_status())

        with tempfile.TemporaryDirectory() as td:
            rstore = ReminderStore(Path(td) / "reminders.json")
            msg = parse_and_set_reminder("stretch my legs in 15 minutes", store=rstore)
            self.assertIsNotNone(msg)
            self.assertEqual(len(rstore.active()), 1)

            mstore = MemoryStore(Path(td) / "memory.json")
            mstore.remember("my preferred editor is VS Code")
            self.assertIn("my preferred editor is VS Code", mstore.facts())

        # Confirmation cancel check
        _PENDING_CONFIRM["default"] = {"action": "close_app", "target": "fakeapp", "display": "fakeapp", "ts": 9e12}
        self.assertIn("Cancelled", check_pending_confirmation("cancel") or "")

        # 5) Ultron router intents (local_reply & chat)
        self.assertEqual(route_step("what time is it").kind, "local_reply")
        self.assertEqual(route_step("what's my battery").subject, "battery")
        self.assertEqual(route_step("how's my pc").subject, "system_status")
        self.assertEqual(route_step("what's the weather in Hyderabad").subject, "weather")
        self.assertEqual(route_step("remind me to drink water in 10 minutes").subject, "set_reminder")
        self.assertEqual(route_step("remember I love Telugu music").subject, "remember")
        self.assertEqual(route_step("close notepad").subject, "close_app")
        self.assertEqual(route_step("who is Nikola Tesla").kind, "chat")

    def test_13_v30_ultron_orb_and_holographic_hud_server(self) -> None:
        from chief.desktop import ChiefDesktopApp, orb_frames

        # 1) Floating 3D Crimson Neural Orb renders transparent RGBA frames
        frames = orb_frames((255, 42, 31), size=64, n=4, active=True)
        self.assertEqual(len(frames), 4)
        self.assertEqual(frames[0].mode, "RGBA")
        self.assertEqual(frames[0].size, (64, 64))
        # Corner pixel should be transparent (no disc box!)
        self.assertEqual(frames[0].getpixel((0, 0))[3], 0)

        # 2) Embedded local HUD HTTP server serves Ultron Crimson HUD & processes commands cleanly
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            app = ChiefDesktopApp(
                port=0,
                settings_path=base / "desktop.json",
                history_dir=base / "hist",
            )
            app.settings["mode"] = "dry-run"
            app.settings["model"] = "fake:demo"
            app.settings["speak"] = False
            app.tts.enabled = False
            # Verify pystray menu & Icon build cleanly with valid callback signatures
            import pystray

            menu = app._build_tray_menu()
            icon = pystray.Icon("chief-test", app._tray_image(app.COLORS["idle"]), "Chief", menu)
            self.assertIsNotNone(icon)
            app.server.start()
            try:
                base_url = f"http://127.0.0.1:{app.server.port}"
                with urllib.request.urlopen(f"{base_url}/chief", timeout=4) as r:
                    html = r.read().decode("utf-8")
                    self.assertEqual(r.status, 200)
                    self.assertIn("C·H·I·E·F", html)
                    self.assertIn("drawSphere", html)
                    self.assertIn("#ff2a1f", html)

                with urllib.request.urlopen(f"{base_url}/v1/chief/health", timeout=4) as r:
                    hl = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(hl["ok"])
                    self.assertEqual(hl["app"], "chief")

                with urllib.request.urlopen(f"{base_url}/v1/chief/state", timeout=4) as r:
                    st = json.loads(r.read().decode("utf-8"))
                    self.assertIn("catalog", st)
                    self.assertIn("telemetry", st)

                req = urllib.request.Request(
                    f"{base_url}/v1/chief/command",
                    data=json.dumps({"text": "what time is it"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=4) as r:
                    self.assertEqual(r.status, 200)
                    self.assertTrue(json.loads(r.read().decode("utf-8"))["ok"])

                # Wait briefly for async dry-run local reply to land in transcript
                import time as _t

                deadline = _t.monotonic() + 4.0
                found = False
                while _t.monotonic() < deadline:
                    if any("sir." in ln.get("text", "") and ":" in ln.get("text", "") for ln in app.snapshot_state()["transcript"]):
                        found = True
                        break
                    _t.sleep(0.08)
                self.assertTrue(found)
            finally:
                app.shutdown()

    def test_14_v31_hands_free_brightness_volume_mute_mail_songs_and_fast_apps(self) -> None:
        from chief.pc_tools import build_gmail_compose_url, parse_mail_request
        from chief.voice import is_valid_hands_free_utterance

        # 1) True Hands-Free Mode accepts any natural command while still rejecting echoes & hallucinations
        hf = WakeListener(ChiefTTS(enabled=False), hands_free=True, direct_commands=True)
        self.assertEqual(hf.process_transcript("please increase brightness", now=10.0), ("command", "please increase brightness"))
        self.assertEqual(hf.process_transcript("can you play Naatu Naatu song", now=11.0), ("command", "can you play Naatu Naatu song"))
        self.assertEqual(hf.process_transcript("mail to alex@example.com about demo", now=12.0), ("command", "mail to alex@example.com about demo"))
        self.assertEqual(hf.process_transcript("mute", now=13.0), ("command", "mute"))
        self.assertEqual(hf.process_transcript("unmute", now=14.0), ("command", "unmute"))
        self.assertEqual(hf.process_transcript("thank you", now=15.0)[0], "ignore")
        self.assertEqual(hf.process_transcript("Yes? I'm listening.", now=16.0)[0], "ignore")
        self.assertTrue(is_valid_hands_free_utterance("decrease volume by 20"))
        self.assertFalse(is_valid_hands_free_utterance("thanks for watching"))

        # 2) Brightness, Volume & Mute routing (0ms local)
        self.assertEqual(route_step("increase brightness").subject, "brightness_up")
        self.assertEqual(route_step("decrease brightness by 20").subject, "brightness_down")
        self.assertEqual(route_step("set brightness to 65%").subject, "brightness_set")
        self.assertEqual(route_step("set brightness to 65%").hint, "65")
        self.assertEqual(route_step("increase volume").subject, "volume_up")
        self.assertEqual(route_step("decrease volume").subject, "volume_down")
        self.assertEqual(route_step("set volume to 40 percent").subject, "volume_set")
        self.assertEqual(route_step("set volume to 40 percent").hint, "40")
        self.assertEqual(route_step("mute").subject, "mute")
        self.assertEqual(route_step("unmute").subject, "unmute")

        # 3) Mail compose parsing + pre-filled Gmail URL (safe review before send)
        r_mail = route_step("mail to alex@example.com about project update saying the build is ready")
        self.assertEqual(r_mail.kind, "mail")
        parsed = parse_mail_request(r_mail.subject)
        self.assertEqual(parsed["to"], "alex@example.com")
        self.assertEqual(parsed["subject"], "project update")
        self.assertIn("build is ready", parsed["body"])
        gmail_url, _ = build_gmail_compose_url(r_mail.subject, preferred_model="fake:demo", ai_draft=False)
        self.assertIn("mail.google.com/mail/?view=cm", gmail_url)
        self.assertIn("alex%40example.com", gmail_url)

        # 4) Song name playback (long titles + "open and play" + polite lead-in)
        r_song1 = route_step("can you open and play Believer by Imagine Dragons official audio", resolve_yt_autoplay=False)
        self.assertEqual(r_song1.kind, "instant")
        self.assertIn("youtube.com", r_song1.actions[0]["name"])
        self.assertIn("believer", r_song1.actions[0]["name"].lower())
        r_song2 = route_step("play Kesariya on spotify", resolve_yt_autoplay=False)
        self.assertIn("spotify.com/search/kesariya", r_song2.actions[0]["name"].lower())

        # 5) Dry-run execution across all new controls
        with tempfile.TemporaryDirectory() as td:
            eng = ChiefEngine(history=HistoryStore(Path(td)))
            for cmd in (
                "increase brightness",
                "decrease brightness",
                "set brightness to 70",
                "increase volume",
                "decrease volume",
                "set volume to 50",
                "mute",
                "unmute",
                "mail to team@example.com about sprint demo saying ready at 4pm",
            ):
                res = eng.execute(cmd, mode="dry-run", provider="fake:demo")
                self.assertTrue(res.ok, f"Failed dry-run for: {cmd} -> {res.error}")


if __name__ == "__main__":
    unittest.main()
