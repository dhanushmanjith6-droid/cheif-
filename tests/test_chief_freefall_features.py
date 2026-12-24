"""Offline verification suite for Chief's Freefall v0.3.x parity features."""

from __future__ import annotations

import ast
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
for p in (str(SRC), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from chief_app import (
    DEFAULT_FALLBACK_MODELS,
    DEFAULT_IMAGE_FALLBACK_MODELS,
    DEFAULT_OPENAI_MODELS,
    MCP_TOOLS,
    POSITIONAL_HINT,
    AnswerCardState,
    AppNotesBridge,
    ChiefTTS,
    ChiefWakeListener,
    FastDecider,
    FastRouter,
    FrameGate,
    HistoryStore,
    IncrementalActionParser,
    MemoryStore,
    MicrophoneAudioWatch,
    RotatingScrubbedLog,
    ScreenState,
    SettledDesktopLayer,
    SettledScreenMonitor,
    ShareConsentStore,
    StepTiming,
    TaskRecord,
    VisionFrameCache,
    autocorrect_voice_text,
    build_diagnostic_report,
    build_model_chain,
    build_openai_payload,
    build_provider_model_chain,
    call_openai_json,
    check_key_chord,
    check_modifiers_for_typing,
    check_secure_field_action,
    default_expectation_for_action,
    generate_with_fallback,
    has_positional_reference,
    is_openai_model,
    is_point_inside_rects,
    is_zero_quota_error,
    mask_outside_app,
    mask_rects_black,
    parse_wake_command,
    release_all_inputs,
    resolve_youtube_watch_url,
    route_instant_command,
    stream_plan_events,
    transcribe_wav_openai,
    verify_private_frame,
    verify_state,
)
from freefall import typed_text


class TestFrameGate(unittest.TestCase):
    def test_detects_small_change_and_retains_baseline(self) -> None:
        gate = FrameGate(grid_w=256, grid_h=160, luma_threshold=6, busy_repeat_limit=3)
        base = Image.new("RGB", (1280, 800), (240, 240, 240))
        r0 = gate.check(base, elements_signature="sig1")
        self.assertTrue(r0.changed)

        # Identical frame: unchanged, baseline retained.
        r1 = gate.check(base.copy(), elements_signature="sig1")
        self.assertFalse(r1.changed)
        self.assertIsNone(r1.changed_rect)

        # Tiny single-character-sized edit (6x8 px dark mark).
        edited = base.copy()
        ImageDraw.Draw(edited).rectangle((640, 400, 646, 408), fill=(20, 20, 20))
        r2 = gate.check(edited, elements_signature="sig1")
        self.assertTrue(r2.changed)
        self.assertIsNotNone(r2.changed_rect)
        rx, ry, rw, rh = r2.changed_rect
        self.assertLessEqual(rx, 646)
        self.assertGreaterEqual(rx + rw, 640)
        self.assertLessEqual(ry, 408)
        self.assertGreaterEqual(ry + rh, 400)

    def test_busy_screen_gating(self) -> None:
        gate = FrameGate(grid_w=256, grid_h=160, luma_threshold=6, busy_repeat_limit=3)
        frame_a = Image.new("RGB", (800, 500), (255, 255, 255))
        frame_b = frame_a.copy()
        ImageDraw.Draw(frame_b).rectangle((100, 100, 120, 120), fill=(0, 0, 0))

        self.assertTrue(gate.check(frame_a, elements_signature="same").changed)
        # First change in region: emitted.
        self.assertTrue(gate.check(frame_b, elements_signature="same").changed)
        # Second change inside same region with unchanged elements: emitted (streak=2).
        self.assertTrue(gate.check(frame_a, elements_signature="same").changed)
        # Third repeat inside same region with unchanged elements: suppressed.
        r_sup = gate.check(frame_b, elements_signature="same")
        self.assertFalse(r_sup.changed)
        self.assertTrue(r_sup.suppressed_busy)
        # Heartbeat overrides suppression.
        r_hb = gate.check(frame_a, elements_signature="same", force_heartbeat=True)
        self.assertTrue(r_hb.changed)


class TestPrivacyShield(unittest.TestCase):
    def test_password_manager_blackout(self) -> None:
        img = Image.new("RGB", (400, 300), (200, 200, 200))
        masked = mask_rects_black(img, [(50, 40, 100, 80)])
        self.assertEqual(masked.getpixel((60, 60)), (0, 0, 0))
        self.assertEqual(masked.getpixel((10, 10)), (200, 200, 200))

    def test_private_one_app_mask_and_click_guard(self) -> None:
        img = Image.new("RGB", (400, 300), (220, 220, 220))
        app_rects = [(100, 80, 150, 120)]
        masked = mask_outside_app(img, app_rects)
        ok, frac = verify_private_frame(masked, app_rects)
        self.assertTrue(ok)
        self.assertEqual(frac, 0.0)
        self.assertTrue(is_point_inside_rects(120, 100, app_rects))
        self.assertFalse(is_point_inside_rects(10, 10, app_rects))

        # Fail closed when no rects are found.
        all_black = mask_outside_app(img, [])
        self.assertEqual(all_black.getpixel((200, 150)), (0, 0, 0))

    def test_secure_field_guard(self) -> None:
        ok, _ = check_secure_field_action({"do": "type", "text": "abc"}, focused_is_password=True)
        self.assertFalse(ok)
        ok_key, _ = check_secure_field_action({"do": "key", "keys": ["return"]}, focused_is_password=True)
        self.assertFalse(ok_key)
        ok_strict, _ = check_secure_field_action({"do": "type", "text": "abc"}, focused_is_password=None, strict=True)
        self.assertFalse(ok_strict)
        ok_safe, _ = check_secure_field_action({"do": "click", "x": 100, "y": 100}, focused_is_password=True)
        self.assertTrue(ok_safe)

    def test_share_consent_store(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = ShareConsentStore(Path(td) / "consent.json")
            self.assertFalse(store.is_accepted(["gemini:flash"]))
            store.accept(["gemini:flash", "gemini-image:banana"])
            self.assertTrue(store.is_accepted(["gemini-image:banana", "gemini:flash"]))
            # Changing provider invalidates prior consent.
            self.assertFalse(store.is_accepted(["openai:gpt-5"]))
            store.revoke()
            self.assertFalse(store.is_accepted(["gemini:flash", "gemini-image:banana"]))


class TestHistoryStore(unittest.TestCase):
    def tearDown(self) -> None:
        typed_text.forget_all()

    def test_redaction_timing_grouping_and_cap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = HistoryStore(Path(td) / "history.json", max_tasks=3)
            now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)

            secret_pw = "MySuperSecretPW99"
            step = store.make_step(
                {"do": "type", "text": secret_pw, "kind": "password"},
                status="ok",
                timing=StepTiming(see_ms=10, send_ms=5, think_ms=200, act_ms=30, app_ms=15, check_ms=20, waited_ms=500),
                note=f"typed {secret_pw} into field",
            )
            rec_typed = TaskRecord(
                id="t1",
                created_at=now.isoformat(),
                title=f"type {secret_pw}",
                mode="drive",
                status="done",
                answer=f"Entered {secret_pw}",
                steps=[step],
            )
            saved = store.append(rec_typed)
            self.assertTrue(saved.title_is_redacted)
            self.assertFalse(store.can_replay(saved))

            raw_disk = (Path(td) / "history.json").read_text(encoding="utf-8")
            self.assertNotIn(secret_pw, raw_disk)
            self.assertIn("[typed ", raw_disk)

            rec_yday = TaskRecord(
                id="t2",
                created_at=(now - timedelta(days=1)).isoformat(),
                title="open notepad",
                mode="dry-run",
                status="done",
            )
            rec_old = TaskRecord(
                id="t3",
                created_at=(now - timedelta(days=5)).isoformat(),
                title="scroll down",
                mode="guide",
                status="done",
            )
            store.append(rec_yday)
            store.append(rec_old)

            grouped = store.grouped(now=now)
            self.assertEqual(len(grouped["Today"]), 1)
            self.assertEqual(len(grouped["Yesterday"]), 1)
            self.assertEqual(len(grouped["Earlier"]), 1)
            self.assertTrue(store.can_replay(grouped["Yesterday"][0]))

            # Search filter.
            filtered = store.list_tasks(query="notepad")
            self.assertEqual(len(filtered), 1)
            self.assertEqual(filtered[0].id, "t2")

            # Format log includes 6-clock timings.
            log_text = store.format_log(saved)
            self.assertIn("See 10ms / Send 5ms / Think 200ms", log_text)
            self.assertIn("Wait 500ms", log_text)

            # Max cap respected (max_tasks=3).
            store.append(TaskRecord(id="t4", created_at=now.isoformat(), title="zoom in"))
            self.assertEqual(len(store.list_tasks()), 3)


class TestMemoryAndNotes(unittest.TestCase):
    def tearDown(self) -> None:
        typed_text.forget_all()

    def test_app_notes_isolation_and_caps(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bridge = AppNotesBridge(td)
            bridge.add_note("Mail", "Sign emails with Best, Chief.")
            self.assertIn("Sign emails", bridge.prompt_block("Mail"))
            self.assertIn("never override safety", bridge.prompt_block("Mail"))
            # Mail note must NEVER leak to Notepad.
            self.assertEqual(bridge.prompt_block("Notepad"), "")
            self.assertEqual(bridge.notes_for_active_app("Notepad"), [])

    def test_memory_toggle_clear_and_scrub(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mem = MemoryStore(Path(td) / "memory.json")
            mem.set_preference("theme", "dark")
            mem.add_task_summary("Reviewed notes with token sk-abcdefgh1234567890")
            ctx = mem.prompt_context()
            self.assertIn("theme: dark", ctx)
            self.assertNotIn("sk-abcdefgh1234567890", ctx)

            mem.set_enabled(False)
            self.assertEqual(mem.prompt_context(), "")
            mem.add_task_summary("Should not be stored")
            self.assertEqual(len(mem.recent_tasks()), 1)

            mem.set_enabled(True)
            mem.clear()
            self.assertEqual(mem.prompt_context(), "")


class TestDiagnostics(unittest.TestCase):
    def tearDown(self) -> None:
        typed_text.forget_all()

    def test_rotating_log_and_report_redaction(self) -> None:
        fake_key = "AIzaSyFakeTestKeyValue1234567890ABCDE"
        with tempfile.TemporaryDirectory() as td:
            log = RotatingScrubbedLog(Path(td) / "logs", base_name="chief.log", max_bytes=1024, backups=2)
            for i in range(40):
                log.write(f"entry {i} Authorization: Bearer supersecretbearer123456 key={fake_key}")
            tail = log.read_tail(64 * 1024)
            self.assertNotIn(fake_key, tail)
            self.assertNotIn("supersecretbearer123456", tail)
            self.assertIn("[redacted]", tail)
            # Confirm rotation created backup file.
            self.assertTrue((Path(td) / "logs" / "chief.1.log").exists())

            old_val = os.environ.get("CHIEF_TEST_DUMMY_API_KEY")
            os.environ["CHIEF_TEST_DUMMY_API_KEY"] = fake_key
            try:
                report = build_diagnostic_report(
                    mode="dry-run",
                    provider="gemini",
                    model="gemini-3.8-flash",
                    key_env_names=("CHIEF_TEST_DUMMY_API_KEY", "CHIEF_MISSING_KEY"),
                    last_error=f"failed with {fake_key}",
                    log_tail=tail,
                )
            finally:
                if old_val is None:
                    os.environ.pop("CHIEF_TEST_DUMMY_API_KEY", None)
                else:
                    os.environ["CHIEF_TEST_DUMMY_API_KEY"] = old_val

            self.assertIn("CHIEF_TEST_DUMMY_API_KEY: saved", report)
            self.assertIn("CHIEF_MISSING_KEY: missing", report)
            self.assertNotIn(fake_key, report)


class TestExecutorGuards(unittest.TestCase):
    def test_chords_modifiers_and_release_all(self) -> None:
        self.assertFalse(check_key_chord(["win", "l"])[0])
        self.assertFalse(check_key_chord(["ctrl", "alt", "delete"])[0])
        self.assertTrue(check_key_chord(["ctrl", "s"])[0])

        self.assertFalse(check_modifiers_for_typing({"ctrl"})[0])
        self.assertFalse(check_modifiers_for_typing({"alt"})[0])
        self.assertTrue(check_modifiers_for_typing({"shift"})[0])

        calls = []
        released = release_all_inputs(release_fn=lambda kind, name: calls.append((kind, name)))
        self.assertIn("key:ctrl", released)
        self.assertIn("mouse:left", released)
        self.assertEqual(len(calls), len(released))

    def test_instant_command_routing(self) -> None:
        acts = route_instant_command("scroll down", frame_w=1920, frame_h=1080)
        self.assertIsNotNone(acts)
        self.assertEqual(acts[0]["do"], "scroll")
        self.assertLess(acts[0]["amount"], 0)

        tab = route_instant_command("next tab", frame_w=1920, frame_h=1080)
        self.assertEqual(tab, [{"do": "key", "keys": ["ctrl", "tab"]}])

        zoom = route_instant_command("zoom in", frame_w=1920, frame_h=1080)
        self.assertEqual(zoom, [{"do": "key", "keys": ["ctrl", "="]}])

        opn = route_instant_command("open notepad", frame_w=1920, frame_h=1080)
        self.assertEqual(opn, [{"do": "open", "name": "notepad"}])

        again = route_instant_command(
            "again", frame_w=1920, frame_h=1080, last_scroll=(100.0, 0, 360), now=105.0
        )
        self.assertEqual(again, [{"do": "scroll", "amount": -360}])

    def test_media_and_web_instant_commands(self) -> None:
        self.assertEqual(
            route_instant_command("play music", frame_w=1920, frame_h=1080),
            [{"do": "open", "name": "https://music.youtube.com"}],
        )
        self.assertEqual(
            route_instant_command("play musuc from youtube", frame_w=1920, frame_h=1080),
            [{"do": "open", "name": "https://music.youtube.com"}],
        )
        self.assertEqual(
            route_instant_command("play lofi on spotify", frame_w=1920, frame_h=1080),
            [{"do": "open", "name": "https://open.spotify.com/search/lofi"}],
        )
        self.assertEqual(
            route_instant_command("search google for python", frame_w=1920, frame_h=1080),
            [{"do": "open", "name": "https://www.google.com/search?q=python"}],
        )
        self.assertEqual(
            route_instant_command("open youtube", frame_w=1920, frame_h=1080),
            [{"do": "open", "name": "https://www.youtube.com"}],
        )
        self.assertEqual(
            route_instant_command("play telugu songs from youtbe", frame_w=1920, frame_h=1080),
            [{"do": "open", "name": "https://www.youtube.com/results?search_query=telugu+songs"}],
        )


class TestModelResilience(unittest.TestCase):
    def test_retry_and_failover_on_503(self) -> None:
        calls: list[str] = []
        switches: list[tuple[str, str, str]] = []
        sleeps: list[float] = []

        def fake_call(model: str):
            calls.append(model)
            if model == "gemini-3.8-flash":
                raise RuntimeError("503 UNAVAILABLE: high demand")
            return f"ok:{model}"

        res, used = generate_with_fallback(
            fake_call,
            "gemini-3.8-flash",
            fallback_models=("gemini-3.8-flash", "gemini-3.7-flash"),
            retries_per_model=1,
            backoff_s=0.5,
            on_switch=lambda old, new, reason: switches.append((old, new, reason)),
            sleep_fn=sleeps.append,
        )
        self.assertEqual(res, "ok:gemini-3.7-flash")
        self.assertEqual(used, "gemini-3.7-flash")
        self.assertEqual(calls, ["gemini-3.8-flash", "gemini-3.8-flash", "gemini-3.7-flash"])
        self.assertEqual(sleeps, [0.5])
        self.assertEqual(len(switches), 1)
        self.assertEqual(switches[0][1], "gemini-3.7-flash")

    def test_immediate_failover_on_404(self) -> None:
        calls: list[str] = []

        def fake_call(model: str):
            calls.append(model)
            if model == "missing-model":
                raise RuntimeError("404 NOT_FOUND: model not found")
            return "recovered"

        res, used = generate_with_fallback(
            fake_call,
            "missing-model",
            fallback_models=("gemini-3.6-flash",),
            retries_per_model=2,
            sleep_fn=lambda _s: self.fail("should not sleep on 404"),
        )
        self.assertEqual((res, used), ("recovered", "gemini-3.6-flash"))
        self.assertEqual(calls, ["missing-model", "gemini-3.6-flash"])

    def test_abort_event_stops_immediately(self) -> None:
        import threading

        evt = threading.Event()
        evt.set()
        with self.assertRaises(RuntimeError):
            generate_with_fallback(lambda _m: "never", "gemini-3.8-flash", abort_event=evt)

    def test_non_transient_error_raises_immediately(self) -> None:
        calls: list[str] = []

        def fake_call(model: str):
            calls.append(model)
            raise ValueError("401 UNAUTHENTICATED: invalid API key")

        with self.assertRaises(ValueError):
            generate_with_fallback(
                fake_call,
                "gemini-3.8-flash",
                fallback_models=("gemini-3.7-flash",),
            )
        self.assertEqual(calls, ["gemini-3.8-flash"])

    def test_build_model_chain_deduplicates(self) -> None:
        self.assertIn("gemini-4-hydrogen", DEFAULT_FALLBACK_MODELS)
        self.assertIn("gemini-4-hydrogen", build_model_chain("gemini-3.8-flash", DEFAULT_FALLBACK_MODELS))
        chain = build_model_chain("gemini-3.7-flash", ("gemini-3.8-flash", "gemini-3.7-flash", "gemini-2.5-flash"))
        self.assertEqual(chain, ["gemini-3.7-flash", "gemini-3.8-flash", "gemini-2.5-flash"])

    def test_zero_quota_detection_and_immediate_image_failover(self) -> None:
        err = RuntimeError(
            "429 RESOURCE_EXHAUSTED: Quota exceeded for metric generate_content_free_tier_requests, limit: 0"
        )
        self.assertTrue(is_zero_quota_error(err))
        self.assertFalse(is_zero_quota_error(RuntimeError("503 UNAVAILABLE: high demand")))

        calls: list[str] = []

        def fake_image_call(model: str):
            calls.append(model)
            if model != "gemini-2.5-flash-image":
                raise err
            return "image_bytes_ok"

        res, used = generate_with_fallback(
            fake_image_call,
            "gemini-nano-banana-2.1",
            fallback_models=DEFAULT_IMAGE_FALLBACK_MODELS,
            retries_per_model=2,
            sleep_fn=lambda _s: self.fail("should not sleep on limit: 0 free tier quota"),
        )
        self.assertEqual(res, "image_bytes_ok")
        self.assertEqual(used, "gemini-2.5-flash-image")
        self.assertEqual(calls, ["gemini-nano-banana-2.1", "gemini-3.1-flash-image", "gemini-2.5-flash-image"])


class TestOpenAIClient(unittest.TestCase):
    def test_build_openai_payload_text_and_image(self) -> None:
        self.assertTrue(is_openai_model("openai:gpt-4.1-mini"))
        self.assertFalse(is_openai_model("gemini-4-hydrogen"))

        text_payload = build_openai_payload("openai:gpt-4.1-mini", "sys", "hello")
        self.assertEqual(text_payload["model"], "gpt-4.1-mini")
        self.assertEqual(text_payload["response_format"], {"type": "json_object"})
        self.assertEqual(text_payload["messages"][1]["content"], "hello")

        img = Image.new("RGB", (64, 48), (120, 140, 160))
        img_payload = build_openai_payload("openai:gpt-4o", "sys", "see screen", image=img)
        parts = img_payload["messages"][1]["content"]
        self.assertIsInstance(parts, list)
        self.assertEqual(parts[0]["type"], "text")
        self.assertTrue(parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))

    def test_call_openai_json_success_and_missing_key(self) -> None:
        import io
        import json

        class _FakeResp:
            def __init__(self, body: bytes) -> None:
                self._buf = io.BytesIO(body)

            def read(self) -> bytes:
                return self._buf.read()

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        seen_auth: list[str] = []

        def fake_opener(req, timeout=0):
            seen_auth.append(req.headers.get("Authorization", ""))
            payload = {"choices": [{"message": {"content": '{"say":"ok","actions":[],"done":true}'}}]}
            return _FakeResp(json.dumps(payload).encode("utf-8"))

        out = call_openai_json(
            "openai:gpt-4.1-mini",
            system_instruction="sys",
            prompt="ping",
            api_key="sk-test-dummy-1234567890",
            opener=fake_opener,
        )
        self.assertEqual(json.loads(out)["say"], "ok")
        self.assertEqual(seen_auth, ["Bearer sk-test-dummy-1234567890"])

        with self.assertRaises(ValueError):
            call_openai_json("openai:gpt-4.1-mini", system_instruction="sys", prompt="ping", api_key="")

    def test_http_error_redacts_key_and_cross_provider_failover(self) -> None:
        import io
        import urllib.error

        secret_key = "sk-proj-fakeSecretKey1234567890"

        def failing_opener(req, timeout=0):
            err_body = io.BytesIO(f"429 quota exceeded for {secret_key}".encode("utf-8"))
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, err_body)

        with self.assertRaises(RuntimeError) as ctx:
            call_openai_json(
                "openai:gpt-4.1-mini",
                system_instruction="sys",
                prompt="ping",
                api_key=secret_key,
                opener=failing_opener,
            )
        self.assertNotIn(secret_key, str(ctx.exception))
        self.assertIn("429", str(ctx.exception))

        chain = build_provider_model_chain("openai:gpt-4.1-mini", has_gemini=True, has_openai=True)
        self.assertEqual(chain[0], "openai:gpt-4.1-mini")
        self.assertIn("gemini-4-hydrogen", chain)

        gem_only = build_provider_model_chain("gemini-4-hydrogen", has_gemini=True, has_openai=False)
        self.assertNotIn(DEFAULT_OPENAI_MODELS[0], gem_only)

        calls: list[str] = []

        def fake_multi(model: str):
            calls.append(model)
            if model.startswith("openai:"):
                raise RuntimeError("503 UNAVAILABLE: overloaded")
            return f"ok:{model}"

        res, used = generate_with_fallback(
            fake_multi,
            "openai:gpt-4.1-mini",
            fallback_models=chain,
            retries_per_model=0,
            sleep_fn=lambda _s: None,
        )
        self.assertEqual(used, "gemini-4-hydrogen")
        self.assertEqual(res, "ok:gemini-4-hydrogen")
        self.assertIn("openai:gpt-4.1-mini", calls)


class TestVoiceWake(unittest.TestCase):
    def test_autocorrect_and_parse_wake_command(self) -> None:
        self.assertEqual(autocorrect_voice_text("hey cheif open youtbe"), "hey chief open youtube")

        bare = parse_wake_command("chief")
        self.assertTrue(bare.triggered)
        self.assertTrue(bare.wake_only)
        self.assertEqual(bare.command, "")

        bare_hey = parse_wake_command("Hey Chief!")
        self.assertTrue(bare_hey.triggered)
        self.assertTrue(bare_hey.wake_only)

        typo_cmd = parse_wake_command("cheif open youtbe")
        self.assertTrue(typo_cmd.triggered)
        self.assertFalse(typo_cmd.wake_only)
        self.assertEqual(typo_cmd.command, "open youtube")

        hey_cmd = parse_wake_command("Hey Chief, play music")
        self.assertTrue(hey_cmd.triggered)
        self.assertEqual(hey_cmd.command, "play music")

        chef_cmd = parse_wake_command("chef scroll down")
        self.assertTrue(chef_cmd.triggered)
        self.assertEqual(chef_cmd.command, "scroll down")

        chatter = parse_wake_command("let us have lunch later")
        self.assertFalse(chatter.triggered)

    def test_wake_listener_state_machine(self) -> None:
        listener = ChiefWakeListener(tts=ChiefTTS(enabled=False), arm_window_s=8.0)

        # Random chatter ignored.
        self.assertEqual(listener.process_transcript("nice weather today", now=10.0), ("ignore", ""))

        # Bare wake arms follow-up window.
        ev, ack = listener.process_transcript("Chief", now=20.0)
        self.assertEqual(ev, "wake_ack")
        self.assertIn("listening", ack.lower())

        # Follow-up utterance inside 8s executes directly without repeating wake word.
        ev2, cmd2 = listener.process_transcript("open spotify", now=24.0)
        self.assertEqual((ev2, cmd2), ("command", "open spotify"))

        # Subsequent chatter after disarm is ignored again.
        self.assertEqual(listener.process_transcript("open notepad", now=25.0), ("ignore", ""))

        # Expired arm window ignores follow-up.
        listener.process_transcript("Hey Chief", now=100.0)
        self.assertEqual(listener.process_transcript("scroll down", now=115.0), ("ignore", ""))

        # One-shot wake + command.
        self.assertEqual(
            listener.process_transcript("Hey Chief play music", now=200.0),
            ("command", "play music"),
        )

        # Voice emergency stop.
        self.assertEqual(listener.process_transcript("chief stop", now=210.0), ("stop", ""))

    def test_transcribe_wav_openai_multipart_and_redaction(self) -> None:
        import io
        import json
        import urllib.error

        class _FakeResp:
            def __init__(self, body: bytes) -> None:
                self._buf = io.BytesIO(body)

            def read(self) -> bytes:
                return self._buf.read()

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        captured: list[tuple[str, bytes]] = []

        def ok_opener(req, timeout=0):
            captured.append((req.headers.get("Content-type", ""), req.data or b""))
            return _FakeResp(json.dumps({"text": "Hey Chief open YouTube"}).encode("utf-8"))

        txt = transcribe_wav_openai(
            b"RIFFdemoWAVE",
            api_key="sk-test-audio-key-123456",
            opener=ok_opener,
        )
        self.assertEqual(txt, "Hey Chief open YouTube")
        ctype, body = captured[0]
        self.assertIn("multipart/form-data; boundary=", ctype)
        self.assertIn(b"RIFFdemoWAVE", body)

        secret = "sk-proj-fakeAudioSecret987654"

        def err_opener(req, timeout=0):
            raise urllib.error.HTTPError(
                req.full_url,
                401,
                "Unauthorized",
                {},
                io.BytesIO(f"bad key {secret}".encode("utf-8")),
            )

        with self.assertRaises(RuntimeError) as ctx:
            transcribe_wav_openai(b"RIFFdemo", api_key=secret, opener=err_opener)
        self.assertNotIn(secret, str(ctx.exception))


class TestFourPillarsAndPositionalPlay(unittest.TestCase):
    def test_positional_songs_go_to_planner_and_named_songs_autoplay(self) -> None:
        import io

        router = FastRouter()
        for phrase in (
            "play the first song",
            "play 2nd video",
            "play the song at top right",
            "play this song",
            "open first link",
        ):
            self.assertTrue(has_positional_reference(phrase), phrase)
            dec = router.route(phrase, frame_w=1920, frame_h=1080)
            self.assertEqual(dec.kind, "planner", phrase)
            self.assertEqual(dec.hint, POSITIONAL_HINT)
            self.assertTrue(FastDecider.needs_planner(dec))

        # High-frequency shortcuts still route with zero model calls.
        dec_tab = router.route("new tab", frame_w=1920, frame_h=1080)
        self.assertEqual(dec_tab.kind, "instant")
        self.assertEqual(dec_tab.actions, [{"do": "key", "keys": ["ctrl", "t"]}])
        self.assertFalse(FastDecider.needs_planner(dec_tab))

        dec_mode = router.route("drive mode", frame_w=1920, frame_h=1080)
        self.assertEqual((dec_mode.kind, dec_mode.mode), ("mode", "drive"))

        # Direct YouTube watch?v=<id> autoplay resolution.
        class _FakeResp:
            def read(self) -> bytes:
                return b'{"videoId":"dQw4w9WgXcQ"}'

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        watch = resolve_youtube_watch_url("kesariya", opener=lambda _req, timeout=0: _FakeResp())
        self.assertEqual(watch, "https://www.youtube.com/watch?v=dQw4w9WgXcQ")

        # Falls back cleanly when offline.
        def _boom(_req, timeout=0):
            raise OSError("offline")

        fallback = resolve_youtube_watch_url("kesariya", opener=_boom)
        self.assertEqual(fallback, "https://www.youtube.com/results?search_query=kesariya")

    def test_streaming_incremental_parser_ndjson_and_array(self) -> None:
        # NDJSON line-by-line emits immediately before stream ends.
        p = IncrementalActionParser()
        ev1 = p.feed('{"say":"Clicking first song"}\n{"do":"click","x":300,"y":2')
        self.assertEqual(ev1, [{"say": "Clicking first song"}])
        ev2 = p.feed('00}\n{"done":true}\n')
        self.assertEqual(ev2, [{"do": "click", "x": 300, "y": 200}, {"done": True}])
        self.assertEqual(p.flush(), [])

        # Embedded JSON actions array emits each object as soon as it closes.
        p2 = IncrementalActionParser()
        a1 = p2.feed('{"say":"ok","actions":[{"do":"scroll","amount":-300},')
        self.assertEqual(a1, [{"do": "scroll", "amount": -300}])
        a2 = p2.feed('{"do":"click","x":100,"y":120}],"done":true}')
        self.assertEqual(a2, [{"do": "click", "x": 100, "y": 120}])

        # stream_plan_events fails over before first emitted event.
        def fake_stream(model: str):
            if model == "m1":
                raise RuntimeError("503 UNAVAILABLE")
            yield '{"do":"click","x":10,"y":20}\n'
            yield '{"done":true}\n'

        out = list(stream_plan_events(fake_stream, "m1", fallback_models=("m1", "m2")))
        self.assertEqual(out[0], ({"do": "click", "x": 10, "y": 20}, "m2"))
        self.assertEqual(out[1], ({"done": True}, "m2"))

    def test_settled_screen_monitor_and_vision_cache(self) -> None:
        f0 = Image.new("RGB", (320, 200), (10, 10, 10))
        f1 = Image.new("RGB", (320, 200), (200, 200, 200))
        seq = iter([f1, f1, f1, f1, f1, f1])
        clock = [0.0]

        def fake_sleep(dt: float) -> None:
            clock[0] += dt

        mon = SettledScreenMonitor(
            capture_fn=lambda: next(seq, f1),
            poll_hz=20.0,
            settle_ms=100.0,
            max_wait_ms=1000.0,
        )
        res = mon.wait_until_settled(f0, sleep_fn=fake_sleep, clock_fn=lambda: clock[0])
        self.assertTrue(res.changed_from_before)
        self.assertGreaterEqual(res.frames_checked, 2)
        self.assertLessEqual(res.settled_in_ms, 250.0)

        # VisionFrameCache omits unchanged image within 45s, resends after 45s or change.
        cache = VisionFrameCache(ttl_s=45.0)
        self.assertTrue(cache.should_send_image(f0, now=100.0)[0])
        send_again, age = cache.should_send_image(f0.copy(), now=120.0)
        self.assertFalse(send_again)
        self.assertAlmostEqual(age, 20.0)
        self.assertTrue(cache.should_send_image(f0.copy(), now=146.0)[0])
        self.assertTrue(cache.should_send_image(f1, now=147.0)[0])

    def test_verifier_and_settled_mcp_layer(self) -> None:
        img_a = Image.new("RGB", (320, 200), (10, 10, 10))
        img_b = Image.new("RGB", (320, 200), (220, 220, 220))
        before = ScreenState(img_a, "YouTube", False, None, img_a.size)
        after_same = ScreenState(img_a, "YouTube", False, None, img_a.size)
        after_changed = ScreenState(img_b, "Song Playing - YouTube", True, (0, 0, 320, 200), img_b.size)

        exp = default_expectation_for_action({"do": "click", "x": 300, "y": 250})
        fail_res = verify_state(exp, before, after_same, action={"do": "click", "x": 300, "y": 250})
        self.assertFalse(fail_res.ok)
        self.assertIsNotNone(fail_res.adjusted_action)
        self.assertEqual(fail_res.adjusted_action["y"], 262)

        ok_res = verify_state(exp, before, after_changed, action={"do": "click", "x": 300, "y": 250})
        self.assertTrue(ok_res.ok)

        # SettledDesktopLayer stops batch on no visible change.
        static_mon = SettledScreenMonitor(
            capture_fn=lambda: img_a, poll_hz=20.0, settle_ms=50.0, max_wait_ms=100.0
        )
        layer = SettledDesktopLayer(monitor=static_mon, window_title_fn=lambda: "YouTube")
        executed: list[dict] = []
        outcome = layer.settled_act(
            [{"do": "click", "x": 100, "y": 100}, {"do": "scroll", "amount": -300}],
            execute_fn=lambda a: executed.append(a),
            stop_on_no_change=True,
            allow_one_retry=True,
        )
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.completed_steps, 1)
        self.assertEqual(len(executed), 2)  # original + 1 adjusted retry; 2nd step skipped!
        self.assertEqual({t["name"] for t in MCP_TOOLS}, {"settled_observe", "settled_act", "settled_verify"})

    def test_mic_audio_watch(self) -> None:
        w = MicrophoneAudioWatch(warn_after_s=2.0, stop_after_s=12.0)
        w.start(0.0)
        self.assertEqual(w.check(1.0), "ok")
        self.assertEqual(w.check(2.1), "warn")
        # Auto-recovers when PCM resumes.
        w.on_pcm(3.0)
        self.assertEqual(w.check(3.5), "ok")
        self.assertEqual(w.check(15.5), "stop")

    def test_answer_card_state(self) -> None:
        card = AnswerCardState()
        card.show_answer("Done!")
        self.assertTrue(card.visible)
        self.assertEqual(card.actions, ["copy", "insert", "dismiss"])
        card.show_error("Timeout")
        self.assertTrue(card.is_error)
        self.assertIn("What happened", card.text)
        self.assertEqual(card.actions, ["copy_report", "dismiss"])
        card.dismiss()
        self.assertFalse(card.visible)


class TestChiefSourceAndHelpers(unittest.TestCase):
    def test_chief_parses_and_preserves_vector_helpers(self) -> None:
        src = (ROOT / "chief.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        defined = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))}
        for name in ("color", "at", "outline", "render", "Chief"):
            self.assertIn(name, defined)

        # Verify pure vector helpers execute identically when loaded without GUI deps.
        ns: dict = {}
        wanted = {"color", "at", "outline", "render"}
        mod_nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in wanted]
        import math
        ns.update({"math": math, "Image": Image, "ImageColor": __import__("PIL.ImageColor", fromlist=[""]), "ImageDraw": ImageDraw, "W": 800, "H": 500})
        exec(compile(ast.Module(body=mod_nodes, type_ignores=[]), "chief_helpers.py", "exec"), ns)
        img = ns["render"]([{"type": "circle", "x": 400, "y": 250, "r": 50, "color": "#ff0000", "fill": "#00ff00"}], 1.0)
        self.assertEqual(img.size, (800, 500))
        self.assertEqual(img.getpixel((400, 250)), (0, 255, 0))


if __name__ == "__main__":
    unittest.main()
