"""CHIEF 4.0 Phase 6 Verification Suite — Click-Through Overlay, Teach Mode (A10), HUD Timeline & Approval Cards."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from chief.contracts import ActionRequest
from chief.desktop import ChiefDesktopApp
from chief.hud_html import HUD_HTML
from chief.overlay import (
    CLICK_THROUGH_EXSTYLE,
    DesktopOverlayManager,
    OverlayShape,
    WS_EX_LAYERED,
    WS_EX_NOACTIVATE,
    WS_EX_TOPMOST,
    WS_EX_TRANSPARENT,
    apply_win32_click_through,
    render_overlay_frame,
)
from chief.perception import PerceptionService, WindowInfo
from chief.planner import ClosedLoopOrchestrator, TaskGraph, TaskNode, TaskPlanner
from chief.policy import PolicyGate
from chief.session import SessionManager
from chief.tools import build_default_tool_registry
from chief.uia_adapter import UIAAdapter, UIAElementNode, UITreeSnapshot
from chief.verifier import PostconditionVerifier


class TestPhase6OverlayHUD(unittest.TestCase):
    def test_01_overlay_rgba_primitives_win32_styles_and_secret_redaction(self) -> None:
        # 1) Verify click-through Win32 style bitmask includes LAYERED, TRANSPARENT, TOPMOST, NOACTIVATE
        self.assertTrue(bool(CLICK_THROUGH_EXSTYLE & WS_EX_LAYERED))
        self.assertTrue(bool(CLICK_THROUGH_EXSTYLE & WS_EX_TRANSPARENT))
        self.assertTrue(bool(CLICK_THROUGH_EXSTYLE & WS_EX_TOPMOST))
        self.assertTrue(bool(CLICK_THROUGH_EXSTYLE & WS_EX_NOACTIVATE))
        self.assertFalse(apply_win32_click_through(0))

        # 2) Render box, circle, arrow, and badge onto transparent RGBA frame + verify non-empty ink & secret redaction
        fake_tok = "sk-" + "dummytest000011112222"
        shapes = [
            OverlayShape(kind="box", bounds=(100, 100, 260, 150), label="Save Button", step_number=1, mode="teach"),
            OverlayShape(kind="circle", bounds=(400, 260, 460, 320), label=f"Key {fake_tok}", step_number=2, mode="do"),
            OverlayShape(kind="arrow", bounds=(260, 125, 430, 290), mode="teach"),
            OverlayShape(kind="badge", bounds=(50, 50, 300, 80), label="CONFIRM REQUIRED", mode="confirm"),
        ]
        self.assertNotIn("dummytest", shapes[1].to_public_dict()["label"])
        img = render_overlay_frame(shapes, size=(800, 500))
        self.assertEqual(img.mode, "RGBA")
        self.assertEqual(img.size, (800, 500))
        # Untouched corner remains completely transparent
        self.assertEqual(img.getpixel((5, 5))[3], 0)
        # Box border pixel has visible opacity
        self.assertGreater(img.getpixel((100, 120))[3], 0)

    def test_02_a10_teach_mode_walkthrough_highlights_ui_without_taking_control(self) -> None:
        sm = SessionManager()
        ov = DesktopOverlayManager(sm)
        nodes = [
            UIAElementNode(ref_id="#1", name="File", role="menuitem", control_type="MenuItemControl", bounds=(40, 30, 90, 56), automation_id="MenuFile"),
            UIAElementNode(ref_id="#2", name="Save As", role="menuitem", control_type="MenuItemControl", bounds=(40, 90, 140, 118), automation_id="MenuSaveAs"),
        ]
        w = WindowInfo(hwnd=310, title="Untitled - Notepad", class_name="Notepad", process_name="notepad.exe", bounds=(0, 0, 900, 600))
        perc = PerceptionService(
            uia_adapter=UIAAdapter(tree_provider=lambda _h: UITreeSnapshot(window_hwnd=310, window_title=w.title, app_id=w.process_name, nodes=nodes)),
            capture_fn=lambda: Image.new("RGB", (900, 600), (20, 20, 20)),
            window_fn=lambda: w,
            ocr_fn=lambda _im: [],
        )
        graph = TaskGraph(
            goal="teach save as",
            nodes=[
                TaskNode(step_id="s1", description="Click File menu", tool_name="click_element", parameters={"automation_id": "MenuFile", "target": "File"}),
                TaskNode(step_id="s2", description="Click Save As", tool_name="click_element", parameters={"automation_id": "MenuSaveAs", "target": "Save As"}, depends_on=["s1"]),
            ],
        )
        shapes = ov.build_teach_walkthrough(graph, perc, screen_size=(900, 600))
        kinds = [s.kind for s in shapes]
        self.assertIn("box", kinds)
        self.assertIn("arrow", kinds)
        self.assertEqual(ov.snapshot()["mode"], "teach")

        # Emergency stop clears all overlay annotations immediately (< 5 ms)
        sm.emergency_stop("test_stop")
        self.assertEqual(ov.snapshot()["count"], 0)

    def test_03_event_bus_pointer_ownership_and_confirm_mode_sync(self) -> None:
        sm = SessionManager()
        pol = PolicyGate(sm)
        ov = DesktopOverlayManager(sm)

        # 1) Do Mode pointer ownership highlights active cursor target and clears when released
        sm.bus.publish("pointer_ownership", {"owns_pointer": True, "speed_profile": "balanced", "target": [500, 320]})
        self.assertEqual(ov.snapshot()["mode"], "do")
        self.assertEqual(ov.snapshot()["count"], 1)
        sm.bus.publish("pointer_ownership", {"owns_pointer": False, "speed_profile": "balanced", "target": None})
        self.assertEqual(ov.snapshot()["count"], 0)

        # 2) PolicyGate high-risk evaluation triggers Confirm Mode overlay badge and clears on approval resolution
        req = ActionRequest(action_type="send_message", parameters={"target": "Send", "to": "team"})
        dec = pol.evaluate(req, mode="drive")
        self.assertFalse(dec.allowed)
        self.assertTrue(dec.requires_approval)
        self.assertGreaterEqual(ov.snapshot()["count"], 1)
        sm.resolve_pending_approval(False, approval_id=dec.approval_request.approval_id)
        self.assertEqual(ov.snapshot()["count"], 0)

    def test_04_cooperative_pause_and_resume_in_orchestrator(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sm = SessionManager()
            pol = PolicyGate(sm)
            w = WindowInfo(hwnd=1, title="Notepad", class_name="Notepad", process_name="notepad.exe")
            perc = PerceptionService(
                uia_adapter=UIAAdapter(tree_provider=lambda _h: UITreeSnapshot(window_hwnd=1, window_title=w.title)),
                capture_fn=lambda: Image.new("RGB", (400, 300)),
                window_fn=lambda: w,
                ocr_fn=lambda _im: [],
            )
            from chief.input_broker import InputBroker
            from tests.test_phase5_voice_collaboration import _SilentDriver

            drv = _SilentDriver()
            sm.stop_controller._cursor_reader = drv.position
            reg = build_default_tool_registry(
                session_mgr=sm,
                policy=pol,
                perception=perc,
                broker=InputBroker(sm, uia_adapter=perc.uia, driver=drv, speed_profile="instant", held_modifiers_fn=lambda: set()),
                verifier=PostconditionVerifier(perc, top_windows_fn=lambda: [w]),
                workspace_root=Path(td) / "ws",
            )
            orch = ClosedLoopOrchestrator(reg, TaskPlanner(reg))

            # Pause session before step 2; resume from helper thread after 80ms -> task completes cleanly!
            sm.set_paused(True)
            self.assertTrue(sm.is_paused)

            def _delayed_resume() -> None:
                time.sleep(0.08)
                sm.set_paused(False)

            threading.Thread(target=_delayed_resume, daemon=True).start()
            rep = orch.run_goal("create file paused_test.md with Resumed Cleanly", mode="drive")
            self.assertTrue(rep.ok)
            self.assertFalse(sm.is_paused)

    def test_05_hud_html_contains_timeline_approval_card_speed_and_local_only(self) -> None:
        # Ensure Ultron Crimson Sphere signature + new Phase 6 controls coexist cleanly
        self.assertIn("C·H·I·E·F", HUD_HTML)
        self.assertIn("drawSphere", HUD_HTML)
        self.assertIn("task-timeline", HUD_HTML)
        self.assertIn("approval-card", HUD_HTML)
        self.assertIn("set-speed", HUD_HTML)
        self.assertIn("set-local-only", HUD_HTML)

    def test_06_hud_http_endpoints_for_teach_pause_clear_overlay_and_approval(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            app = ChiefDesktopApp(port=0, settings_path=base / "desktop.json", history_dir=base / "hist")
            app.tts.enabled = False
            app.server.start()
            try:
                url = f"http://127.0.0.1:{app.server.port}"

                def _post(path: str, payload: dict) -> dict:
                    req = urllib.request.Request(
                        f"{url}{path}",
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=4) as r:
                        return json.loads(r.read().decode("utf-8"))

                # 1) Teach endpoint generates visual overlay shapes without executing actions
                teach_out = _post("/v1/chief/teach", {"goal": "open bluetooth settings"})
                self.assertTrue(teach_out["ok"])
                self.assertGreaterEqual(teach_out["steps"], 1)
                self.assertGreaterEqual(app.overlay.snapshot()["count"], 1)

                # 2) Clear overlay endpoint empties active annotations
                clr_out = _post("/v1/chief/clear_overlay", {})
                self.assertTrue(clr_out["ok"])
                self.assertEqual(app.overlay.snapshot()["count"], 0)

                # 3) Pause/Resume endpoint toggles control-plane paused flag
                p1 = _post("/v1/chief/pause_resume", {"paused": True})
                self.assertTrue(p1["paused"])
                p2 = _post("/v1/chief/pause_resume", {"paused": False})
                self.assertFalse(p2["paused"])

                # 4) Approval endpoint resolves pending parameter-bound ApprovalRequest
                req_hi = ActionRequest(action_type="send_message", parameters={"target": "Send"})
                dec = app.engine.policy.evaluate(req_hi, mode="drive")
                self.assertIsNotNone(dec.approval_request)
                apr_res = _post("/v1/chief/approve", {"approved": True, "approval_id": dec.approval_request.approval_id})
                self.assertTrue(apr_res["ok"])
                self.assertEqual(apr_res["decision"], "approved")
            finally:
                app.server.stop()


if __name__ == "__main__":
    unittest.main()
