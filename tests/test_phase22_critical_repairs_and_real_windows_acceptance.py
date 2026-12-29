"""Phase 22 — Critical Bug Repairs & Real Windows Acceptance Suite (Phases 1–10).

Verifies every fix from the CHIEF 5.0 Critical Bug Fixes & Autonomous Execution Upgrade:
- Phase 1: Office & document intent precedence over artwork generation + compound workflows
- Phase 2–3: 7-source native Windows App Resolver (zero Google search fallback, strict APP_NOT_INSTALLED)
             + adaptive PID/window readiness polling with cancellation & HUD status messages
- Phase 4–5: Complete compound PowerPoint/Excel/Word workflows verified by IndependentQualityInspector
- Phase 6: Persistent 5-lane MultiTaskManager, background lane execution, same-file conflict warning (Test 9),
           natural-language pause/prioritize/resume (Test 6), concurrent research + file org (Test 4 & 5)
- Phase 7–8: DeepSeek Bearer sanitization, non-secret source diagnostics, 401/402/model_unavailable separation,
             V4 models (`deepseek-flash` vision, `deepseek-v4-pro` text-only guard)
- Phase 9–10: Unified MultiTaskManager on ChiefEngine + Double-Esc emergency stop cancellation (Test 10)
"""

from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from chief.app_launcher import (
    AppResolutionResult,
    launch_and_wait_ready,
    normalize_desktop_app_name,
    resolve_windows_app,
)
from chief.contracts import ExecutionLane, ManagedTaskStatus, TaskPriority
from chief.executor import ChiefEngine, _build_office_artifact, launch_app_detailed
from chief.multitask import MultiTaskManager
from chief.providers import (
    VisionCapabilityError,
    _call_openai_compat,
    get_model_capabilities,
    test_provider_connection,
)
from chief.router import extract_slide_count, route_step, split_commands
from chief.secret_vault import SecretVault, sanitize_api_key_input


class _FakeHTTPResp:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> "_FakeHTTPResp":
        return self

    def __exit__(self, *_a) -> None:
        return None


class _FakeProc:
    def __init__(self, pid: int = 4242, rc: int | None = None) -> None:
        self.pid = pid
        self._rc = rc

    def poll(self) -> int | None:
        return self._rc


class TestPhase22CriticalRepairs(unittest.TestCase):
    def test_01_phase1_office_intent_precedence_and_ambiguous_commands(self) -> None:
        # Office presentation prompts MUST NEVER be captured by image_generation
        pres_cases = [
            ("Create a presentation.", 6),
            ("Make a PowerPoint about artificial intelligence.", 6),
            ("Create 10 slides about electric vehicles.", 10),
            ("Open PowerPoint and make a presentation.", 6),
            ("Open PowerPoint desktop and create a five-slide presentation about renewable energy.", 5),
            ("make a presentation on enviroment pollution", 6),
        ]
        for cmd, expected_slides in pres_cases:
            parts = split_commands(cmd)
            self.assertEqual(len(parts), 1, f"Compound Office command should stay unified: {cmd!r} -> {parts}")
            r = route_step(parts[0])
            self.assertEqual(r.kind, "office", f"Expected office route for {cmd!r}, got {r}")
            self.assertEqual(r.hint, "powerpoint")
            self.assertEqual(r.intent_type, "office_presentation")
            self.assertEqual(r.slide_count, expected_slides)

        self.assertEqual(extract_slide_count("five-slide presentation"), 5)
        self.assertEqual(extract_slide_count("12 slides about robotics"), 12)

        # Excel & Word intents (standalone and compound)
        for cmd in (
            "Create an Excel dashboard.",
            "Open Excel and create a monthly expense tracker.",
            "Open Excel and create an expense tracking workbook.",
        ):
            parts = split_commands(cmd)
            self.assertEqual(len(parts), 1, f"Compound Excel command split unexpectedly: {parts}")
            r = route_step(parts[0])
            self.assertEqual(r.kind, "office")
            self.assertEqual(r.hint, "excel")
            self.assertEqual(r.intent_type, "office_spreadsheet")

        for cmd in (
            "Prepare a Word report.",
            "Open Word and create a professional project report.",
        ):
            parts = split_commands(cmd)
            self.assertEqual(len(parts), 1, f"Compound Word command split unexpectedly: {parts}")
            r = route_step(parts[0])
            self.assertEqual(r.kind, "office")
            self.assertEqual(r.hint, "word")
            self.assertEqual(r.intent_type, "office_document")

        # Artwork generation STILL routes cleanly to image_generation
        for cmd in (
            "Generate a beautiful landscape image.",
            "Create a cartoon illustration.",
            "Draw a futuristic robot.",
        ):
            r = route_step(cmd)
            self.assertEqual(r.kind, "art", f"Artwork misrouted for {cmd!r}: {r}")
            self.assertEqual(r.intent_type, "image_generation")

        # Desktop app launch vs browser vs file vs research vs multitask vs task control
        for cmd in ("Open PowerPoint.", "Open PowerPoint desktop.", "Open Spotify desktop."):
            r = route_step(cmd)
            self.assertEqual(r.kind, "instant")
            self.assertEqual(r.intent_type, "desktop_app_launch")
            self.assertTrue(r.actions[0].get("desktop_only"))

        r_web = route_step("Open YouTube in Chrome")
        self.assertEqual(r_web.intent_type, "browser_navigation")

        r_file = route_step("Open my Downloads folder")
        self.assertEqual(r_file.intent_type, "file_operation")

        r_res = route_step("Research electric vehicles")
        self.assertEqual(r_res.intent_type, "research_task")

        r_mt = route_step("Research electric vehicles while organizing my Downloads folder")
        self.assertEqual(r_mt.kind, "multitask")
        self.assertEqual(r_mt.intent_type, "multitask_parallel")

        r_tc = route_step("Pause research, prioritize the Excel task and then resume research")
        self.assertEqual(r_tc.kind, "task_control")
        self.assertEqual(r_tc.intent_type, "task_control")

    def test_02_phase2_and_phase3_app_resolver_and_adaptive_readiness(self) -> None:
        self.assertEqual(normalize_desktop_app_name("PowerPoint desktop app"), "PowerPoint")
        self.assertEqual(normalize_desktop_app_name("Spotify desktop"), "Spotify")

        # Unknown desktop app MUST return APP_NOT_INSTALLED and NEVER open Google/browser
        missing = resolve_windows_app("NonExistentAppXYZ999", check_running=False)
        self.assertFalse(missing.found)
        self.assertEqual(missing.error_code, "APP_NOT_INSTALLED")

        with patch("chief.executor._find_existing_app_window", return_value=None), patch(
            "chief.executor._open_url_in_chrome_or_browser"
        ) as mock_browser:
            ok1, code1 = launch_app_detailed("NonExistentAppXYZ999", desktop_only=True)
            ok2, code2 = launch_app_detailed("NonExistentAppXYZ999", desktop_only=False)
            self.assertFalse(ok1)
            self.assertEqual(code1, "APP_NOT_INSTALLED")
            self.assertFalse(ok2)
            self.assertEqual(code2, "APP_NOT_INSTALLED")
            mock_browser.assert_not_called()

        # Adaptive readiness polling emits HUD status sequence and focuses verified window
        fake_res = AppResolutionResult(
            found=True,
            app_name="PowerPoint",
            source="office_c2r",
            executable=r"C:\Program Files\Microsoft Office\root\Office16\POWERPNT.EXE",
            launch_args=(r"C:\Program Files\Microsoft Office\root\Office16\POWERPNT.EXE",),
            process_names=("POWERPNT.EXE",),
        )
        polls = {"n": 0}

        def _fake_finder(*, pid=0, process_names=(), title_hints=()):
            polls["n"] += 1
            if polls["n"] < 3:
                return 0, "", 0
            return 9001, "Presentation1 - PowerPoint", pid or 4242

        statuses: list[str] = []
        lres = launch_and_wait_ready(
            "PowerPoint",
            timeout_s=2.0,
            on_status=statuses.append,
            resolver_fn=lambda *_a, **_kw: fake_res,
            popen_fn=lambda _args: _FakeProc(pid=4242),
            window_finder=_fake_finder,
            focus_fn=lambda _hwnd: True,
            unresponsive_fn=lambda _hwnd: False,
        )
        self.assertTrue(lres.ok)
        self.assertEqual(lres.pid, 4242)
        self.assertEqual(lres.hwnd, 9001)
        self.assertTrue(lres.focused)
        self.assertEqual(statuses, ["Launching PowerPoint...", "Waiting for PowerPoint...", "PowerPoint ready."])

        # Cancellation during wait
        ev = threading.Event()
        ev.set()
        cres = launch_and_wait_ready("PowerPoint", cancel_event=ev, resolver_fn=lambda *_a, **_kw: fake_res)
        self.assertFalse(cres.ok)
        self.assertEqual(cres.error_code, "CANCELLED")

        # Unresponsive app detection
        ures = launch_and_wait_ready(
            "PowerPoint",
            timeout_s=1.0,
            resolver_fn=lambda *_a, **_kw: fake_res,
            popen_fn=lambda _args: _FakeProc(pid=4242),
            window_finder=lambda **_kw: (9002, "PowerPoint (Not Responding)", 4242),
            unresponsive_fn=lambda _hwnd: True,
        )
        self.assertFalse(ures.ok)
        self.assertEqual(ures.error_code, "UNRESPONSIVE")

        # Access denied detection
        def _deny(_args):
            raise PermissionError("blocked")

        ares = launch_and_wait_ready("PowerPoint", resolver_fn=lambda *_a, **_kw: fake_res, popen_fn=_deny)
        self.assertFalse(ares.ok)
        self.assertEqual(ares.error_code, "ACCESS_DENIED")

        # Bounded timeout detection
        tres = launch_and_wait_ready(
            "PowerPoint",
            timeout_s=0.32,
            resolver_fn=lambda *_a, **_kw: fake_res,
            popen_fn=lambda _args: _FakeProc(pid=4242),
            window_finder=lambda **_kw: (0, "", 0),
        )
        self.assertFalse(tres.ok)
        self.assertEqual(tres.error_code, "LAUNCH_TIMEOUT")

        # Real Windows native resolution for Notepad (always present on Windows)
        if os.name == "nt":
            np_res = resolve_windows_app("Notepad", check_running=False)
            self.assertTrue(np_res.found)
            self.assertIn("notepad", np_res.executable.lower())
            self.assertFalse(np_res.executable.lower().startswith("http"))

    def test_03_phase4_and_phase5_compound_office_pipeline_verification(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            p_res = _build_office_artifact("powerpoint", "renewable energy", slide_count=5, out_dir=tmp, open_file=False)
            self.assertTrue(p_res["ok"], p_res)
            self.assertEqual(p_res["slide_count"], 5)
            self.assertTrue(Path(p_res["path"]).is_file())

            x_res = _build_office_artifact("excel", "monthly expense tracker", out_dir=tmp, open_file=False)
            self.assertTrue(x_res["ok"], x_res)
            self.assertTrue(Path(x_res["path"]).is_file())

            w_res = _build_office_artifact("word", "professional project report", out_dir=tmp, open_file=False)
            self.assertTrue(w_res["ok"], w_res)
            self.assertTrue(Path(w_res["path"]).is_file())

        # Compound dry-run routes straight to office_generate with 5 slides (never stops at open PowerPoint)
        eng = ChiefEngine()
        res = eng.execute(
            "Open PowerPoint desktop and create a five-slide presentation about renewable energy.",
            mode="dry-run",
            provider="fake:demo",
        )
        self.assertTrue(res.ok)
        self.assertEqual(res.status, "done")
        self.assertEqual(len(res.steps), 1)
        self.assertIn("office_generate", res.steps[0].action_summary)
        self.assertIn("5 slides", res.answer)

    def test_04_phase6_multitasking_tests_4_5_6_9_and_background_mode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            state_file = tmp / "multitask_state.json"

            # TEST 4 & Background safety: focus-free multitask works in background mode, foreground desktop still fails closed!
            eng = ChiefEngine(workspace_root=tmp / "ws")
            try:
                bg_denied = eng.execute("open notepad", mode="background", provider="fake:demo")
                self.assertEqual(bg_denied.status, "denied")

                bg_ok = eng.execute(
                    "Research electric vehicles while organizing my Downloads folder",
                    mode="background",
                    provider="fake:demo",
                )
                self.assertTrue(bg_ok.ok, bg_ok.error)
                self.assertEqual(bg_ok.status, "done", bg_ok.error)
                self.assertIn("[completed]", bg_ok.answer)
            finally:
                eng.multitask.shutdown(wait=True)

            # TEST 5 & Persistence + Duplicate detection + Reorder + TEST 6 (Pause / Prioritize / Resume)
            mgr = MultiTaskManager(max_background_workers=2, state_path=state_file)
            try:
                gate = threading.Event()
                # Occupy both workers with gated jobs so queued jobs stay inspectable for pause/prioritize/resume
                mgr.submit(name="Hold-1", description="hold 1", lane=ExecutionLane.API_BG, runner_fn=lambda _t: (gate.wait(3.0), {"ok": True})[1])
                mgr.submit(name="Hold-2", description="hold 2", lane=ExecutionLane.API_BG, runner_fn=lambda _t: (gate.wait(3.0), {"ok": True})[1])

                t_res = mgr.submit(
                    name="Research: electric vehicles",
                    description="research electric vehicles",
                    lane=ExecutionLane.RESEARCH,
                    priority=TaskPriority.NORMAL,
                    runner_fn=lambda _t: {"ok": True, "summary": "research done"},
                )
                t_xl = mgr.submit(
                    name="Excel Dashboard: expense tracker",
                    description="analyze csv and create excel workbook",
                    lane=ExecutionLane.DOC_GEN,
                    priority=TaskPriority.LOW,
                    runner_fn=lambda _t: {"ok": True, "summary": "excel done"},
                )
                # Duplicate active detection
                dup = mgr.find_duplicate_active("research electric vehicles")
                self.assertIsNotNone(dup)
                self.assertEqual(dup.task_id, t_res.task_id)

                # TEST 6 natural-language queue control
                outs = mgr.handle_control_command("Pause research, prioritize the Excel task and then resume research")
                self.assertEqual(len(outs), 3)
                self.assertIn("Paused", outs[0])
                self.assertIn("Prioritized", outs[1])
                self.assertIn("Resumed", outs[2])
                self.assertEqual(t_xl.priority, TaskPriority.HIGH)
                self.assertTrue(mgr.reorder(t_xl.task_id, 0))

                gate.set()
                self.assertTrue(mgr.wait_all(timeout_s=5.0))
                self.assertEqual(t_res.status, ManagedTaskStatus.COMPLETED)
                self.assertEqual(t_xl.status, ManagedTaskStatus.COMPLETED)
                self.assertTrue(state_file.is_file())
            finally:
                mgr.shutdown(wait=True)

            # Persistence recovery check
            mgr_reloaded = MultiTaskManager(state_path=state_file)
            try:
                recovered = mgr_reloaded.recovered_checkpoints()
                self.assertGreaterEqual(len(recovered), 4)
            finally:
                mgr_reloaded.shutdown(wait=True)

            # TEST 9: Two tasks modifying the exact same output file trigger resource conflict warning & serialize safely
            mgr9 = MultiTaskManager(max_background_workers=3)
            try:
                overlap = {"active": 0, "max_active": 0}
                olock = threading.Lock()
                same_target = f"file:{tmp / 'shared_report.docx'}"

                def _write_shared(_t):
                    with olock:
                        overlap["active"] += 1
                        overlap["max_active"] = max(overlap["max_active"], overlap["active"])
                    time.sleep(0.18)
                    with olock:
                        overlap["active"] -= 1
                    return {"ok": True, "output_files": [str(tmp / "shared_report.docx")]}

                a = mgr9.submit(name="Writer A", description="write shared A", lane=ExecutionLane.DOC_GEN, required_resources=[same_target], runner_fn=_write_shared)
                b = mgr9.submit(name="Writer B", description="write shared B", lane=ExecutionLane.DOC_GEN, required_resources=[same_target], runner_fn=_write_shared)
                self.assertTrue(mgr9.wait_all(timeout_s=5.0))
                self.assertEqual(a.status, ManagedTaskStatus.COMPLETED)
                self.assertEqual(b.status, ManagedTaskStatus.COMPLETED)
                self.assertEqual(overlap["max_active"], 1, "Same output file was edited concurrently!")
                self.assertTrue(
                    any("Resource conflict warning" in lg for lg in b.logs) or any("Resource conflict warning" in lg for lg in a.logs),
                    f"Expected Resource conflict warning log, got a={a.logs}, b={b.logs}",
                )
            finally:
                mgr9.shutdown(wait=True)

    def test_05_phase7_and_phase8_deepseek_vault_precedence_and_v4_models(self) -> None:
        self.assertEqual(sanitize_api_key_input("Bearer sk-validtestkey123456"), "sk-validtestkey123456")
        self.assertEqual(sanitize_api_key_input("<sk-validtestkey123456>"), "sk-validtestkey123456")
        self.assertEqual(sanitize_api_key_input('"sk-validtestkey123456"'), "sk-validtestkey123456")

        with tempfile.TemporaryDirectory() as td:
            vault = SecretVault(Path(td) / "secrets.dpapi", use_wincred=False)
            ok, src = vault.save_key("deepseek", "Bearer sk-initialvalidkey9999")
            self.assertTrue(ok)
            self.assertEqual(src, "dpapi")

            diag = vault.diagnose_credential_sources("deepseek")
            self.assertTrue(diag["configured"])
            self.assertEqual(diag["active_source"], "dpapi")
            self.assertNotIn("sk-initialvalidkey9999", json.dumps(diag))

            # Failed validation preserves previous key
            rep_fail = vault.replace_key_verified("deepseek", "sk-badcandidatekey9999", lambda _k: {"ok": False, "error": "HTTP 401 Authentication Fails"})
            self.assertFalse(rep_fail["ok"])
            self.assertTrue(rep_fail["preserved_previous"])
            self.assertEqual(vault.get_key("deepseek", include_env=False)[0], "sk-initialvalidkey9999")

            # Successful validation swaps cleanly
            rep_ok = vault.replace_key_verified("deepseek", "Bearer sk-freshvalidkey8888", lambda _k: {"ok": True})
            self.assertTrue(rep_ok["ok"])
            self.assertEqual(vault.get_key("deepseek", include_env=False)[0], "sk-freshvalidkey8888")

            # Distinguish HTTP 401 auth_error, HTTP 402 billing_error, model_unavailable, and connected
            def _open_401(_req, timeout=12.0):
                raise urllib.error.HTTPError(
                    "https://api.deepseek.com/models",
                    401,
                    "Unauthorized",
                    hdrs={},
                    fp=io.BytesIO(b'{"error":{"message":"Authentication Fails","type":"authentication_error"}}'),
                )

            r401 = test_provider_connection("deepseek", model="deepseek-flash", api_key="sk-invalidkey123456", opener=_open_401, vault=vault)
            self.assertFalse(r401["ok"])
            self.assertEqual(r401["status"], "auth_error")

            def _open_402(_req, timeout=12.0):
                raise urllib.error.HTTPError(
                    "https://api.deepseek.com/models",
                    402,
                    "Payment Required",
                    hdrs={},
                    fp=io.BytesIO(b'{"error":{"message":"Insufficient Balance","type":"insufficient_balance"}}'),
                )

            r402 = test_provider_connection("deepseek", model="deepseek-flash", api_key="sk-zerobalance123456", opener=_open_402, vault=vault)
            self.assertFalse(r402["ok"])
            self.assertEqual(r402["status"], "billing_error")

            def _open_v4_models(_req, timeout=12.0):
                return _FakeHTTPResp({"data": [{"id": "deepseek-flash"}, {"id": "deepseek-v4-pro"}]})

            r_miss = test_provider_connection("deepseek", model="deepseek-chat", api_key="sk-freshvalidkey8888", opener=_open_v4_models, vault=vault)
            self.assertFalse(r_miss["ok"])
            self.assertEqual(r_miss["status"], "model_unavailable")
            self.assertEqual(r_miss["suggested_model"], "deepseek-flash")

            r_ok = test_provider_connection("deepseek", model="deepseek-flash", api_key="sk-freshvalidkey8888", opener=_open_v4_models, vault=vault)
            self.assertTrue(r_ok["ok"])
            self.assertEqual(r_ok["status"], "connected")

        # V4 capability guards: deepseek-flash supports vision; deepseek-v4-pro blocks images
        self.assertTrue(get_model_capabilities("deepseek:deepseek-flash").vision)
        self.assertFalse(get_model_capabilities("deepseek:deepseek-v4-pro").vision)
        with self.assertRaises(VisionCapabilityError):
            _call_openai_compat(
                "deepseek",
                "https://api.deepseek.com",
                "deepseek-v4-pro",
                "sys",
                "describe screen",
                Image.new("RGB", (64, 64), (10, 20, 30)),
                "sk-freshvalidkey8888",
            )

    def test_06_phase9_and_phase10_unified_engine_and_double_esc_test10(self) -> None:
        released = {"count": 0}
        with tempfile.TemporaryDirectory() as td:
            eng = ChiefEngine(workspace_root=Path(td) / "ws")
            eng.session_mgr.stop_controller.set_release_handler(
                lambda: (released.__setitem__("count", released["count"] + 1) or 2)
            )
            try:
                started = threading.Event()
                stopped_inside = threading.Event()

                def _long_job(t):
                    started.set()
                    for _ in range(40):
                        if t.cancel_token.is_cancelled:
                            stopped_inside.set()
                            return {"ok": False, "error": "cancelled"}
                        time.sleep(0.05)
                    return {"ok": True}

                mt = eng.multitask.submit(
                    name="Long Running Workflow",
                    description="long background research workflow",
                    lane=ExecutionLane.RESEARCH,
                    runner_fn=_long_job,
                )
                self.assertTrue(started.wait(2.0))

                # TEST 10: Double-Esc triggers immediate emergency_stop across SessionManager + MultiTaskManager
                self.assertFalse(eng.session_mgr.stop_controller.record_escape_press())
                self.assertTrue(eng.session_mgr.stop_controller.record_escape_press())
                self.assertTrue(stopped_inside.wait(2.0), "Double-Esc did not propagate cancellation to running MultiTaskManager job!")
                self.assertTrue(eng.abort_event.is_set())
                self.assertGreaterEqual(released["count"], 1)
                self.assertEqual(mt.status, ManagedTaskStatus.CANCELLED)
            finally:
                eng.multitask.shutdown(wait=True)


if __name__ == "__main__":
    unittest.main()
