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

    def test_15_v32_accuracy_defaults_uia_click_and_password_shield(self) -> None:
        import inspect
        from unittest.mock import patch

        from chief.desktop import _DEFAULTS
        from chief.executor import (
            UIATarget,
            is_password_uia_target,
            resolve_click_action,
        )
        from chief.providers import _call_gemini, _encode_jpeg_b64

        # 1) Verify accuracy & safety defaults (wake word required, 1600px/q85 screenshots)
        self.assertFalse(_DEFAULTS["direct_commands"])
        self.assertFalse(_DEFAULTS["hands_free"])
        sig_enc = inspect.signature(_encode_jpeg_b64)
        self.assertEqual(sig_enc.parameters["max_side"].default, 1600)
        self.assertEqual(sig_enc.parameters["quality"].default, 85)
        sig_gem = inspect.signature(_call_gemini)
        self.assertEqual(sig_gem.parameters["image_max_side"].default, 1600)
        self.assertEqual(sig_gem.parameters["image_quality"].default, 85)

        # Ambient room chatter / TV ignored when wake-word default is active
        default_wl = WakeListener(ChiefTTS(enabled=False))
        self.assertEqual(default_wl.process_transcript("open youtube", now=10.0)[0], "ignore")
        self.assertEqual(default_wl.process_transcript("increase brightness", now=11.0)[0], "ignore")
        self.assertEqual(default_wl.process_transcript("Hey Chief, open notepad", now=12.0), ("command", "open notepad"))

        # 2) Mock UI Automation backend for deterministic offline verification
        class FakeUIA:
            def __init__(self, *, target=None, at_point=None, focused=None) -> None:
                self._target = target
                self._at_point = at_point
                self._focused = focused

            def find_target(self, target_name: str, *, role: str = "", **_kw):
                return self._target

            def inspect_point(self, px: int, py: int):
                return self._at_point

            def inspect_focused(self):
                return self._focused

        # 3) UIA finds named button and clicks its EXACT centre (ignoring inaccurate fallback x,y)
        save_btn = UIATarget(name="Save", control_type="ButtonControl", rect=(100, 200, 220, 260), is_password=False)
        res_uia = resolve_click_action(
            {"do": "click", "target": "Save", "role": "button", "x": 900, "y": 900},
            sw=1920,
            sh=1080,
            uia_backend=FakeUIA(target=save_btn),
        )
        self.assertTrue(res_uia.allowed)
        self.assertEqual((res_uia.px, res_uia.py), (160, 230))
        self.assertEqual(res_uia.source, "uia")
        self.assertEqual(res_uia.matched_name, "Save")

        # 4) Fallback to screenshot coordinates when UIA finds no match
        res_fb = resolve_click_action(
            {"do": "click", "target": "CanvasItem", "x": 500, "y": 500},
            sw=1920,
            sh=1080,
            uia_backend=FakeUIA(target=None, at_point=UIATarget("Document", "PaneControl", (0, 0, 1920, 1080))),
        )
        self.assertTrue(res_fb.allowed)
        self.assertEqual(res_fb.source, "fallback")
        self.assertEqual((res_fb.px, res_fb.py), (int(500 / 1000 * 1919), int(500 / 1000 * 1079)))

        # 5) Password fields NEVER clicked — via IsPassword=True, EditControl heuristic, OR fallback point hit-test
        pw_ctrl = UIATarget(name="Sign in password", control_type="EditControl", rect=(300, 400, 600, 440), is_password=True)
        self.assertTrue(is_password_uia_target(pw_ctrl))
        res_pw1 = resolve_click_action(
            {"do": "click", "target": "Sign in password", "x": 400, "y": 400},
            uia_backend=FakeUIA(target=pw_ctrl),
        )
        self.assertFalse(res_pw1.allowed)
        self.assertEqual(res_pw1.source, "denied")
        self.assertIn("password", res_pw1.reason.lower())

        pw_heur = UIATarget(name="Enter Password", control_type="EditControl", rect=(300, 400, 600, 440), is_password=False)
        self.assertTrue(is_password_uia_target(pw_heur))
        res_pw2 = resolve_click_action(
            {"do": "click", "x": 450, "y": 420},
            uia_backend=FakeUIA(target=None, at_point=pw_heur),
        )
        self.assertFalse(res_pw2.allowed)
        self.assertEqual(res_pw2.source, "denied")

        # 6) Private One-App Mode still blocks UIA centres outside the allowed window bounds
        res_priv_out = resolve_click_action(
            {"do": "click", "target": "Save", "x": 500, "y": 500},
            private_mode=True,
            app_rects=[(500, 500, 1200, 900)],
            uia_backend=FakeUIA(target=save_btn),
        )
        self.assertFalse(res_priv_out.allowed)
        res_priv_in = resolve_click_action(
            {"do": "click", "target": "Save", "x": 999, "y": 999},
            private_mode=True,
            app_rects=[(50, 100, 400, 400)],
            uia_backend=FakeUIA(target=save_btn),
        )
        self.assertTrue(res_priv_in.allowed)
        self.assertEqual((res_priv_in.px, res_priv_in.py), (160, 230))

        # 7) ChiefEngine end-to-end: UIA click passes resolved centre, and focused password field blocks `type`
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            eng_pw = ChiefEngine(history=HistoryStore(base / "h1"), uia_backend=FakeUIA(focused=pw_ctrl))
            r_type_denied = eng_pw.execute("write supersecret", mode="dry-run", provider="fake:demo")
            self.assertFalse(r_type_denied.ok)
            self.assertEqual(r_type_denied.status, "denied")
            self.assertIn("password", r_type_denied.error.lower())

            eng_ok = ChiefEngine(history=HistoryStore(base / "h2"), uia_backend=FakeUIA(target=save_btn))
            injected: list[dict] = []

            def _fake_stream(*_a, **_kw):
                yield {"do": "click", "target": "Save", "role": "button", "x": 10, "y": 10}, "fake:demo"

            with patch("chief.executor._clear_chief_hud_for_screen_action", return_value="Notepad"), patch(
                "chief.executor.stream_actions_with_failover", side_effect=_fake_stream
            ), patch.object(
                ChiefEngine, "_inject_action", side_effect=lambda act, **kw: injected.append(dict(act))
            ), patch("chief.executor.wait_until_settled", return_value=(None, 5.0, True)):
                r_click = eng_ok.execute("click the Save button on screen", mode="drive", provider="fake:demo")
            self.assertTrue(r_click.ok)
            self.assertEqual(len(injected), 1)
            self.assertEqual((injected[0]["_resolved_px"], injected[0]["_resolved_py"]), (160, 230))
            self.assertEqual(injected[0]["_resolved_source"], "uia")
            self.assertIn("[uia]", r_click.steps[0].action_summary)

    def test_16_v33_app_first_media_keys_and_uia_song_selection(self) -> None:
        from unittest.mock import patch

        from chief.executor import UIATarget, _score_uia_match, launch_app_detailed

        # 1) Windows apps FIRST, Chrome/browser ONLY when not installed locally (or explicitly asked)
        r_sp = route_step("open spotify")
        self.assertEqual(r_sp.kind, "instant")
        self.assertEqual(r_sp.actions[0]["name"], "spotify")  # NOT forced to https://open.spotify.com!
        r_sp_web = route_step("open spotify in chrome")
        self.assertEqual(r_sp_web.actions[0]["name"], "https://open.spotify.com")

        with patch("chief.executor._find_existing_app_window", return_value=None), patch(
            "chief.executor.find_uwp_appid", return_value="SpotifyAB.SpotifyMusic!Spotify"
        ), patch(
            "chief.executor.subprocess.Popen"
        ) as mock_popen, patch("chief.executor._open_url_in_chrome_or_browser") as mock_web:
            ok, src = launch_app_detailed("spotify")
            self.assertTrue(ok)
            self.assertEqual(src, "windows_app")
            mock_popen.assert_called_once()
            mock_web.assert_not_called()

        with patch("chief.executor._find_existing_app_window", return_value=None), patch(
            "chief.executor.find_uwp_appid", return_value=None
        ), patch(
            "chief.executor.find_start_menu_shortcut", return_value=None
        ), patch("chief.executor.shutil.which", return_value=None), patch(
            "chief.executor._open_url_in_chrome_or_browser", return_value=True
        ) as mock_web2:
            ok2, src2 = launch_app_detailed("netflix")
            self.assertTrue(ok2)
            self.assertEqual(src2, "web_fallback")
            mock_web2.assert_called_once_with("https://www.netflix.com")

        # 2) Global media controls (pause, resume, next, previous, forward, rewind) never fall through to chat
        for phrase, expected in (
            ("pause", "media_play_pause"),
            ("pause the video", "media_play_pause"),
            ("resume", "media_play_pause"),
            ("next", "media_next"),
            ("next video", "media_next"),
            ("skip", "media_next"),
            ("previous", "media_prev"),
            ("previous video", "media_prev"),
            ("fast forward", "media_forward"),
            ("rewind", "media_rewind"),
        ):
            rr = route_step(phrase)
            self.assertEqual(rr.kind, "local_reply", f"Failed media route for {phrase!r}")
            self.assertEqual(rr.subject, expected)

        # 3) Multi-word token-overlap UIA matching for song titles on YouTube/Spotify screens
        yt_song = UIATarget(
            name="Devara Part 1: Fear Song | NTR | Anirudh | Koratala Siva",
            control_type="HyperlinkControl",
            rect=(420, 300, 820, 360),
            is_password=False,
        )
        self.assertGreaterEqual(_score_uia_match("devara fear song", yt_song), 70)
        self.assertEqual(route_step("select Fear Song").kind, "uia_click")
        self.assertEqual(route_step("play Naatu Naatu on my screen").kind, "uia_click")

        # 4) Instant 0-LLM UIA direct select clicks exact centre; password field is STILL hard-denied!
        class FakeUIA:
            def __init__(self, target=None) -> None:
                self._target = target

            def find_target(self, target_name: str, *, role: str = "", **_kw):
                return self._target

            def inspect_point(self, px: int, py: int):
                return None

            def inspect_focused(self):
                return None

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            eng = ChiefEngine(history=HistoryStore(base / "h1"), uia_backend=FakeUIA(yt_song))
            clicks: list[dict] = []
            with patch("chief.executor._clear_chief_hud_for_screen_action", return_value="YouTube - Google Chrome"), patch.object(
                ChiefEngine, "_inject_action", side_effect=lambda act, **kw: clicks.append(dict(act))
            ), patch("chief.executor.stream_actions_with_failover") as mock_llm:
                res = eng.execute("select Fear Song", mode="drive", provider="fake:demo")
            self.assertTrue(res.ok)
            self.assertEqual(len(clicks), 1)
            self.assertEqual((clicks[0]["_resolved_px"], clicks[0]["_resolved_py"]), (620, 330))
            self.assertEqual(clicks[0]["_resolved_source"], "uia")
            mock_llm.assert_not_called()  # Zero LLM lag!

            # Password field refused on direct select
            pw = UIATarget("Password", "EditControl", (100, 100, 300, 140), is_password=True)
            eng_pw = ChiefEngine(history=HistoryStore(base / "h2"), uia_backend=FakeUIA(pw))
            with patch("chief.executor._clear_chief_hud_for_screen_action", return_value="Login - Chrome"):
                r_pw = eng_pw.execute("select Password", mode="drive", provider="fake:demo")
            self.assertFalse(r_pw.ok)
            self.assertEqual(r_pw.status, "denied")

            # If UIA doesn't find item, cleanly falls back to Vision Planner (never clicks blind 500,500!)
            eng_miss = ChiefEngine(history=HistoryStore(base / "h3"), uia_backend=FakeUIA(None))
            fb_clicks: list[dict] = []

            def _fb_stream(*_a, **_kw):
                yield {"do": "click", "x": 250, "y": 400}, "fake:demo"

            with patch("chief.executor._clear_chief_hud_for_screen_action", return_value="YouTube - Chrome"), patch(
                "chief.executor.stream_actions_with_failover", side_effect=_fb_stream
            ), patch.object(
                ChiefEngine, "_inject_action", side_effect=lambda act, **kw: fb_clicks.append(dict(act))
            ), patch("chief.executor.wait_until_settled", return_value=(None, 5.0, True)):
                r_fb = eng_miss.execute("select UnlabeledThumbnail", mode="drive", provider="fake:demo")
            self.assertTrue(r_fb.ok)
            self.assertEqual(len(fb_clicks), 1)
            self.assertEqual(fb_clicks[0]["_resolved_source"], "fallback")

    def test_17_v33_single_tab_dedupe_organic_yt_and_fast_stt(self) -> None:
        import io
        from unittest.mock import patch
        import numpy as np

        from chief.desktop import ChiefDesktopApp, _open_existing_hud
        from chief.executor import _open_url_in_chrome_or_browser, launch_app_detailed
        from chief.router import resolve_youtube_watch_url

        # 1) Organic YouTube resolution skips promoted/ad videoId slots and picks real videoRenderer result
        fake_yt_html = (
            '{"adSlotRenderer":{"promotedVideo":{"videoId":"AdRoblox123"}},'
            '"contents":[{"videoRenderer":{"videoId":"RealSong456","title":{"runs":[{"text":"Telugu Love Songs"}]}}}]}'
        ).encode("utf-8")

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

            def read(self):
                return fake_yt_html

        resolved = resolve_youtube_watch_url("telugu love song", opener=lambda _req, timeout=3.2: _FakeResp())
        self.assertEqual(resolved, "https://www.youtube.com/watch?v=RealSong456")

        # Typo + article normalization ("play the teluugu love song") + YouTube search reuse
        r_love = route_step("play the teluugu love song", resolve_yt_autoplay=False)
        self.assertEqual(r_love.kind, "instant")
        self.assertEqual(r_love.actions[0]["song_query"], "telugu love song")
        self.assertTrue(r_love.actions[0]["reuse_tab"])
        r_yt_s = route_step("search telugu love songs on youtube", resolve_yt_autoplay=False)
        self.assertEqual(r_yt_s.kind, "instant")
        self.assertIn("youtube.com/results?search_query=telugu+love+songs", r_yt_s.actions[0]["name"])
        self.assertTrue(r_yt_s.actions[0]["reuse_tab"])

        # 2) Single-tab browser reuse: navigates existing Chrome/YouTube window instead of spawning Popen
        with patch("chief.executor._find_browser_window", return_value=(99999, "YouTube - Google Chrome")), patch(
            "chief.executor._navigate_in_browser_window", return_value=True
        ) as mock_nav, patch("chief.executor.subprocess.Popen") as mock_popen:
            ok_tab = _open_url_in_chrome_or_browser("https://www.youtube.com/watch?v=RealSong456", reuse_tab=True)
            self.assertTrue(ok_tab)
            mock_nav.assert_called_once_with(99999, "https://www.youtube.com/watch?v=RealSong456")
            mock_popen.assert_not_called()

        # 3) Duplicate app prevention: focuses already-open app window instead of launching a 2nd process
        with patch("chief.executor._find_existing_app_window", return_value=77777), patch(
            "chief.executor._force_focus_hwnd"
        ) as mock_focus, patch("chief.executor.subprocess.Popen") as mock_popen2:
            ok_dup, src_dup = launch_app_detailed("spotify")
            self.assertTrue(ok_dup)
            self.assertEqual(src_dup, "focused_existing")
            mock_focus.assert_called_once_with(77777)
            mock_popen2.assert_not_called()

        # 4) Duplicate Chief HUD prevention: focuses existing Chief HUD window instead of spawning another Edge app
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            app = ChiefDesktopApp(port=0, settings_path=base / "desktop.json", history_dir=base / "hist")
            try:
                with patch("chief.desktop._focus_existing_chief_hud", return_value=True), patch(
                    "chief.desktop.subprocess.Popen"
                ) as mock_edge:
                    app.open_hud()
                    self.assertTrue(_open_existing_hud())
                    mock_edge.assert_not_called()
            finally:
                app.shutdown()

        # 5) Zero double-transcription fast path: already_ended short wake/command skips 2nd Whisper pass
        dispatched: list[str] = []
        wl = WakeListener(ChiefTTS(enabled=False), on_command=lambda c: dispatched.append(c))
        short_frames = [np.zeros(1280, dtype=np.int16) for _ in range(12)]
        with patch("chief.voice.transcribe_audio_array") as mock_stt:
            wl._collect_and_dispatch(
                None,
                short_frames,
                noise=100.0,
                fast_heard="Hey Chief, open YouTube",
                already_ended=True,
                force_direct=False,
            )
            mock_stt.assert_not_called()
        self.assertEqual(dispatched, ["open YouTube"])

    def test_18_v34_file_explorer_search_dictation_accuracy_and_vision_failover(self) -> None:
        from unittest.mock import patch
        import numpy as np

        from chief.executor import launch_app_detailed
        from chief.pc_tools import find_local_file_or_folder, open_or_search_file_explorer
        from chief.providers import is_quota_or_transient_error
        from chief.vision import explain_screen

        # 1) File & folder commands ALWAYS route to Windows File Explorer (never Google!)
        self.assertEqual(route_step("open file").subject, "file_explorer")
        self.assertEqual(route_step("open files").subject, "file_explorer")
        self.assertEqual(route_step("open my files").subject, "file_explorer")
        self.assertEqual(route_step("open Downloads").subject, "file_open")
        self.assertEqual(route_step("open Downloads").hint, "downloads")
        self.assertEqual(route_step("open file project report").subject, "file_open")
        self.assertEqual(route_step("open file project report").hint, "project report")
        self.assertEqual(route_step("open budget.xlsx").subject, "file_open")
        self.assertEqual(route_step("find file resume").subject, "file_search")
        self.assertEqual(route_step("search invoice in file explorer").subject, "file_search")

        # 2) Local folder search + safe executable highlight + search-ms fallback (never browser!)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            docs = root / "Docs"
            docs.mkdir()
            pdf = docs / "Resume_2026.pdf"
            pdf.write_text("pdf", encoding="utf-8")
            exe = docs / "installer.exe"
            exe.write_text("bin", encoding="utf-8")

            found_pdf = find_local_file_or_folder("resume 2026", search_roots=(root,))
            self.assertEqual(found_pdf, pdf)

            # Safe document opens via os.startfile
            with patch("chief.pc_tools.os.startfile", create=True) as mock_sf, patch("chief.pc_tools.subprocess.Popen") as mock_pop:
                msg_doc = open_or_search_file_explorer("resume 2026", search_roots=(root,))
                self.assertIn("Resume_2026.pdf", msg_doc)
                if os.name == "nt":
                    mock_sf.assert_called_once_with(str(pdf))
                    mock_pop.assert_not_called()

            # Unsafe .exe is NEVER auto-executed; only highlighted with explorer.exe /select,
            with patch("chief.pc_tools.os.startfile", create=True) as mock_sf2, patch("chief.pc_tools.subprocess.Popen") as mock_pop2:
                msg_exe = open_or_search_file_explorer("installer.exe", search_roots=(root,))
                self.assertIn("safety review", msg_exe)
                mock_sf2.assert_not_called()
                if os.name == "nt":
                    mock_pop2.assert_called_once_with(["explorer.exe", f"/select,{exe}"])

            # Unmatched file falls back to Windows File Explorer search-ms: (NEVER Google!)
            with patch("chief.pc_tools.os.startfile", create=True) as mock_sf3, patch(
                "chief.executor._open_url_in_chrome_or_browser"
            ) as mock_google:
                msg_miss = open_or_search_file_explorer("nonexistent_xyz_doc", search_roots=(root,))
                self.assertIn("File Explorer", msg_miss)
                mock_google.assert_not_called()
                if os.name == "nt":
                    self.assertTrue(str(mock_sf3.call_args[0][0]).startswith("search-ms:query="))

        # Planner fallback `launch_app_detailed("notes.txt")` also routes to File Explorer, not Google
        with patch("chief.executor._find_existing_app_window", return_value=None), patch(
            "chief.executor.find_uwp_appid", return_value=None
        ), patch("chief.executor.find_start_menu_shortcut", return_value=None), patch(
            "chief.executor.shutil.which", return_value=None
        ), patch("chief.executor.open_or_search_file_explorer", return_value="ok") as mock_fe, patch(
            "chief.executor._open_url_in_chrome_or_browser"
        ) as mock_g2:
            ok_f, src_f = launch_app_detailed("notes.txt")
            self.assertTrue(ok_f)
            self.assertEqual(src_f, "file_explorer")
            mock_fe.assert_called_once_with("notes.txt")
            mock_g2.assert_not_called()

        # 3) Dictation spelling accuracy: "Type bee." strips Whisper period -> "bee" & runs full dictation pass
        r_bee = route_step("Type bee.")
        self.assertEqual(r_bee.kind, "instant")
        self.assertEqual(r_bee.actions[0], {"do": "type", "text": "bee"})

        typed_cmds: list[str] = []
        wl = WakeListener(ChiefTTS(enabled=False), on_command=lambda c: typed_cmds.append(c))
        short_frames = [np.zeros(1280, dtype=np.int16) for _ in range(12)]
        with patch("chief.voice.transcribe_audio_array", return_value=("Hey Chief, type bee", True)) as mock_dict_stt:
            wl._collect_and_dispatch(
                None,
                short_frames,
                noise=100.0,
                fast_heard="Hey Chief, type vw",
                already_ended=True,
                force_direct=False,
            )
            mock_dict_stt.assert_called_once()
            self.assertTrue(mock_dict_stt.call_args.kwargs.get("dictation"))
        self.assertEqual(typed_cmds, ["type bee"])

        # 4) Screen vision uses sharp 1600px/q85 and fails over on HTTP 400/401/403
        self.assertTrue(is_quota_or_transient_error(RuntimeError("HTTP 400: INVALID_ARGUMENT")))
        self.assertTrue(is_quota_or_transient_error(RuntimeError("HTTP 403: PERMISSION_DENIED")))
        with patch("chief.vision.call_with_failover", return_value=("Desktop visible.", "gemini:gemini-3.5-flash-lite")) as mock_cf:
            explain_screen(Image.new("RGB", (800, 600), "#000000"))
            self.assertEqual(mock_cf.call_args.kwargs["image_max_side"], 1600)
            self.assertEqual(mock_cf.call_args.kwargs["image_quality"], 85)


if __name__ == "__main__":
    unittest.main()
