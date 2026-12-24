"""P0.6 — Documented Safety & Privacy Parity Audit Matrix.

Verifies every mandatory Chief/Freefall security and privacy invariant offline:
1. Consent required before Frame 1 & invalidated on provider change
2. Password-manager + `--exclude-app` black-out masking
3. Private One-App Mode isolation (`lit_outside_rects` == 0) + out-of-bounds click block + fail-closed empty rects
4. Secure-field fail-closed guard (`check_secure_field_action`)
5. Dangerous system-chord blocking & modifier-held typing block
6. Touch-to-Pause physical pointer interrupt (`standard` vs `assistive` tolerance) & `release_all_inputs`
7. Typed-text redaction on disk (`[typed N chars: ...]`, Replay disabled) & zero secrets in logs/telemetry
8. Local-Only Voice loopback privacy lock (blocks non-loopback hosts, HTTP redirects, and cloud Live mode)
"""

from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT / "src"), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from chief_app import (
    ChiefTTS,
    HistoryStore,
    LiveDuplexController,
    LocalVoicePrivacyError,
    OptInTelemetryStore,
    RotatingScrubbedLog,
    ShareConsentStore,
    StepTiming,
    TaskRecord,
    TouchInterruptGuard,
    apply_privacy_masks,
    build_diagnostic_report,
    check_key_chord,
    check_modifiers_for_typing,
    check_secure_field_action,
    is_point_inside_rects,
    release_all_inputs,
    transcribe_local_only,
    verify_local_stt_loopback,
    verify_private_frame,
)
from freefall import typed_text


class TestSafetyPrivacyAuditMatrix(unittest.TestCase):
    def tearDown(self) -> None:
        typed_text.forget_all()

    def test_01_consent_required_before_first_frame_and_reasks_on_provider_switch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            consent = ShareConsentStore(Path(td) / "consent.json")
            self.assertFalse(consent.is_accepted(["openai:gpt-4.1-mini"]))
            consent.accept(["openai:gpt-4.1-mini"])
            self.assertTrue(consent.is_accepted(["openai:gpt-4.1-mini"]))
            # Switching to Anthropic or OpenRouter MUST re-require consent before sending any frame.
            self.assertFalse(consent.is_accepted(["anthropic:claude-sonnet-4-5"]))
            self.assertFalse(consent.is_accepted(["openrouter:google/gemini-2.5-flash"]))

    def test_02_password_managers_and_exclude_apps_masked_black(self) -> None:
        frame = Image.new("RGB", (500, 400), (230, 230, 230))
        masked, _ = apply_privacy_masks(
            frame,
            mask_passwords=True,
            pw_rects_override=[(20, 20, 120, 90)],
            exclude_rects_override=[(300, 200, 140, 100)],
        )
        self.assertEqual(masked.getpixel((50, 50)), (0, 0, 0))
        self.assertEqual(masked.getpixel((350, 240)), (0, 0, 0))
        self.assertEqual(masked.getpixel((200, 150)), (230, 230, 230))

    def test_03_private_one_app_isolation_and_fail_closed(self) -> None:
        frame = Image.new("RGB", (500, 400), (240, 240, 240))
        target_rects = [(100, 100, 180, 140)]
        masked, rects = apply_privacy_masks(
            frame,
            mask_passwords=False,
            private_app="Notepad",
            app_rects_override=target_rects,
        )
        self.assertEqual(rects, target_rects)
        ok, frac = verify_private_frame(masked, target_rects)
        self.assertTrue(ok)
        self.assertEqual(frac, 0.0)
        self.assertTrue(is_point_inside_rects(150, 150, target_rects))
        self.assertFalse(is_point_inside_rects(20, 20, target_rects))

        # Fail closed: if target app has no visible windows, entire frame is black.
        closed_frame, _ = apply_privacy_masks(
            frame, mask_passwords=False, private_app="MissingApp", app_rects_override=[]
        )
        self.assertEqual(closed_frame.getpixel((250, 200)), (0, 0, 0))

    def test_04_secure_field_and_chord_and_modifier_guards(self) -> None:
        self.assertFalse(check_secure_field_action({"do": "type", "text": "x"}, focused_is_password=True)[0])
        self.assertFalse(check_secure_field_action({"do": "key", "keys": ["enter"]}, focused_is_password=True)[0])
        self.assertFalse(check_secure_field_action({"do": "type", "text": "x"}, focused_is_password=None, strict=True)[0])
        self.assertFalse(check_key_chord(["win", "l"])[0])
        self.assertFalse(check_key_chord(["ctrl", "alt", "del"])[0])
        self.assertFalse(check_modifiers_for_typing({"ctrl"})[0])
        self.assertFalse(check_modifiers_for_typing({"alt"})[0])

    def test_05_touch_interrupt_guard_and_input_release(self) -> None:
        pos = [100, 100]
        guard_std = TouchInterruptGuard(tolerance="standard", cursor_fn=lambda: (pos[0], pos[1]))
        guard_std.arm_at_current()
        pos[0] = 115  # 15px drift <= 28px standard tolerance
        self.assertFalse(guard_std.check_interrupted()[0])
        pos[0] = 160  # 60px physical user move > 28px -> pauses Drive mode!
        tripped, reason = guard_std.check_interrupted()
        self.assertTrue(tripped)
        self.assertIn("paused", reason.lower())

        # Assistive tolerance (90px) accommodates 60px tremor without false pause.
        pos = [100, 100]
        guard_ast = TouchInterruptGuard(tolerance="assistive", cursor_fn=lambda: (pos[0], pos[1]))
        guard_ast.arm_at_current()
        pos[0] = 160
        self.assertFalse(guard_ast.check_interrupted()[0])

        released = release_all_inputs(release_fn=lambda _k, _n: None)
        self.assertGreaterEqual(len(released), 6)

    def test_06_zero_secrets_or_typed_text_on_disk_and_telemetry_off_by_default(self) -> None:
        api_secret = "sk-" + "proj-fakeAuditRedactionFixture1234"
        typed_secret = "CorrectHorseBatteryStaple42!"
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            log = RotatingScrubbedLog(base / "logs")
            hist = HistoryStore(base / "history.json")
            tel = OptInTelemetryStore(base)

            # Telemetry MUST default to OFF.
            self.assertFalse(tel.enabled)

            step = hist.make_step({"do": "type", "text": typed_secret, "kind": "password"}, timing=StepTiming(see_ms=5))
            rec = hist.append(
                TaskRecord(
                    id="audit1",
                    created_at="2026-12-24T12:00:00+00:00",
                    title=f"type {typed_secret}",
                    mode="drive",
                    status="done",
                    error=f"auth failed Bearer {api_secret}",
                    steps=[step],
                )
            )
            self.assertTrue(rec.title_is_redacted)
            self.assertFalse(hist.can_replay(rec))

            log.write(f"Header Authorization: Bearer {api_secret} typed={typed_secret}")
            tel.record_run_step(
                "runaudit",
                command=f'type "{typed_secret}" key={api_secret}',
                mode="dry-run",
                status="ok",
                timing=StepTiming(see_ms=4.0, think_ms=12.0),
                provider="openai:gpt-4.1-mini",
            )
            self.assertFalse((base / "telemetry-events.jsonl").exists())

            report = build_diagnostic_report(
                last_error=f"key={api_secret} pw={typed_secret}",
                log_tail=log.read_tail(),
            )

            # Scan every byte written anywhere in `td` + diagnostic report: zero leaks!
            for f in base.rglob("*"):
                if f.is_file():
                    content = f.read_text(encoding="utf-8", errors="replace")
                    self.assertNotIn(api_secret, content, f"API key leaked in {f}")
                    self.assertNotIn(typed_secret, content, f"Typed secret leaked in {f}")
            self.assertNotIn(api_secret, report)
            self.assertNotIn(typed_secret, report)

    def test_07_local_only_voice_blocks_external_hosts_redirects_and_cloud_live(self) -> None:
        # Non-loopback host MUST raise LocalVoicePrivacyError immediately.
        with self.assertRaises(LocalVoicePrivacyError):
            verify_local_stt_loopback("https://api.openai.com/v1/audio/transcriptions")
        with self.assertRaises(LocalVoicePrivacyError):
            transcribe_local_only(b"RIFF", stt_url="https://evil.example.com/stt", windows_fallback=False)

        # Redirect from 127.0.0.1 to an external host MUST be blocked by _NoRedirectHandler.
        from chief_app.local_voice import _NoRedirectHandler

        handler = _NoRedirectHandler()
        req = urllib.request.Request("http://127.0.0.1:8080/inference")
        with self.assertRaises(LocalVoicePrivacyError):
            handler.redirect_request(req, io.BytesIO(), 302, "Found", {}, "https://external.example.com/steal")

        # Cloud Live mode MUST be refused when local_voice_only=True.
        duplex = LiveDuplexController(
            tts=ChiefTTS(enabled=False),
            capture_fn=lambda: Image.new("RGB", (64, 64)),
            local_voice_only=True,
        )
        with self.assertRaises(LocalVoicePrivacyError):
            duplex.start(cloud_live_requested=True)


if __name__ == "__main__":
    unittest.main()
