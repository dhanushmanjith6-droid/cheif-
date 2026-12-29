"""CHIEF 5.0 Phases 1–2 tests: Shadow Mode, Cost Budget, Digital Twin & Windows System Control."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from chief.digital_twin import ComputerDigitalTwin, WindowsSystemController, detect_office_progids, get_system_snapshot
from chief.input_broker import InputBroker, LowLevelDriver
from chief.perception import PerceptionService, WindowInfo
from chief.planner import ClosedLoopOrchestrator, TaskGraph, TaskNode, TaskPlanner
from chief.policy import PolicyGate
from chief.session import SessionManager
from chief.tools import build_default_tool_registry
from chief.uia_adapter import UIAAdapter, UITreeSnapshot
from chief.verifier import PostconditionVerifier


class _NoopDriver(LowLevelDriver):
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


class TestPhase16LoopShadowDigitalTwin(unittest.TestCase):
    def test_01_shadow_mode_preview_detects_apps_files_risks_and_resources(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sm = SessionManager()
            pol = PolicyGate(sm)
            w = WindowInfo(hwnd=1, title="Notepad", process_name="notepad.exe")
            perc = PerceptionService(uia_adapter=UIAAdapter(tree_provider=lambda _h: UITreeSnapshot(1, "Notepad")), capture_fn=lambda: Image.new("RGB", (320, 200)), window_fn=lambda: w, ocr_fn=lambda _i: [])
            reg = build_default_tool_registry(session_mgr=sm, policy=pol, perception=perc, broker=InputBroker(sm, uia_adapter=perc.uia, driver=_NoopDriver(), speed_profile="instant", held_modifiers_fn=lambda: set()), verifier=PostconditionVerifier(perc, top_windows_fn=lambda: [w]), workspace_root=Path(td))
            planner = TaskPlanner(reg)
            g = TaskGraph(
                "create report and winget",
                [
                    TaskNode("s1", "Write doc", "write_workspace_doc", {"path": "report.md", "content": "hi"}),
                    TaskNode("s2", "Install pkg", "winget_package", {"subcommand": "install", "package_id": "Git.Git"}, depends_on=["s1"]),
                ],
            )
            prev = planner.preview_shadow_plan(g, pol)
            self.assertEqual(prev["step_count"], 2)
            self.assertIn("report.md", prev["expected_file_changes"])
            self.assertTrue(prev["requires_approval"])
            self.assertTrue(bool(prev["plan_fingerprint"]))

            orch = ClosedLoopOrchestrator(reg, planner, cost_budget_usd=0.5)
            self.assertEqual(orch.cost_budget_usd, 0.5)

    def test_02_digital_twin_real_windows_capabilities_and_office_progids(self) -> None:
        progids = detect_office_progids()
        self.assertIn("word", progids)
        self.assertIn("excel", progids)
        self.assertIn("powerpoint", progids)
        self.assertTrue(progids["word"]["installed"])
        self.assertTrue(progids["excel"]["installed"])
        self.assertTrue(progids["powerpoint"]["installed"])

        snap = get_system_snapshot()
        self.assertIn("cpu_percent", snap)
        self.assertIn("ram_percent", snap)
        self.assertGreater(snap["ram_total_gb"], 0)

        twin = ComputerDigitalTwin(tool_names_provider=lambda: ["observe_desktop", "office_create_pptx"])
        ts = twin.snapshot(force=True)
        self.assertIn("office_com", ts["automation_interfaces"])
        self.assertIn("playwright_dom", ts["automation_interfaces"])

    def test_03_system_controller_and_winget_approval_gate(self) -> None:
        calls: list[list[str]] = []
        ctrl = WindowsSystemController(runner=lambda args: (calls.append(args), (0, "ok", ""))[1])
        self.assertTrue(ctrl.perform("status")["ok"])
        self.assertTrue(ctrl.perform("storage")["ok"])
        self.assertEqual(ctrl.perform("wifi_settings")["uri"], "ms-settings:network-wifi")
        self.assertFalse(ctrl.perform("nonexistent_action")["ok"])

        blocked = ctrl.winget_action("install", "7zip.7zip", approval_id="")
        self.assertFalse(blocked["ok"])
        self.assertTrue(blocked["requires_approval"])
        self.assertEqual(calls, [])

        approved = ctrl.winget_action("install", "7zip.7zip", approval_id="apr_123")
        self.assertTrue(approved["ok"])
        self.assertEqual(len(calls), 1)

    def test_04_tool_registry_exposes_new_phase2_and_phase6_tools(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sm = SessionManager()
            pol = PolicyGate(sm)
            w = WindowInfo(hwnd=1, title="Test", process_name="test.exe")
            perc = PerceptionService(uia_adapter=UIAAdapter(tree_provider=lambda _h: UITreeSnapshot(1, "Test")), capture_fn=lambda: Image.new("RGB", (320, 200)), window_fn=lambda: w, ocr_fn=lambda _i: [])
            reg = build_default_tool_registry(session_mgr=sm, policy=pol, perception=perc, broker=InputBroker(sm, uia_adapter=perc.uia, driver=_NoopDriver(), speed_profile="instant", held_modifiers_fn=lambda: set()), verifier=PostconditionVerifier(perc, top_windows_fn=lambda: [w]), workspace_root=Path(td))
            names = set(reg.names())
            for req in ("inspect_digital_twin", "system_control", "winget_package", "office_create_pptx", "office_create_excel", "office_create_word", "office_inspect_quality"):
                self.assertIn(req, names)


if __name__ == "__main__":
    unittest.main()
