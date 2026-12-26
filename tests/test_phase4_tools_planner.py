"""CHIEF 4.0 Phase 4 Verification Suite — Typed ToolRegistry, TaskGraph DAG Planner & ClosedLoopOrchestrator."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from chief.contracts import ErrorCode, ResultTruth
from chief.executor import ChiefEngine, UIATarget
from chief.input_broker import InputBroker, LowLevelDriver
from chief.perception import PerceptionService, WindowInfo
from chief.planner import ClosedLoopOrchestrator, TaskGraph, TaskNode, TaskPlanner
from chief.policy import PolicyGate
from chief.server import ChiefMCPServer
from chief.session import SessionManager
from chief.storage import HistoryStore, RotatingLog
from chief.tools import ToolRegistry, build_default_tool_registry
from chief.uia_adapter import UIAAdapter, UIAElementNode, UIAPatternResult, UITreeSnapshot
from chief.verifier import PostconditionVerifier


class _MockDriver(LowLevelDriver):
    def __init__(self) -> None:
        self.pos = (100, 100)
        self.clicks: list[tuple[str, int, tuple[int, int]]] = []
        self.pastes: list[str] = []
        self.hotkeys: list[tuple[str, ...]] = []
        self.scrolls: list[int] = []
        self.releases = 0

    def size(self) -> tuple[int, int]:
        return (1920, 1080)

    def position(self) -> tuple[int, int]:
        return self.pos

    def move_to(self, x: int, y: int, duration: float = 0.0) -> None:
        self.pos = (int(x), int(y))

    def click(self, button: str = "left", clicks: int = 1) -> None:
        self.clicks.append((button, clicks, self.pos))

    def paste_text(self, text: str) -> None:
        self.pastes.append(text)

    def hotkey(self, *keys: str) -> None:
        self.hotkeys.append(tuple(keys))

    def scroll(self, amount: int) -> None:
        self.scrolls.append(int(amount))

    def release_all(self) -> int:
        self.releases += 1
        return 6


class TestPhase4ToolsPlanner(unittest.TestCase):
    def _build_env(
        self,
        td: str,
        *,
        nodes_box: dict[str, list[UIAElementNode]] | None = None,
        win_box: dict[str, WindowInfo] | None = None,
        pattern_fn: Any = None,
        launcher_fn: Any = None,
    ) -> tuple[ToolRegistry, ClosedLoopOrchestrator, _MockDriver, SessionManager]:
        base = Path(td)
        driver = _MockDriver()
        sm = SessionManager(release_inputs_fn=driver.release_all)
        sm.stop_controller._cursor_reader = driver.position
        pol = PolicyGate(sm)
        nbox = nodes_box if nodes_box is not None else {"nodes": []}
        wbox = win_box if win_box is not None else {
            "win": WindowInfo(hwnd=111, title="Workspace - Notepad", class_name="Notepad", process_name="notepad.exe", bounds=(50, 50, 950, 650))
        }
        uia = UIAAdapter(
            tree_provider=lambda _h: UITreeSnapshot(
                window_hwnd=wbox["win"].hwnd,
                window_title=wbox["win"].title,
                app_id=wbox["win"].process_name,
                nodes=list(nbox["nodes"]),
            ),
            pattern_runner=pattern_fn,
        )
        perc = PerceptionService(
            uia_adapter=uia,
            capture_fn=lambda: Image.new("RGB", (800, 600), (20, 20, 20)),
            window_fn=lambda: wbox["win"],
            ocr_fn=lambda _im: [],
        )
        broker = InputBroker(
            sm,
            uia_adapter=uia,
            driver=driver,
            speed_profile="instant",
            held_modifiers_fn=lambda: set(),
            focused_inspector=lambda: UIATarget(name="Body", control_type="EditControl", rect=(0, 0, 500, 400), is_password=False),
        )
        verifier = PostconditionVerifier(perc, top_windows_fn=lambda: [wbox["win"]])
        reg = build_default_tool_registry(
            session_mgr=sm,
            policy=pol,
            perception=perc,
            broker=broker,
            verifier=verifier,
            workspace_root=base / "ws",
            app_launcher=launcher_fn or (lambda name: (True, f"launched:{name}")),
        )
        orch = ClosedLoopOrchestrator(reg, TaskPlanner(reg))
        return reg, orch, driver, sm

    def test_01_tool_registry_schema_validation_policy_gate_and_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            reg, _orch, driver, sm = self._build_env(td)
            schemas = reg.list_schemas()
            self.assertGreaterEqual(len(schemas), 16)

            # 1) Schema validation rejects unknown tool, missing required param, and bool-for-int type mismatch
            self.assertEqual(reg.invoke("nonexistent_tool", {}).error_code, ErrorCode.AMBIGUOUS_RESULT)
            self.assertEqual(reg.invoke("write_workspace_doc", {"path": "a.txt"}).error_code, ErrorCode.AMBIGUOUS_RESULT)
            self.assertEqual(reg.invoke("scroll_view", {"amount": True}).error_code, ErrorCode.AMBIGUOUS_RESULT)

            # 2) High-risk click on 'Send' is intercepted by PolicyGate and requires explicit parameter-bound approval!
            r_send = reg.invoke("click_element", {"target": "Send", "x": 500, "y": 500}, mode="drive")
            self.assertEqual(r_send.status, "denied")
            self.assertEqual(r_send.truth, ResultTruth.BLOCKED)
            self.assertEqual(len(driver.clicks), 0)
            apr = sm.pending_approval
            self.assertIsNotNone(apr)

            # 3) Dry-run mode plans mutating workspace write cleanly without creating file on disk
            r_dry = reg.invoke("write_workspace_doc", {"path": "draft.md", "content": "hello"}, mode="dry-run")
            self.assertEqual(r_dry.truth, ResultTruth.DRY_RUN)
            self.assertFalse((Path(td) / "ws" / "draft.md").exists())

    def test_02_dag_validation_rejects_cycles_and_unknown_dependencies(self) -> None:
        g_cycle = TaskGraph(
            goal="cyclic",
            nodes=[
                TaskNode(step_id="s1", description="a", tool_name="observe_desktop", depends_on=["s2"]),
                TaskNode(step_id="s2", description="b", tool_name="observe_desktop", depends_on=["s1"]),
            ],
        )
        ok_c, err_c = g_cycle.validate_dag()
        self.assertFalse(ok_c)
        self.assertIn("Cycle", err_c)

        g_missing = TaskGraph(
            goal="missing dep",
            nodes=[TaskNode(step_id="s1", description="a", tool_name="observe_desktop", depends_on=["s99"])],
        )
        ok_m, err_m = g_missing.validate_dag()
        self.assertFalse(ok_m)
        self.assertIn("unknown step", err_m)

    def test_03_multi_step_workspace_workflow_and_a13_truthful_completion_states(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            reg, orch, _driver, _sm = self._build_env(td)

            # Workflow 1: Create, write, verify on disk, and read back document -> ResultTruth.VERIFIED
            rep_ver = orch.run_goal("create file summary.md with CHIEF 4.0 Phase 4 Verified", mode="drive")
            self.assertTrue(rep_ver.ok)
            self.assertEqual(rep_ver.status, "completed")
            self.assertEqual(rep_ver.truth, ResultTruth.VERIFIED)
            self.assertEqual([s.status for s in rep_ver.steps], ["verified", "verified"])
            self.assertEqual((Path(td) / "ws" / "summary.md").read_text(encoding="utf-8"), "CHIEF 4.0 Phase 4 Verified")

            # Workflow 2 (A13): Step without postcondition succeeds -> ATTEMPTED_UNVERIFIED (never falsely VERIFIED!)
            g_unver = TaskGraph(
                goal="scroll without postcondition",
                nodes=[TaskNode(step_id="s1", description="Scroll down", tool_name="scroll_view", parameters={"amount": -240})],
            )
            rep_unver = orch.run_graph(g_unver, mode="drive")
            self.assertTrue(rep_unver.ok)
            self.assertEqual(rep_unver.status, "completed")
            self.assertEqual(rep_unver.truth, ResultTruth.ATTEMPTED_UNVERIFIED)

            # Workflow 3 (A13): Step 1 verified, Step 2 fails, Step 3 skipped -> ResultTruth.PARTIAL
            g_part = TaskGraph(
                goal="partial failure propagation",
                nodes=[
                    TaskNode(step_id="s1", description="Observe", tool_name="observe_desktop"),
                    TaskNode(
                        step_id="s2",
                        description="Read missing file",
                        tool_name="read_workspace_doc",
                        parameters={"path": "does_not_exist.md"},
                        depends_on=["s1"],
                        max_retries=0,
                    ),
                    TaskNode(
                        step_id="s3",
                        description="Downstream dependent step",
                        tool_name="scroll_view",
                        parameters={"amount": -120},
                        depends_on=["s2"],
                    ),
                ],
            )
            rep_part = orch.run_graph(g_part, mode="drive")
            self.assertFalse(rep_part.ok)
            self.assertEqual(rep_part.status, "partial")
            self.assertEqual(rep_part.truth, ResultTruth.PARTIAL)
            self.assertEqual([s.status for s in rep_part.steps], ["verified", "failed", "skipped"])

    def test_04_idempotent_single_retry_vs_non_idempotent_no_duplicate_typing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            nbox: dict[str, list[UIAElementNode]] = {"nodes": []}
            tree_reads = {"count": 0}

            base_reg, orch, driver, _sm = self._build_env(td, nodes_box=nbox)

            # Simulate UI button appearing on re-observation right before attempt #2!
            orig_observe = base_reg.context.perception.observe

            def _delayed_observe(*args: Any, **kwargs: Any) -> Any:
                tree_reads["count"] += 1
                if tree_reads["count"] >= 1 and not nbox["nodes"]:
                    nbox["nodes"] = [
                        UIAElementNode(
                            ref_id="#1",
                            name="Refresh",
                            role="button",
                            control_type="ButtonControl",
                            bounds=(300, 200, 400, 240),
                            automation_id="BtnRefresh",
                            window_hwnd=111,
                            app_id="notepad.exe",
                        )
                    ]
                return orig_observe(*args, **kwargs)

            base_reg.context.perception.observe = _delayed_observe  # type: ignore[method-assign]

            # 1) Idempotent `click_element` misses on attempt 1 (nbox initially empty), re-observes, and succeeds on attempt 2!
            nbox["nodes"] = []
            tree_reads["count"] = -1  # First ground_target call sees empty; retry invalidation observe populates BtnRefresh!
            g_retry = TaskGraph(
                goal="click refresh after delayed render",
                nodes=[
                    TaskNode(
                        step_id="s1",
                        description="Click Refresh",
                        tool_name="click_element",
                        parameters={"automation_id": "BtnRefresh", "target": "Refresh"},
                        max_retries=1,
                    )
                ],
            )
            rep_retry = orch.run_graph(g_retry, mode="drive")
            self.assertTrue(rep_retry.ok)
            self.assertEqual(rep_retry.steps[0].attempts, 2)
            self.assertEqual(driver.clicks[-1][2], (350, 220))

            # 2) Non-idempotent `type_text` whose postcondition fails MUST NOT auto-retry (prevents duplicate text pasting!)
            g_type = TaskGraph(
                goal="non-idempotent typing must not duplicate",
                nodes=[
                    TaskNode(
                        step_id="s1",
                        description="Type once only",
                        tool_name="type_text",
                        parameters={"text": "UniqueLine123"},
                        expected_postcondition={"kind": "window_title_contains", "value": "NeverMatchesXYZ", "timeout_ms": 50},
                        max_retries=3,  # Even if caller asks for retries, ToolSpec.idempotent=False forbids duplicate typing!
                    )
                ],
            )
            # Keep verification timeout tiny for fast unit test
            g_type.nodes[0].parameters["verify_timeout_ms"] = 60
            rep_type = orch.run_graph(g_type, mode="drive")
            self.assertFalse(rep_type.ok)
            self.assertEqual(rep_type.steps[0].attempts, 1)
            self.assertEqual(driver.pastes, ["UniqueLine123"])

    def test_05_structured_fallback_from_uia_invoke_to_coordinate_click(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            # Control exists in UIA bounds (500, 300, 600, 340) -> center (550, 320), but does NOT support InvokePattern!
            nbox = {
                "nodes": [
                    UIAElementNode(
                        ref_id="#1",
                        name="CustomPlay",
                        role="button",
                        control_type="CustomControl",
                        bounds=(500, 300, 600, 340),
                        automation_id="CustomPlayBtn",
                        window_hwnd=111,
                        app_id="player.exe",
                        patterns=(),
                    )
                ]
            }

            def _unsupported_pat(node: UIAElementNode, pat: str, _val: str) -> UIAPatternResult:
                return UIAPatternResult(False, pat, node.name, ErrorCode.PATTERN_UNSUPPORTED, "InvokePattern unsupported")

            _reg, orch, driver, _sm = self._build_env(td, nodes_box=nbox, pattern_fn=_unsupported_pat)
            plan = orch.planner.build_plan("click CustomPlay")
            self.assertEqual(plan.nodes[0].tool_name, "invoke_uia")
            self.assertIsNotNone(plan.nodes[0].fallback_node)

            rep = orch.run_graph(plan, mode="drive")
            self.assertTrue(rep.ok)
            self.assertTrue(rep.steps[0].used_fallback)
            self.assertEqual(driver.clicks[-1][2], (550, 320))

    def test_06_llm_json_plan_parsing_local_only_guard_and_mcp_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            reg, _orch, _driver, sm = self._build_env(td)

            # 1) LLM JSON array parsing ignores unregistered hallucinated tools and builds valid DAG
            fake_llm_json = json.dumps(
                [
                    {"step_id": "s1", "description": "Inspect desktop", "tool_name": "observe_desktop", "parameters": {}},
                    {"step_id": "s_bad", "description": "Hallucinated shell", "tool_name": "run_raw_powershell", "parameters": {"cmd": "rm -rf"}},
                    {
                        "step_id": "s2",
                        "description": "Save notes",
                        "tool_name": "write_workspace_doc",
                        "parameters": {"path": "llm_note.txt", "content": "Planned safely"},
                        "depends_on": ["s1"],
                    },
                ]
            )
            planner = TaskPlanner(reg, llm_caller=lambda _m, _sys, prompt: (fake_llm_json, "fake:demo"))
            graph = planner.build_plan("analyze desktop and summarize notes", model="fake:demo")
            self.assertEqual([n.tool_name for n in graph.nodes], ["observe_desktop", "write_workspace_doc"])

            # 2) Local-Only lock blocks cloud model planning before any network call
            sm.set_local_only(True)
            with self.assertRaises(PermissionError):
                planner.build_plan("analyze desktop and summarize notes", model="gemini:gemini-3.5-flash-lite")
            sm.set_local_only(False)

            # 3) ChiefEngine.run_plan & ChiefMCPServer `chief_list_tools` / `chief_run_plan` integration
            eng = ChiefEngine(
                history=HistoryStore(base / "hist"),
                logger=RotatingLog(base / "logs"),
                workspace_root=base / "eng_ws",
            )
            mcp = ChiefMCPServer(mode="drive", provider="fake:demo", engine=eng)
            list_resp = mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "chief_list_tools", "arguments": {}}})
            tools_payload = json.loads(list_resp["result"]["content"][0]["text"])
            self.assertTrue(tools_payload["ok"])
            self.assertGreaterEqual(len(tools_payload["tools"]), 16)

            plan_resp = mcp.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "chief_run_plan",
                        "arguments": {"goal": "create file mcp_test.md with MCP Verified Plan", "mode": "drive"},
                    },
                }
            )
            plan_payload = json.loads(plan_resp["result"]["content"][0]["text"])
            self.assertTrue(plan_payload["ok"])
            self.assertEqual(plan_payload["truth"], "verified")
            self.assertTrue((base / "eng_ws" / "mcp_test.md").is_file())


if __name__ == "__main__":
    unittest.main()
