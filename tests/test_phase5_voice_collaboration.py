"""CHIEF 4.0 Phase 5 Verification Suite — Live Voice Barge-In, Partial Transcripts & Mid-Task Plan Revision."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from chief.contracts import ResultTruth
from chief.desktop import ChiefDesktopApp
from chief.executor import ChiefEngine, UIATarget
from chief.input_broker import InputBroker, LowLevelDriver
from chief.perception import PerceptionService, WindowInfo
from chief.planner import (
    ClosedLoopOrchestrator,
    TaskGraph,
    TaskNode,
    TaskPlanner,
    classify_mid_task_utterance,
)
from chief.policy import PolicyGate
from chief.session import SessionManager
from chief.storage import HistoryStore, RotatingLog
from chief.tools import build_default_tool_registry
from chief.uia_adapter import UIAAdapter, UITreeSnapshot
from chief.verifier import PostconditionVerifier
from chief.voice import ChiefTTS, WakeListener, evaluate_barge_in, is_speaker_self_echo


class _SilentDriver(LowLevelDriver):
    def __init__(self) -> None:
        self.pos = (100, 100)
        self.pastes: list[str] = []
        self.scrolls: list[int] = []

    def size(self) -> tuple[int, int]:
        return (1920, 1080)

    def position(self) -> tuple[int, int]:
        return self.pos

    def move_to(self, x: int, y: int, duration: float = 0.0) -> None:
        self.pos = (int(x), int(y))

    def click(self, button: str = "left", clicks: int = 1) -> None:
        pass

    def paste_text(self, text: str) -> None:
        self.pastes.append(text)

    def scroll(self, amount: int) -> None:
        self.scrolls.append(int(amount))

    def release_all(self) -> int:
        return 6


class TestPhase5VoiceCollaboration(unittest.TestCase):
    def _build_orchestrator(self, td: str) -> tuple[ClosedLoopOrchestrator, SessionManager, Path]:
        base = Path(td)
        ws = base / "ws"
        drv = _SilentDriver()
        sm = SessionManager(release_inputs_fn=drv.release_all)
        sm.stop_controller._cursor_reader = drv.position
        pol = PolicyGate(sm)
        w = WindowInfo(hwnd=210, title="Notes - Notepad", class_name="Notepad", process_name="notepad.exe", bounds=(0, 0, 1000, 700))
        uia = UIAAdapter(tree_provider=lambda _h: UITreeSnapshot(window_hwnd=210, window_title=w.title, app_id=w.process_name))
        perc = PerceptionService(
            uia_adapter=uia,
            capture_fn=lambda: Image.new("RGB", (640, 480), (15, 15, 15)),
            window_fn=lambda: w,
            ocr_fn=lambda _im: [],
        )
        broker = InputBroker(
            sm,
            uia_adapter=uia,
            driver=drv,
            speed_profile="instant",
            held_modifiers_fn=lambda: set(),
            focused_inspector=lambda: UIATarget(name="Editor", control_type="EditControl", rect=(0, 0, 400, 300), is_password=False),
        )
        ver = PostconditionVerifier(perc, top_windows_fn=lambda: [w])
        reg = build_default_tool_registry(
            session_mgr=sm,
            policy=pol,
            perception=perc,
            broker=broker,
            verifier=ver,
            workspace_root=ws,
            app_launcher=lambda name: (True, f"launched:{name}"),
        )
        orch = ClosedLoopOrchestrator(reg, TaskPlanner(reg))
        return orch, sm, ws

    def test_01_a05_voice_barge_in_stops_tts_and_rejects_speaker_self_echo(self) -> None:
        # 1) Self-echo detector catches Chief's own spoken reply bleeding back into mic
        spoken = "Opened Gmail draft to Rahul with subject Project Update."
        self.assertTrue(is_speaker_self_echo("Opened Gmail draft to Rahul", spoken))
        self.assertTrue(is_speaker_self_echo("Yes, sir?", ""))
        self.assertFalse(is_speaker_self_echo("Chief, actually save it to summary.md", spoken))

        # 2) Quiet speech or speaker echo during TTS does NOT false-trigger barge-in
        self.assertEqual(
            evaluate_barge_in("Opened Gmail draft to Rahul", mic_rms=900.0, tts_speaking=True, tts_text=spoken)[0],
            "none",
        )
        self.assertEqual(
            evaluate_barge_in("Chief stop", mic_rms=180.0, tts_speaking=True, tts_text=spoken)[0],
            "none",
        )

        # 3) Loud human barge-in ("stop" or "Chief, actually ...") immediately halts ChiefTTS and dispatches!
        tts = ChiefTTS(enabled=False)
        tts._speaking = True
        tts.current_spoken_text = spoken
        stopped_count = {"n": 0}
        redirected: list[str] = []
        partials: list[str] = []

        ears = WakeListener(
            tts,
            on_stop=lambda: stopped_count.__setitem__("n", stopped_count["n"] + 1),
            on_command=lambda c: redirected.append(c),
            on_partial=lambda p: partials.append(p),
            rms_threshold=240.0,
        )

        kind_s, _ = ears.handle_barge_in_transcript("stop", mic_rms=680.0)
        self.assertEqual(kind_s, "stop")
        self.assertFalse(tts.is_speaking)
        self.assertEqual(stopped_count["n"], 1)

        tts._speaking = True
        tts.current_spoken_text = spoken
        kind_r, payload_r = ears.handle_barge_in_transcript("actually create file b.txt with Revised", mic_rms=720.0)
        self.assertEqual(kind_r, "redirect")
        self.assertFalse(tts.is_speaking)
        self.assertEqual(payload_r, "actually create file b.txt with Revised")
        self.assertEqual(redirected, ["actually create file b.txt with Revised"])
        self.assertEqual(partials, ["actually create file b.txt with Revised"])

    def test_02_a06_partial_transcript_streaming_and_hybrid_voice_text_session(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            app = ChiefDesktopApp(port=0, settings_path=base / "desktop.json", history_dir=base / "hist")
            sm = app.engine.session_mgr
            partial_events: list[dict[str, Any]] = []
            final_events: list[dict[str, Any]] = []
            sm.bus.subscribe("transcript_partial", lambda _t, d: partial_events.append(d))
            sm.bus.subscribe("transcript_final", lambda _t, d: final_events.append(d))

            # 1) Partial voice transcript updates HUD live preview and control-plane snapshot
            app._on_partial_heard("create file report.md")
            self.assertTrue(app.heard_live.startswith("…"))
            self.assertEqual(sm.snapshot_control_plane()["live_partial"], "create file report.md")
            self.assertEqual(len(partial_events), 1)

            # 2) Switching seamlessly between voice turn and text turn within one session transitions input_mode -> "hybrid"
            sm.record_turn("voice", "create file report.md with Intro", revision_kind="initial")
            self.assertEqual(sm.snapshot_control_plane()["input_mode"], "voice")
            self.assertEqual(sm.snapshot_control_plane()["live_partial"], "")

            sm.record_turn("text", "also create file appendix.md with Data", revision_kind="append")
            snap = sm.snapshot_control_plane()
            self.assertEqual(snap["input_mode"], "hybrid")
            self.assertEqual(len(snap["recent_turns"]), 2)
            self.assertEqual([e["modality"] for e in final_events], ["voice", "text"])

    def test_03_utterance_revision_classifier(self) -> None:
        self.assertEqual(classify_mid_task_utterance("Chief, stop!")[0], "stop")
        self.assertEqual(classify_mid_task_utterance("also open calculator"), ("append", "open calculator"))
        self.assertEqual(classify_mid_task_utterance("after that scroll down"), ("append", "scroll down"))
        self.assertEqual(
            classify_mid_task_utterance("actually create file v2.md with Corrected"),
            ("correction", "create file v2.md with Corrected"),
        )
        self.assertEqual(
            classify_mid_task_utterance("use bluetooth settings instead"),
            ("correction", "use bluetooth settings"),
        )
        self.assertEqual(
            classify_mid_task_utterance("scratch that, create file fresh.md with Clean Start"),
            ("replace", "create file fresh.md with Clean Start"),
        )

    def test_04_a07_mid_task_correction_preserves_completed_steps(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            orch, _sm, ws = self._build_orchestrator(td)

            # Initial 2-step plan: s1 writes step1.md, s2 WOULD write wrong_step2.md
            graph = TaskGraph(
                goal="write two files",
                nodes=[
                    TaskNode(
                        step_id="s1",
                        description="Write first file",
                        tool_name="write_workspace_doc",
                        parameters={"path": "step1.md", "content": "Completed Step 1"},
                    ),
                    TaskNode(
                        step_id="s2",
                        description="Write old second file",
                        tool_name="write_workspace_doc",
                        parameters={"path": "wrong_step2.md", "content": "Should Be Superseded"},
                        depends_on=["s1"],
                    ),
                ],
            )

            injected = {"done": False}

            def _mid_run_hook(node: TaskNode, _g: TaskGraph) -> None:
                # Right after s1 finishes and before s2 starts, user barges in by voice with a correction!
                if node.step_id == "s2" and not injected["done"]:
                    injected["done"] = True
                    rev = orch.submit_mid_task_input(
                        "actually create file corrected_step2.md with Redirected Step 2",
                        modality="voice",
                    )
                    self.assertTrue(rev["handled_in_flight"])
                    self.assertEqual(rev["revision_kind"], "correction")
                    self.assertEqual(rev["preserved_completed"], 1)

            rep = orch.run_graph(graph, mode="drive", before_step_hook=_mid_run_hook)
            self.assertTrue(rep.ok)
            self.assertEqual(rep.plan_version, 2)
            self.assertEqual(rep.truth, ResultTruth.VERIFIED)
            # s1 ran ONCE and was preserved; wrong_step2.md was NEVER written; corrected_step2.md WAS written & verified!
            self.assertEqual(rep.steps[0].step_id, "s1")
            self.assertEqual(rep.steps[0].attempts, 1)
            self.assertEqual((ws / "step1.md").read_text(encoding="utf-8"), "Completed Step 1")
            self.assertFalse((ws / "wrong_step2.md").exists())
            self.assertEqual((ws / "corrected_step2.md").read_text(encoding="utf-8"), "Redirected Step 2")

    def test_05_a07_mid_task_append_and_replace_modes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            orch, _sm, ws = self._build_orchestrator(td)

            # 1) APPEND mid-task: s1 + s2 BOTH run, PLUS appended v2_s1 + v2_s2 run!
            g_app = TaskGraph(
                goal="initial doc",
                nodes=[
                    TaskNode(
                        step_id="s1",
                        description="Write a.md",
                        tool_name="write_workspace_doc",
                        parameters={"path": "a.md", "content": "Alpha"},
                    ),
                    TaskNode(
                        step_id="s2",
                        description="Write b.md",
                        tool_name="write_workspace_doc",
                        parameters={"path": "b.md", "content": "Beta"},
                        depends_on=["s1"],
                    ),
                ],
            )
            fired = {"app": False}

            def _append_hook(node: TaskNode, _g: TaskGraph) -> None:
                if node.step_id == "s2" and not fired["app"]:
                    fired["app"] = True
                    rev = orch.submit_mid_task_input("also create file c.md with Gamma", modality="text")
                    self.assertEqual(rev["revision_kind"], "append")

            rep_app = orch.run_graph(g_app, mode="drive", before_step_hook=_append_hook)
            self.assertTrue(rep_app.ok)
            self.assertEqual(rep_app.plan_version, 2)
            self.assertTrue((ws / "a.md").is_file() and (ws / "b.md").is_file() and (ws / "c.md").is_file())

            # 2) REPLACE mid-task ("scratch that, ..."): keeps completed audit of d1.md, drops d2.md, runs new goal fresh.md
            g_rep = TaskGraph(
                goal="old goal",
                nodes=[
                    TaskNode(
                        step_id="s1",
                        description="Write d1.md",
                        tool_name="write_workspace_doc",
                        parameters={"path": "d1.md", "content": "Already Done"},
                    ),
                    TaskNode(
                        step_id="s2",
                        description="Write d2.md",
                        tool_name="write_workspace_doc",
                        parameters={"path": "d2.md", "content": "Dropped"},
                        depends_on=["s1"],
                    ),
                ],
            )
            fired_rep = {"rep": False}

            def _replace_hook(node: TaskNode, _g: TaskGraph) -> None:
                if node.step_id == "s2" and not fired_rep["rep"]:
                    fired_rep["rep"] = True
                    rev = orch.submit_mid_task_input("scratch that, create file fresh.md with Replaced Goal", modality="voice")
                    self.assertEqual(rev["revision_kind"], "replace")

            rep_r = orch.run_graph(g_rep, mode="drive", before_step_hook=_replace_hook)
            self.assertTrue(rep_r.ok)
            self.assertTrue((ws / "d1.md").is_file())
            self.assertFalse((ws / "d2.md").exists())
            self.assertEqual((ws / "fresh.md").read_text(encoding="utf-8"), "Replaced Goal")

    def test_06_mid_task_spoken_stop_halts_orchestrator_immediately(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            orch, _sm, ws = self._build_orchestrator(td)
            g_stop = TaskGraph(
                goal="stop mid-flight",
                nodes=[
                    TaskNode(
                        step_id="s1",
                        description="Write first",
                        tool_name="write_workspace_doc",
                        parameters={"path": "first.md", "content": "One"},
                    ),
                    TaskNode(
                        step_id="s2",
                        description="Write second",
                        tool_name="write_workspace_doc",
                        parameters={"path": "second.md", "content": "Two"},
                        depends_on=["s1"],
                    ),
                ],
            )

            def _stop_hook(node: TaskNode, _g: TaskGraph) -> None:
                if node.step_id == "s2":
                    orch.submit_mid_task_input("Chief, stop", modality="voice")

            rep = orch.run_graph(g_stop, mode="drive", before_step_hook=_stop_hook)
            self.assertFalse(rep.ok)
            self.assertEqual(rep.status, "stopped")
            self.assertEqual(rep.truth, ResultTruth.PARTIAL)
            self.assertTrue((ws / "first.md").is_file())
            self.assertFalse((ws / "second.md").exists())


if __name__ == "__main__":
    unittest.main()
