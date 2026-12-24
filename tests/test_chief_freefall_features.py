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
    AnswerCardState,
    AppNotesBridge,
    FrameGate,
    HistoryStore,
    MemoryStore,
    MicrophoneAudioWatch,
    RotatingScrubbedLog,
    ShareConsentStore,
    StepTiming,
    TaskRecord,
    build_diagnostic_report,
    build_model_chain,
    check_key_chord,
    check_modifiers_for_typing,
    check_secure_field_action,
    generate_with_fallback,
    is_point_inside_rects,
    is_zero_quota_error,
    mask_outside_app,
    mask_rects_black,
    release_all_inputs,
    route_instant_command,
    verify_private_frame,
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
