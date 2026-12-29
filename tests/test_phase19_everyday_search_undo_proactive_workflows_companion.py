"""CHIEF 5.0 Phases 7–10 tests: Everyday Assistant, Universal Search, Undo Center, Proactive, Workflow Builder, 9 Specialists, Companion & Observability."""

from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from chief.agents.supervisor import DEFAULT_SPECIALISTS
from chief.companion import CompanionAccessService
from chief.everyday import EverydayAssistant
from chief.memory_engine import ScopedMemoryEngine
from chief.observability import ObservabilityTracker
from chief.proactive import ProactiveAssistant
from chief.undo_center import UndoRecoveryCenter
from chief.universal_search import UniversalSearchEngine
from chief.workflow_builder import VisualWorkflow, WorkflowEdge, WorkflowNode


class TestPhase19EverydaySearchUndoProactiveWorkflowsCompanion(unittest.TestCase):
    def test_01_everyday_planner_study_budget_batch_rename_and_zip_slip_block(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ea = EverydayAssistant(data_dir=root / "data")
            todo = ea.add_todo("Revise AI notes", priority="high")
            self.assertEqual(len(ea.list_todos()), 1)
            self.assertTrue(ea.complete_todo(todo["id"]))
            self.assertEqual(len(ea.list_todos()), 0)
            note = ea.add_note("Lecture 1", "Transformers: Attention-based sequence modeling")
            self.assertEqual(len(ea.list_notes("Transformers")), 1)
            ea.add_subscription("Cloud", 9.99, "2027-01-15")
            self.assertEqual(len(ea.daily_agenda()["subscriptions"]), 1)

            cards = ea.generate_flashcards("ML", "Gradient Descent: Iterative optimization algorithm")
            self.assertEqual(len(cards), 1)
            self.assertEqual(len(ea.generate_quiz("ML", "Bias: Systematic error")), 1)
            self.assertEqual(len(ea.build_study_schedule(["Math", "AI"], hours_per_day=4.0)), 2)
            rows = ea.build_budget_rows([("Salary", 1000, "income"), ("Rent", 400, "expense")])
            self.assertEqual(rows[-1][1], 600.0)

            # Batch rename + Zip + Zip-Slip block
            src = root / "files"
            src.mkdir()
            (src / "a.txt").write_text("one", encoding="utf-8")
            (src / "b.txt").write_text("two", encoding="utf-8")
            plan = ea.batch_rename_preview(src, "doc")
            self.assertEqual(ea.batch_rename_apply(plan), 2)
            z = ea.create_zip(src, root / "out.zip")
            self.assertTrue(z["ok"] and z["files_archived"] == 2)
            ext_ok = ea.safe_extract_zip(root / "out.zip", root / "extracted")
            self.assertTrue(ext_ok["ok"])

            evil_zip = root / "evil.zip"
            with zipfile.ZipFile(evil_zip, "w") as zf:
                zf.writestr("../escape.txt", "bad")
            self.assertFalse(ea.safe_extract_zip(evil_zip, root / "safe_dest")["ok"])

    def test_02_universal_search_and_undo_recovery_center(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "plan.md").write_text("CHIEF electric car research brief", encoding="utf-8")
            mem = ScopedMemoryEngine(ws / "mem.dpapi", opt_in=True)
            mem.remember("ev_brand", "Electric cars comparison preferred", scope="profile", user_approved=True)
            us = UniversalSearchEngine(roots=[ws], memory=mem)
            hits = us.search("electric")
            self.assertGreaterEqual(len(hits), 2)
            self.assertTrue({h["source"] for h in hits} >= {"file", "memory"})

            uc = UndoRecoveryCenter(ws)
            irreversible = uc.record_action("send_mail", "ops@example.com")
            self.assertFalse(irreversible["reversible"])
            reversible = uc.record_action("write_workspace_doc", "plan.md")
            self.assertTrue(reversible["reversible"])

    def test_03_proactive_assistant_and_visual_workflow_builder(self) -> None:
        pa = ProactiveAssistant(enabled=True, low_battery_pct=20, low_disk_free_gb=15.0)
        props = pa.evaluate({"battery_percent": 15, "battery_plugged": False, "disk_free_gb": 8.0}, expected_project_files=["C:/does_not_exist_999.docx"], upcoming_deadlines=[{"title": "Submit report", "due": "tomorrow"}])
        self.assertEqual(len(props), 4)
        self.assertTrue(all(not p["auto_executed"] for p in props))

        wf = VisualWorkflow(
            "wf_1",
            "Research & Verify",
            nodes=[
                WorkflowNode("n1", "trigger", "Start"),
                WorkflowNode("n2", "ai_reasoning", "Research"),
                WorkflowNode("n3", "office", "Build PPTX"),
                WorkflowNode("n4", "verification", "Inspect"),
            ],
            edges=[WorkflowEdge("n1", "n2"), WorkflowEdge("n2", "n3"), WorkflowEdge("n3", "n4")],
        )
        self.assertTrue(wf.validate()[0])
        self.assertTrue(wf.dry_run_trace()["ok"])
        wf_rt = VisualWorkflow.from_json(wf.to_json())
        self.assertEqual(len(wf_rt.nodes), 4)

        cyclic = VisualWorkflow("wc", "Cycle", nodes=[WorkflowNode("a", "trigger", "A"), WorkflowNode("b", "wait", "B")], edges=[WorkflowEdge("a", "b"), WorkflowEdge("b", "a")])
        self.assertFalse(cyclic.validate()[0])

    def test_04_nine_specialists_companion_access_and_observability(self) -> None:
        for role in ("research", "coding", "browser", "files", "word", "excel", "powerpoint", "data_analyst", "desktop_control"):
            self.assertIn(role, DEFAULT_SPECIALISTS)
        # Only desktop_control specialist may invoke pointer clicks/typing
        for role, prof in DEFAULT_SPECIALISTS.items():
            if role != "desktop_control":
                self.assertNotIn("click_element", prof.allowed_tools)
                self.assertNotIn("type_text", prof.allowed_tools)

        comp = CompanionAccessService()
        self.assertFalse(comp.pair_device("phone1", scopes=["desktop_control"])["ok"])
        paired = comp.pair_device("phone1", scopes=["status", "pause", "emergency_stop"])
        self.assertTrue(paired["ok"])
        self.assertTrue(comp.authorize("phone1", paired["token"], "emergency_stop")[0])
        self.assertFalse(comp.authorize("phone1", paired["token"], "approve")[0])
        self.assertFalse(comp.authorize("phone1", "wrong-token", "status")[0])
        self.assertTrue(comp.revoke_device("phone1"))

        obs = ObservabilityTracker()
        obs.record_task(ok=True, recovered=True)
        obs.record_task(ok=False, failure_kind="timeout")
        obs.record_tool("office_create_pptx")
        obs.record_latency("speech_to_action", 180.0)
        obs.record_api_usage(estimated_cost_usd=0.002)
        snap = obs.snapshot()
        self.assertEqual(snap["task_total"], 2)
        self.assertEqual(snap["task_success_rate"], 0.5)
        self.assertEqual(snap["top_tools"]["office_create_pptx"], 1)


if __name__ == "__main__":
    unittest.main()
