"""CHIEF 5.0 Phases 3–5 tests: 5-Lane Multitasking, Locks, Scheduler Loop, Live Bridge, Temporal Vision, Meeting & Smart Clipboard."""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path

from PIL import Image

from chief.contracts import ExecutionLane, ManagedTaskStatus, TaskPriority
from chief.input_broker import InputBroker, LowLevelDriver
from chief.live_bridge import LiveCapabilityError, LiveVoiceVisionBridge, inspect_live_capabilities, require_live_audio_support
from chief.live_vision import TemporalScreenTracker
from chief.macros import MacroRecorder
from chief.meeting import MeetingIntelligenceService
from chief.multitask import MultiTaskManager, ResourceLockManager, decompose_multitask_request
from chief.overlay import DesktopOverlayManager
from chief.perception import PerceptionService, WindowInfo
from chief.planner import ClosedLoopOrchestrator, TaskPlanner
from chief.policy import PolicyGate
from chief.session import SessionManager
from chief.skydive_extensions import WorkflowScheduler
from chief.smart_clipboard import SmartClipboardAssistant, classify_clipboard_content
from chief.tools import build_default_tool_registry
from chief.uia_adapter import UIAAdapter, UITreeSnapshot
from chief.verifier import PostconditionVerifier


class _SimpleDrv(LowLevelDriver):
    def size(self) -> tuple[int, int]:
        return (1920, 1080)

    def position(self) -> tuple[int, int]:
        return (0, 0)

    def move_to(self, x: int, y: int, duration: float = 0.0) -> None:
        pass

    def click(self, button: str = "left", clicks: int = 1) -> None:
        pass

    def paste_text(self, text: str) -> None:
        pass

    def release_all(self) -> int:
        return 0


class TestPhase17MultitaskSchedulerLiveClipboard(unittest.TestCase):
    def test_01_resource_locks_prevent_concurrent_desktop_and_file_edits(self) -> None:
        locks = ResourceLockManager()
        ok1, _ = locks.try_acquire("t1", ["desktop", "file:C:\\tmp\\report.docx"])
        self.assertTrue(ok1)
        ok2, blocked2 = locks.try_acquire("t2", ["file:c:/tmp/report.docx"])
        self.assertFalse(ok2)
        self.assertTrue(blocked2)
        locks.release("t1")
        self.assertTrue(locks.try_acquire("t2", ["file:C:\\tmp\\report.docx"])[0])

    def test_02_multitask_decomposition_parallel_lanes_and_single_desktop_owner(self) -> None:
        specs = decompose_multitask_request("Research electric cars, create a PowerPoint, organize Downloads and convert this CSV to Excel")
        self.assertGreaterEqual(len(specs), 4)
        lanes = {s["lane"] for s in specs}
        self.assertIn(ExecutionLane.RESEARCH, lanes)
        self.assertIn(ExecutionLane.DOC_GEN, lanes)
        self.assertIn(ExecutionLane.FILE_OPS, lanes)

        mgr = MultiTaskManager(max_background_workers=4)
        try:
            active_desk = {"cur": 0, "max": 0}
            desk_lock = threading.Lock()

            def _desk_job(task):
                with desk_lock:
                    active_desk["cur"] += 1
                    active_desk["max"] = max(active_desk["max"], active_desk["cur"])
                time.sleep(0.08)
                with desk_lock:
                    active_desk["cur"] -= 1
                return {"ok": True, "summary": f"done {task.task_id}"}

            t1 = mgr.submit(name="Desk 1", description="A", runner_fn=_desk_job, lane=ExecutionLane.DESKTOP_CONTROL)
            t2 = mgr.submit(name="Desk 2", description="B", runner_fn=_desk_job, lane=ExecutionLane.DESKTOP_CONTROL)
            t3 = mgr.submit(name="BG Research", description="R", runner_fn=lambda _t: {"ok": True, "summary": "researched"}, lane=ExecutionLane.RESEARCH)
            self.assertTrue(mgr.wait_all(timeout_s=5.0))
            self.assertEqual(active_desk["max"], 1)  # NEVER two concurrent desktop owners!
            self.assertEqual(t1.status, ManagedTaskStatus.COMPLETED)
            self.assertEqual(t2.status, ManagedTaskStatus.COMPLETED)
            self.assertEqual(t3.status, ManagedTaskStatus.COMPLETED)

            # All 9 filter views work
            for flt in ("all", "running", "queued", "background", "waiting_for_approval", "waiting_for_resource", "needs_attention", "completed", "failed"):
                self.assertIsInstance(mgr.list_tasks(flt), list)

            # Approval gating & priority control
            t_apr = mgr.submit(name="Send Email", description="send", runner_fn=lambda _t: {"ok": True}, lane=ExecutionLane.API_BG, requires_approval=True)
            self.assertEqual(t_apr.status, ManagedTaskStatus.WAITING_FOR_APPROVAL)
            self.assertTrue(mgr.approve(t_apr.task_id))
            self.assertTrue(mgr.prioritize(t_apr.task_id, TaskPriority.CRITICAL))
            self.assertTrue(mgr.wait_all(timeout_s=3.0))
            self.assertEqual(t_apr.status, ManagedTaskStatus.COMPLETED)
        finally:
            mgr.shutdown()

    def test_03_runtime_scheduler_persistence_and_background_loop(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            sm = SessionManager()
            pol = PolicyGate(sm)
            w = WindowInfo(hwnd=1, title="App", process_name="app.exe")
            perc = PerceptionService(uia_adapter=UIAAdapter(tree_provider=lambda _h: UITreeSnapshot(1, "App")), capture_fn=lambda: Image.new("RGB", (320, 200)), window_fn=lambda: w, ocr_fn=lambda _i: [])
            reg = build_default_tool_registry(session_mgr=sm, policy=pol, perception=perc, broker=InputBroker(sm, uia_adapter=perc.uia, driver=_SimpleDrv(), speed_profile="instant", held_modifiers_fn=lambda: set()), verifier=PostconditionVerifier(perc, top_windows_fn=lambda: [w]), workspace_root=base / "ws")
            orch = ClosedLoopOrchestrator(reg, TaskPlanner(reg))
            macros = MacroRecorder(base / "macros")
            state_file = base / "sched.json"
            sched = WorkflowScheduler(macros, orch, state_path=state_file)
            sched.schedule("job1", "demo_macro", delay_s=60.0)
            self.assertTrue(state_file.is_file())
            sched.start_loop(poll_interval_s=0.2, mode="dry-run")
            self.assertTrue(sched.is_loop_running())
            sched.stop_loop()
            self.assertFalse(sched.is_loop_running())

            # Reload from disk
            sched2 = WorkflowScheduler(macros, orch, state_path=state_file)
            self.assertEqual(len(sched2.list_jobs()), 1)

    def test_04_live_bridge_capability_guard_temporal_tracker_meeting_overlay_and_clipboard(self) -> None:
        # Text-only DeepSeek must NOT pretend to support live audio
        ds = inspect_live_capabilities("deepseek:deepseek-chat")
        self.assertFalse(ds["supported"])
        with self.assertRaises(LiveCapabilityError):
            require_live_audio_support("deepseek:deepseek-chat")
        self.assertTrue(inspect_live_capabilities("gemini-live:gemini-live-1")["supported"])

        bridge = LiveVoiceVisionBridge()
        self.assertTrue(bridge.can_start_preparation("open notepad and write"))
        self.assertFalse(bridge.can_start_preparation("delete permanent files"))
        self.assertFalse(bridge.may_execute_consequential(is_final_utterance=False, approved=True))

        # Temporal screen tracker
        w1 = WindowInfo(hwnd=1, title="Chrome - Loading", process_name="chrome.exe")
        perc = PerceptionService(uia_adapter=UIAAdapter(tree_provider=lambda _h: UITreeSnapshot(1, w1.title)), capture_fn=lambda: Image.new("RGB", (320, 200)), window_fn=lambda: w1, ocr_fn=lambda _i: [])
        tracker = TemporalScreenTracker()
        ev = tracker.push(perc.observe(include_screenshot=True, include_uia=True, run_ocr="never"), last_action="open chrome")
        self.assertTrue(ev["is_loading"])
        self.assertEqual(ev["caused_by"], "open chrome")

        # Meeting Intelligence consent gate
        mtg = MeetingIntelligenceService()
        self.assertFalse(mtg.analyze_transcript("Standup", "We agreed to ship Friday.", consent_granted=False)["ok"])
        ok_m = mtg.analyze_transcript("Standup", "We agreed to ship Friday. Action item: prepare demo slides.", attendees=["a@example.com"], consent_granted=True)
        self.assertTrue(ok_m["ok"])
        self.assertTrue(ok_m["follow_up_email_draft"]["requires_approval_to_send"])

        # 3-mode Overlay (`do_it_for_me`, `teach_me`, `watch_with_me`)
        sm = SessionManager()
        ov = DesktopOverlayManager(sm)
        self.assertEqual(ov.set_interaction_mode("watch_with_me"), "watch")
        sh = ov.watch_and_suggest("Pivot button visible", "Click Insert -> PivotTable")
        self.assertIn("WATCH:", sh.label)

        # Smart Clipboard
        sc = SmartClipboardAssistant()
        self.assertEqual(classify_clipboard_content("https://example.com"), "url")
        self.assertEqual(classify_clipboard_content("Name,Score\nA,10\nB,20"), "table")
        self.assertEqual(len(sc.table_to_json("Name,Score\nA,10\nB,20")), 2)
        self.assertFalse(sc.analyze("hello chief")["cloud_upload_permitted"])


if __name__ == "__main__":
    unittest.main()
