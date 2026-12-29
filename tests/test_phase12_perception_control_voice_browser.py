"""CHIEF 5.0 Phases 3–8 tests: Perception, Control, Voice, Live HUD, Autonomy & Browser."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw

from chief.ai_pointer import AIPointerController, Win32PointerOverlayWindow
from chief.browser_pw import (
    DOMElementInfo,
    PlaywrightBrowserAdapter,
    detect_auth_or_mfa_wall,
    extract_html_tables,
    paginate_and_collect,
    prepare_file_upload,
    save_download_safely,
)
from chief.glass_menu_html import MENU_HTML, SETTINGS_HTML
from chief.input_broker import ClipboardAdapter, FocusManager, InputBroker, LowLevelDriver, WindowLayoutAdapter
from chief.live_vision import ContinuousDesktopVideoStream, DisplayTopologyTracker, explain_visual_transition
from chief.macros import TaskCheckpointStore
from chief.overlay import DesktopOverlayManager
from chief.perception import PerceptionService, WindowInfo, compute_changed_regions
from chief.planner import ClosedLoopOrchestrator, TaskGraph, TaskNode, TaskPlanner
from chief.policy import PolicyGate
from chief.session import SessionManager
from chief.tools import build_default_tool_registry
from chief.uia_adapter import UIAAdapter, UIAElementNode, UITreeSnapshot
from chief.verifier import PostconditionVerifier
from chief.voice import VoiceLatencyTracker, adaptive_noise_gate, detect_spoken_language


class _DummyDriver(LowLevelDriver):
    def __init__(self) -> None:
        self.pos = (100, 100)

    def size(self) -> tuple[int, int]:
        return (1920, 1080)

    def position(self) -> tuple[int, int]:
        return self.pos

    def move_to(self, x: int, y: int, duration: float = 0.0) -> None:
        self.pos = (int(x), int(y))

    def click(self, button: str = "left", clicks: int = 1) -> None:
        pass

    def paste_text(self, text: str) -> None:
        pass

    def release_all(self) -> int:
        return 4


class _FakeTabDriver:
    def __init__(self) -> None:
        self.url = "https://example.com"
        self.title = "Example"

    def goto(self, url: str) -> None:
        self.url = url

    def current_url(self) -> str:
        return self.url

    def page_title(self) -> str:
        return self.title

    def query_element(self, strategy: str, query: str) -> DOMElementInfo | None:
        return DOMElementInfo(tag="button", role="button", label=query, text=query)

    def click_element(self, strategy: str, query: str) -> bool:
        return True

    def fill_element(self, strategy: str, query: str, text: str) -> bool:
        return True

    def extract_text(self, selector: str = "body") -> str:
        return "Sample clean content"


class TestPhase12PerceptionControlVoiceBrowser(unittest.TestCase):
    def test_01_perception_numpy_diff_topology_backpressure_and_transition(self) -> None:
        img1 = Image.new("RGB", (640, 480), (20, 20, 20))
        img2 = img1.copy()
        ImageDraw.Draw(img2).rectangle((0, 0, 200, 150), fill=(240, 240, 240))
        luma1, ratio1, regions1 = compute_changed_regions(None, img1)
        self.assertEqual(ratio1, 1.0)
        luma2, ratio2, regions2 = compute_changed_regions(luma1, img1)
        self.assertEqual(ratio2, 0.0)
        self.assertEqual(regions2, [])
        _, ratio3, regions3 = compute_changed_regions(luma2, img2)
        self.assertGreater(ratio3, 0.05)
        self.assertTrue(len(regions3) >= 1)

        topo_seq = iter([[{"display_id": 1, "width": 1920, "height": 1080}], [{"display_id": 1, "width": 1920, "height": 1080}, {"display_id": 2, "width": 1280, "height": 720}]])
        tracker = DisplayTopologyTracker(monitors_fn=lambda: next(topo_seq))
        self.assertFalse(tracker.check_changed()[0])
        self.assertTrue(tracker.check_changed()[0])

        box = {"win": WindowInfo(hwnd=1, title="Notepad", process_name="notepad.exe"), "img": img1}
        perc = PerceptionService(uia_adapter=UIAAdapter(tree_provider=lambda _h: UITreeSnapshot(window_hwnd=box["win"].hwnd, window_title=box["win"].title)), capture_fn=lambda: box["img"], window_fn=lambda: box["win"], ocr_fn=lambda _im: [])
        b1 = perc.observe(include_screenshot=True, include_uia=True, run_ocr="never")
        box["win"] = WindowInfo(hwnd=2, title="Save As", process_name="notepad.exe", is_modal_dialog=True)
        box["img"] = img2
        b2 = perc.observe(include_screenshot=True, include_uia=True, run_ocr="never")
        tr = explain_visual_transition(b1, b2)
        self.assertIn("dialog", tr.kind.lower() + " " + tr.explanation.lower())

        stream = ContinuousDesktopVideoStream(perc, target_fps=4.0, max_frame_side=1280)
        fps_slow, side_slow = stream.adapt_backpressure(450.0)
        self.assertLessEqual(fps_slow, 4.0)
        self.assertLessEqual(side_slow, 1280)

    def test_02_focus_clipboard_window_snap_and_pointer_overlay(self) -> None:
        win_ok = WindowInfo(hwnd=5, title="Editor - Notes", process_name="notepad.exe")
        fm = FocusManager(
            window_inspector=lambda: win_ok,
            focused_inspector=lambda: SimpleNamespace(name="Body", is_password=False),
            held_modifiers_fn=lambda: set(),
        )
        res = fm.verify_focus_ready(expected_app="notepad", expected_window="Editor")
        self.assertTrue(res.ok)
        bad = fm.verify_focus_ready(expected_app="chrome")
        self.assertFalse(bad.ok)

        fm_pwd = FocusManager(
            window_inspector=lambda: win_ok,
            focused_inspector=lambda: SimpleNamespace(name="Password", is_password=True),
            held_modifiers_fn=lambda: set(),
        )
        self.assertFalse(fm_pwd.verify_focus_ready(expected_app="notepad").ok)

        mem = {"txt": ""}
        clip = ClipboardAdapter(reader=lambda: mem["txt"], writer=lambda t: mem.__setitem__("txt", t))
        clip.write_text("chief clipboard test")
        self.assertEqual(clip.read_text(), "chief clipboard test")

        rect_l = WindowLayoutAdapter.compute_snap_rect("left", (0, 0, 1920, 1040))
        rect_r = WindowLayoutAdapter.compute_snap_rect("right", (0, 0, 1920, 1040))
        self.assertEqual(rect_l, (0, 0, 960, 1040))
        self.assertEqual(rect_r, (960, 0, 960, 1040))

        sm = SessionManager()
        ctrl = AIPointerController(sm)
        ov = Win32PointerOverlayWindow(ctrl, fps=20.0)
        self.assertIsNotNone(ov)
        ov.stop()

    def test_03_voice_multilingual_noise_gate_and_latency_tracker(self) -> None:
        self.assertEqual(detect_spoken_language("Open notepad please"), "en")
        self.assertEqual(detect_spoken_language("नमस्ते फाइल खोलो"), "hi")
        self.assertEqual(detect_spoken_language("తెలుగు పాట ప్లే చేయి"), "te")

        samples = [0.005, 0.002, 0.25, -0.3]
        gated = adaptive_noise_gate(samples, noise_floor=0.015, attenuation=0.1)
        self.assertAlmostEqual(float(gated[0]), 0.0005, places=6)
        self.assertAlmostEqual(float(gated[2]), 0.25, places=6)

        vt = VoiceLatencyTracker()
        vt.record_stt(120.0)
        vt.record_ttfa(210.0)
        vt.record_barge_in(40.0)
        summary = vt.summary()
        self.assertIn("stt", summary)
        self.assertIn("ttfa", summary)
        self.assertIn("barge_in", summary)

    def test_04_hud_aria_privacy_badges_accessibility_and_overlay_explain(self) -> None:
        self.assertIn('role="menu"', MENU_HTML)
        self.assertIn("ArrowDown", MENU_HTML)
        self.assertIn("CAP", MENU_HTML)
        self.assertIn("MIC", MENU_HTML)
        self.assertIn("CLOUD", MENU_HTML)
        self.assertIn("LOCAL", MENU_HTML)
        self.assertIn("high-contrast", SETTINGS_HTML)
        self.assertIn("115%", SETTINGS_HTML)
        self.assertIn("130%", SETTINGS_HTML)

        sm = SessionManager()
        ov = DesktopOverlayManager(sm)
        shape = ov.explain_control_before_acting("Save Button", (10, 20, 120, 60), reason="Confirm draft")
        self.assertEqual(shape.kind, "highlight")
        self.assertIn("Save Button", shape.label)

    def test_05_planner_dynamic_replan_and_readonly_batch_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            drv = _DummyDriver()
            sm = SessionManager(release_inputs_fn=drv.release_all)
            sm.stop_controller._cursor_reader = drv.position
            pol = PolicyGate(sm)
            w = WindowInfo(hwnd=1, title="App", class_name="App", process_name="app.exe")
            perc = PerceptionService(
                uia_adapter=UIAAdapter(tree_provider=lambda _h: UITreeSnapshot(window_hwnd=1, window_title="App")),
                capture_fn=lambda: Image.new("RGB", (320, 200)),
                window_fn=lambda: w,
                ocr_fn=lambda _im: [],
            )
            ws = Path(td)
            (ws / "note.txt").write_text("hello chief", encoding="utf-8")
            reg = build_default_tool_registry(
                session_mgr=sm,
                policy=pol,
                perception=perc,
                broker=InputBroker(sm, uia_adapter=perc.uia, driver=drv, speed_profile="instant", held_modifiers_fn=lambda: set()),
                verifier=PostconditionVerifier(perc, top_windows_fn=lambda: [w]),
                workspace_root=ws,
            )
            orch = ClosedLoopOrchestrator(reg, TaskPlanner(reg))

            g = TaskGraph(
                "replan test",
                [
                    TaskNode("s1", "Read", "read_workspace_doc", {"path": "note.txt"}),
                    TaskNode("s2", "Write", "write_workspace_doc", {"path": "out.txt", "content": "x"}, depends_on=["s1"]),
                ],
            )
            g.nodes[0].status = "verified"
            rep = orch.replan_on_environment_change(
                g,
                failed_step_id="s2",
                reason="layout shifted",
                recovery_nodes=[TaskNode("r1", "Re-read", "read_workspace_doc", {"path": "note.txt"})],
            )
            self.assertEqual(rep["plan_version"], 2)
            self.assertEqual(rep["preserved_completed_steps"], ["s1"])
            self.assertEqual(g.nodes[0].status, "verified")

            ro_res = orch.run_independent_readonly_batch(
                [TaskNode("q1", "Read 1", "read_workspace_doc", {"path": "note.txt"})],
                mode="drive",
            )
            self.assertIn("q1", ro_res)
            self.assertEqual(ro_res["q1"].status, "verified")

            with self.assertRaises(ValueError):
                orch.run_independent_readonly_batch(
                    [TaskNode("m1", "Write", "write_workspace_doc", {"path": "bad.txt", "content": "no"})],
                    mode="drive",
                )

    def test_06_checkpoint_review_strips_stale_approval_ids(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            cp = TaskCheckpointStore(base / "cp")
            drv = _DummyDriver()
            sm = SessionManager(release_inputs_fn=drv.release_all)
            sm.stop_controller._cursor_reader = drv.position
            pol = PolicyGate(sm)
            w = WindowInfo(hwnd=1, title="App", class_name="App", process_name="app.exe")
            perc = PerceptionService(
                uia_adapter=UIAAdapter(tree_provider=lambda _h: UITreeSnapshot(window_hwnd=1, window_title="App")),
                capture_fn=lambda: Image.new("RGB", (320, 200)),
                window_fn=lambda: w,
                ocr_fn=lambda _im: [],
            )
            reg = build_default_tool_registry(
                session_mgr=sm,
                policy=pol,
                perception=perc,
                broker=InputBroker(sm, uia_adapter=perc.uia, driver=drv, speed_profile="instant", held_modifiers_fn=lambda: set()),
                verifier=PostconditionVerifier(perc, top_windows_fn=lambda: [w]),
                workspace_root=base / "ws",
            )
            orch = ClosedLoopOrchestrator(reg, TaskPlanner(reg), checkpoint_store=cp)

            g = TaskGraph(
                "send draft",
                [
                    TaskNode("s1", "Draft", "write_workspace_doc", {"path": "d.txt", "content": "hi"}, status="verified"),
                    TaskNode("s2", "Send", "send_message", {"to": "ops@example.com"}, depends_on=["s1"], approval_id="apr_stale_123", status="queued"),
                ],
            )
            cp.save("task_apr", g, mode="drive", status="paused")
            review = cp.review_checkpoint("task_apr", orch)
            self.assertIn("s1", review.completed_steps)
            self.assertIn("s2", review.pending_steps)
            self.assertIn("s2", review.approval_required_steps)
            resumed, _warn = cp.prepare_resumable_graph("task_apr", orch)
            self.assertIsNotNone(resumed)
            send_node = next(n for n in resumed.nodes if n.step_id == "s2")
            self.assertEqual(send_node.approval_id, "")

    def test_07_browser_multitab_mfa_detection_and_pagination(self) -> None:
        sm = SessionManager()
        adapter = PlaywrightBrowserAdapter(sm, driver=_FakeTabDriver())
        t1 = adapter.open_tab("https://example.com/a")
        t2 = adapter.open_tab("https://example.com/b")
        self.assertTrue(t1["ok"] and t2["ok"])
        tabs = adapter.list_tabs()
        self.assertGreaterEqual(len(tabs), 2)
        self.assertTrue(adapter.switch_tab(t1["tab"]["tab_id"])["ok"])
        self.assertTrue(adapter.close_tab(t2["tab"]["tab_id"])["ok"])

        hit_mfa, msg_mfa = detect_auth_or_mfa_wall("Enter your 2FA code to continue", "https://example.com/login")
        self.assertTrue(hit_mfa)
        self.assertTrue(bool(msg_mfa))
        hit_clean, _ = detect_auth_or_mfa_wall("Welcome to the documentation home page", "https://example.com/docs")
        self.assertFalse(hit_clean)

        tables = extract_html_tables("<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>")
        self.assertEqual(tables, [[["A", "B"], ["1", "2"]]])

        pages = paginate_and_collect(lambda idx: ([f"page-{idx}"], idx < 2), max_pages=5)
        self.assertEqual(pages, ["page-1", "page-2"])

    def test_08_browser_safe_downloads_and_uploads(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            ok_dl = save_download_safely("report.csv", b"a,b\n1,2\n", ws)
            self.assertTrue(ok_dl["ok"])
            self.assertTrue(Path(ok_dl["path"]).is_file())

            bad_dl = save_download_safely("installer.exe", b"MZ", ws)
            self.assertFalse(bad_dl["ok"])

            good_file = ws / "notes.txt"
            good_file.write_text("ok", encoding="utf-8")
            env_file = ws / ".env"
            env_file.write_text("KEY=value", encoding="utf-8")
            self.assertTrue(prepare_file_upload(good_file, (ws,))["ok"])
            self.assertFalse(prepare_file_upload(env_file, (ws,))["ok"])
            self.assertFalse(prepare_file_upload(Path(td).parent / "outside.txt", (ws,))["ok"])


if __name__ == "__main__":
    unittest.main()
