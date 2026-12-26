"""CHIEF 4.0 Phase 3 Verification Suite — Centralized InputBroker, Safe App Adapters & PostconditionVerifier."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from chief.contracts import ActionRequest, CancellationToken, ErrorCode, ResultTruth, TargetRef
from chief.desktop import ChiefDesktopApp
from chief.executor import ChiefEngine, UIATarget
from chief.input_broker import (
    SPEED_PROFILES,
    InputBroker,
    LowLevelDriver,
    SavedWindowPlacement,
    SettingsAdapter,
    TextWorkspaceAdapter,
    WindowLayoutAdapter,
)
from chief.perception import PerceptionService, WindowInfo
from chief.session import SessionManager, StopController
from chief.storage import HistoryStore, RotatingLog
from chief.uia_adapter import UIAAdapter, UIAElementNode, UIAPatternResult, UITreeSnapshot
from chief.verifier import PostconditionSpec, PostconditionVerifier


class _FakeDriver(LowLevelDriver):
    """In-memory mock driver so pointer trajectories, clicks, drags, pastes, and releases run 100% deterministically."""

    def __init__(self, *, width: int = 1920, height: int = 1080, start_pos: tuple[int, int] = (100, 100)) -> None:
        self._w = width
        self._h = height
        self.pos = start_pos
        self.moves: list[tuple[int, int]] = []
        self.clicks: list[tuple[str, int, tuple[int, int]]] = []
        self.downs: list[str] = []
        self.ups: list[str] = []
        self.pastes: list[str] = []
        self.hotkeys: list[tuple[str, ...]] = []
        self.scrolls: list[int] = []
        self.releases: int = 0
        self.on_move_hook: Any = None

    def size(self) -> tuple[int, int]:
        return (self._w, self._h)

    def position(self) -> tuple[int, int]:
        return self.pos

    def move_to(self, x: int, y: int, duration: float = 0.0) -> None:
        self.pos = (int(x), int(y))
        self.moves.append(self.pos)
        if self.on_move_hook is not None:
            self.on_move_hook(len(self.moves), self.pos)

    def click(self, button: str = "left", clicks: int = 1) -> None:
        self.clicks.append((button, clicks, self.pos))

    def mouse_down(self, button: str = "left") -> None:
        self.downs.append(button)

    def mouse_up(self, button: str = "left") -> None:
        self.ups.append(button)

    def scroll(self, amount: int) -> None:
        self.scrolls.append(int(amount))

    def hotkey(self, *keys: str) -> None:
        self.hotkeys.append(tuple(keys))

    def paste_text(self, text: str) -> None:
        self.pastes.append(text)

    def release_all(self) -> int:
        self.releases += 1
        return 6


class _FakeRect:
    def __init__(self, left: int, top: int, right: int, bottom: int) -> None:
        self.left = left
        self.top = top
        self.right = right
        self.bottom = bottom


class _FakeInvokePattern:
    def __init__(self) -> None:
        self.invoked = 0

    def Invoke(self) -> None:
        self.invoked += 1


class _FakeValuePattern:
    def __init__(self) -> None:
        self.value = ""

    def SetValue(self, val: str) -> None:
        self.value = val


class _FakeCtrl:
    def __init__(
        self,
        *,
        name: str,
        control_type: str = "ButtonControl",
        automation_id: str = "",
        rect: tuple[int, int, int, int] = (200, 100, 300, 140),
        is_password: bool = False,
        is_enabled: bool = True,
        children: list[_FakeCtrl] | None = None,
        invoke_pat: _FakeInvokePattern | None = None,
        value_pat: _FakeValuePattern | None = None,
    ) -> None:
        self.Name = name
        self.ControlTypeName = control_type
        self.AutomationId = automation_id
        self.BoundingRectangle = _FakeRect(*rect)
        self.IsPassword = is_password
        self.IsEnabled = is_enabled
        self.IsOffscreen = False
        self._children = list(children or [])
        self._invoke = invoke_pat
        self._value = value_pat

    def GetChildren(self) -> list[_FakeCtrl]:
        return list(self._children)

    def GetInvokePattern(self) -> _FakeInvokePattern | None:
        return self._invoke

    def GetValuePattern(self) -> _FakeValuePattern | None:
        return self._value


class TestPhase3BrokerVerifier(unittest.TestCase):
    def test_01_a02_a12_uia_pattern_first_and_fresh_target_re_resolution(self) -> None:
        invoked_count = {"n": 0}
        values_set: dict[str, str] = {}

        nodes_box: dict[str, list[UIAElementNode]] = {
            "nodes": [
                UIAElementNode(
                    ref_id="#1",
                    name="Save",
                    role="button",
                    control_type="ButtonControl",
                    bounds=(200, 100, 300, 140),
                    automation_id="BtnSave",
                    window_hwnd=77,
                    app_id="editor.exe",
                    patterns=("invoke",),
                ),
                UIAElementNode(
                    ref_id="#2",
                    name="Search",
                    role="textbox",
                    control_type="EditControl",
                    bounds=(400, 100, 700, 140),
                    automation_id="SearchBox",
                    window_hwnd=77,
                    app_id="editor.exe",
                    patterns=("value",),
                ),
                UIAElementNode(
                    ref_id="#3",
                    name="Password",
                    role="password",
                    control_type="EditControl",
                    bounds=(400, 200, 700, 240),
                    automation_id="PwdBox",
                    is_password=True,
                    window_hwnd=77,
                    app_id="editor.exe",
                    patterns=("value",),
                ),
            ]
        }

        def _fake_tree(_hwnd: int | None) -> UITreeSnapshot:
            return UITreeSnapshot(window_hwnd=77, window_title="Editor", app_id="editor.exe", nodes=list(nodes_box["nodes"]))

        def _fake_pattern(node: UIAElementNode, pat: str, val: str) -> UIAPatternResult:
            if pat == "invoke":
                invoked_count["n"] += 1
                return UIAPatternResult(ok=True, pattern=pat, target_name=node.name, detail="invoked")
            if pat == "value":
                values_set[node.automation_id] = val
                return UIAPatternResult(ok=True, pattern=pat, target_name=node.name, detail=f"set:{val}")
            return UIAPatternResult(ok=False, pattern=pat, target_name=node.name, error_code=ErrorCode.PATTERN_UNSUPPORTED)

        uia = UIAAdapter(tree_provider=_fake_tree, pattern_runner=_fake_pattern)
        driver = _FakeDriver()
        sm = SessionManager(release_inputs_fn=driver.release_all)
        broker = InputBroker(sm, uia_adapter=uia, driver=driver, speed_profile="fast")

        # 1) Direct UIA InvokePattern executes WITHOUT moving the mouse pointer!
        r_inv = broker.execute(ActionRequest(action_type="uia_invoke", parameters={"automation_id": "BtnSave"}))
        self.assertEqual(r_inv.status, "attempted")
        self.assertEqual(invoked_count["n"], 1)
        self.assertEqual(len(driver.moves), 0)
        self.assertEqual(len(driver.clicks), 0)

        # 2) Direct UIA ValuePattern sets field value cleanly; password field is unconditionally blocked BEFORE pattern_runner!
        r_val = broker.execute(ActionRequest(action_type="set_value", parameters={"automation_id": "SearchBox", "value": "chief 4.0"}))
        self.assertEqual(r_val.status, "attempted")
        self.assertEqual(values_set.get("SearchBox"), "chief 4.0")

        r_pw = broker.execute(ActionRequest(action_type="set_value", parameters={"automation_id": "PwdBox", "value": "hunter2"}))
        self.assertEqual(r_pw.status, "denied")
        self.assertEqual(r_pw.truth, ResultTruth.BLOCKED)
        self.assertEqual(r_pw.error_code, ErrorCode.BLOCKED_BY_POLICY)
        self.assertNotIn("PwdBox", values_set)

        # 3) Fresh target re-resolution right before click (`A12`): button shifts from (250, 120) -> (650, 320)
        orig_ref = uia.resolve_target(automation_id="BtnSave")
        self.assertIsNotNone(orig_ref)
        self.assertEqual(orig_ref.center, (250, 120))
        nodes_box["nodes"][0] = UIAElementNode(
            ref_id="#1",
            name="Save",
            role="button",
            control_type="ButtonControl",
            bounds=(600, 300, 700, 340),
            automation_id="BtnSave",
            window_hwnd=77,
            app_id="editor.exe",
            patterns=("invoke",),
        )

        r_clk = broker.execute(ActionRequest(action_type="click", target_ref=orig_ref))
        self.assertEqual(r_clk.status, "attempted")
        self.assertEqual(driver.clicks[-1][2], (650, 320))

        # 4) Target disappears before click -> aborts cleanly with STALE_STATE instead of blind stale click!
        nodes_box["nodes"] = [nodes_box["nodes"][1]]
        clicks_before = len(driver.clicks)
        r_gone = broker.execute(ActionRequest(action_type="click", target_ref=orig_ref))
        self.assertEqual(r_gone.status, "failed")
        self.assertEqual(r_gone.error_code, ErrorCode.STALE_STATE)
        self.assertEqual(len(driver.clicks), clicks_before)

    def test_02_a08_a09_configurable_pointer_speed_mid_move_stop_and_release(self) -> None:
        driver = _FakeDriver(start_pos=(100, 100))
        cursor_box = {"pos": (100, 100)}
        sm = SessionManager(release_inputs_fn=driver.release_all)
        sm.stop_controller._cursor_reader = lambda: cursor_box["pos"]
        ownership_events: list[dict[str, Any]] = []
        sm.bus.subscribe("pointer_ownership", lambda _t, d: ownership_events.append(d))

        broker = InputBroker(sm, driver=driver, speed_profile="teach")
        self.assertEqual(broker.speed_profile, "teach")
        self.assertEqual(SPEED_PROFILES["teach"][1], 12)

        # 1) Full smooth move in 'teach' mode visits 12 waypoints and toggles pointer_ownership True -> False
        r_mv = broker.execute(ActionRequest(action_type="move", parameters={"_resolved_px": 700, "_resolved_py": 500, "x": 500, "y": 500}))
        self.assertEqual(r_mv.status, "attempted")
        self.assertEqual(len(driver.moves), 12)
        self.assertEqual(ownership_events[0]["owns_pointer"], True)
        self.assertEqual(ownership_events[-1]["owns_pointer"], False)
        self.assertFalse(broker.owns_pointer)

        # 2) Mid-move cancellation via CancellationToken aborts before click and calls release_all()
        driver.moves.clear()
        driver.clicks.clear()
        tok = CancellationToken()

        def _trip_stop(step_idx: int, pos: tuple[int, int]) -> None:
            cursor_box["pos"] = pos
            if step_idx == 3:
                tok.cancel("emergency_stop")

        driver.on_move_hook = _trip_stop
        r_stop = broker.execute(
            ActionRequest(action_type="click", parameters={"_resolved_px": 900, "_resolved_py": 700}, cancel_token=tok)
        )
        self.assertEqual(r_stop.status, "cancelled")
        self.assertEqual(r_stop.error_code, ErrorCode.CANCELLED)
        self.assertEqual(len(driver.moves), 3)
        self.assertEqual(len(driver.clicks), 0)
        self.assertGreaterEqual(driver.releases, 1)
        self.assertFalse(broker.owns_pointer)

        # 3) Mid-drag human physical mouse takeover aborts drag, lifts mouse button in finally:, and releases inputs
        driver.on_move_hook = None
        driver.moves.clear()
        driver.downs.clear()
        driver.ups.clear()
        drag_tok = CancellationToken()
        sm.stop_controller.arm(drag_tok, mode="drive")

        def _human_yank(step_idx: int, pos: tuple[int, int]) -> None:
            if step_idx == 16:
                # Simulate human grabbing mouse 220px away mid-drag (after 12-step move to start + mouse_down)
                cursor_box["pos"] = (pos[0] + 220, pos[1] + 180)
            else:
                cursor_box["pos"] = pos

        driver.on_move_hook = _human_yank
        r_drag = broker.execute(
            ActionRequest(action_type="drag", parameters={"points": [[100, 100], [800, 800]]}, cancel_token=drag_tok)
        )
        self.assertEqual(r_drag.status, "cancelled")
        self.assertEqual(r_drag.error_code, ErrorCode.USER_TAKEOVER)
        self.assertEqual(len(driver.downs), 1)
        self.assertEqual(driver.ups.count("left"), 1)

    def test_03_pre_type_held_modifier_and_focused_password_shield(self) -> None:
        driver = _FakeDriver()
        sm = SessionManager(release_inputs_fn=driver.release_all)
        held_box: set[str] = {"ctrl"}
        focus_box: dict[str, Any] = {"ctrl": UIATarget(name="Notes", control_type="EditControl", rect=(0, 0, 200, 40), is_password=False)}

        broker = InputBroker(
            sm,
            driver=driver,
            held_modifiers_fn=lambda: set(held_box),
            focused_inspector=lambda: focus_box["ctrl"],
            point_inspector=lambda _x, _y: focus_box["ctrl"],
        )

        # 1) Held Ctrl modifier blocks typing (prevents firing stray Ctrl+W / Ctrl+Q shortcuts!)
        r_held = broker.execute(ActionRequest(action_type="type", parameters={"text": "hello"}))
        self.assertEqual(r_held.status, "denied")
        self.assertEqual(r_held.error_code, ErrorCode.BLOCKED_BY_POLICY)
        self.assertEqual(driver.pastes, [])

        # 2) Clear modifiers, focus a password field -> typing AND coordinate clicking are both blocked!
        held_box.clear()
        focus_box["ctrl"] = UIATarget(name="Account Password", control_type="EditControl", rect=(0, 0, 200, 40), is_password=True)
        r_pw_type = broker.execute(ActionRequest(action_type="type", parameters={"text": "secret"}))
        self.assertEqual(r_pw_type.status, "denied")
        self.assertEqual(r_pw_type.truth, ResultTruth.BLOCKED)
        self.assertEqual(driver.pastes, [])

        r_pw_click = broker.execute(ActionRequest(action_type="click", parameters={"_resolved_px": 100, "_resolved_py": 20}))
        self.assertEqual(r_pw_click.status, "denied")
        self.assertEqual(driver.clicks, [])

        # 3) Normal focused edit control -> types cleanly
        focus_box["ctrl"] = UIATarget(name="Document Body", control_type="EditControl", rect=(0, 0, 400, 300), is_password=False)
        r_ok = broker.execute(ActionRequest(action_type="type", parameters={"text": "Hello CHIEF 4.0"}))
        self.assertEqual(r_ok.status, "attempted")
        self.assertEqual(driver.pastes, ["Hello CHIEF 4.0"])

    def test_04_postcondition_verifier_truthful_states(self) -> None:
        win_box = {
            "win": WindowInfo(hwnd=301, title="Project Plan - Notepad", class_name="Notepad", process_name="notepad.exe", bounds=(100, 100, 900, 700)),
            "nodes": [
                UIAElementNode(
                    ref_id="#1",
                    name="Format",
                    role="menuitem",
                    control_type="MenuItemControl",
                    bounds=(120, 130, 180, 155),
                    automation_id="FormatMenu",
                )
            ],
            "img": Image.new("RGB", (640, 400), (25, 25, 25)),
        }
        svc = PerceptionService(
            uia_adapter=UIAAdapter(
                tree_provider=lambda _h: UITreeSnapshot(
                    window_hwnd=301,
                    window_title=win_box["win"].title,
                    app_id="notepad.exe",
                    nodes=list(win_box["nodes"]),
                )
            ),
            capture_fn=lambda: win_box["img"],
            window_fn=lambda: win_box["win"],
            ocr_fn=lambda _im: [],
        )
        verifier = PostconditionVerifier(svc, top_windows_fn=lambda: [win_box["win"]])

        # 1) Unchecked action -> ATTEMPTED_UNVERIFIED (never falsely VERIFIED!)
        v_none = verifier.verify(None)
        self.assertFalse(v_none.verified)
        self.assertEqual(v_none.truth, ResultTruth.ATTEMPTED_UNVERIFIED)

        # 2) Window title, process, UIA presence/absence, and window bounds checks
        self.assertEqual(verifier.verify("window:Project Plan").truth, ResultTruth.VERIFIED)
        self.assertEqual(verifier.verify("process:notepad.exe").truth, ResultTruth.VERIFIED)
        self.assertEqual(verifier.verify({"kind": "uia_element_present", "automation_id": "FormatMenu"}).truth, ResultTruth.VERIFIED)
        self.assertEqual(verifier.verify("uia_absent:Unsaved Error Dialog").truth, ResultTruth.VERIFIED)
        self.assertEqual(
            verifier.verify({"kind": "window_bounds_near", "bounds": [105, 102, 898, 704], "tolerance_px": 10}, window_hwnd=301).truth,
            ResultTruth.VERIFIED,
        )

        # 3) File creation & content postcondition + failure timeout when missing
        with tempfile.TemporaryDirectory() as td:
            doc = Path(td) / "summary.md"
            v_miss = verifier.verify({"kind": "file_exists", "path": str(doc)}, timeout_ms=90, poll_interval_s=0.03)
            self.assertFalse(v_miss.verified)
            self.assertEqual(v_miss.truth, ResultTruth.FAILED)
            self.assertEqual(v_miss.error_code, ErrorCode.TARGET_NOT_FOUND)

            doc.write_text("# CHIEF 4.0 Milestone\nVerified output.\n", encoding="utf-8")
            self.assertEqual(verifier.verify({"kind": "file_contains", "path": str(doc), "value": "Verified output."}).truth, ResultTruth.VERIFIED)

        # 4) Screen change postcondition
        before = win_box["img"].copy()
        changed = before.copy()
        ImageDraw.Draw(changed).rectangle((50, 50, 500, 320), fill=(240, 240, 240))
        win_box["img"] = changed
        self.assertEqual(verifier.verify("screen_changed", before_image=before, timeout_ms=120).truth, ResultTruth.VERIFIED)

    def test_05_safe_windows_adapters_workspace_file_window_layout_and_settings(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "workspace"
            adapter = TextWorkspaceAdapter(ws)

            # 1) Create, append, read inside workspace
            ok_w, path_w, _ = adapter.write_document("notes/todo.md", "# Tasks\n- Phase 3\n")
            self.assertTrue(ok_w)
            self.assertIsNotNone(path_w)
            ok_a, _, _ = adapter.write_document("notes/todo.md", "- Phase 4\n", append=True)
            self.assertTrue(ok_a)
            ok_r, content, _ = adapter.read_document("notes/todo.md")
            self.assertTrue(ok_r)
            self.assertIn("- Phase 3", content)
            self.assertIn("- Phase 4", content)

            # 2) Path traversal outside workspace & secret `.env` write are blocked
            ok_esc, _, err_esc = adapter.write_document("../outside.txt", "escape")
            self.assertFalse(ok_esc)
            self.assertIn("outside allowed workspace", err_esc)
            ok_env, _, _ = adapter.write_document(".env", "SECRET=1")
            self.assertFalse(ok_env)

        # 3) SettingsAdapter safe URI mapping & dry-run
        self.assertEqual(SettingsAdapter.resolve_uri("bluetooth settings"), "ms-settings:bluetooth")
        self.assertEqual(SettingsAdapter.resolve_uri("microphone"), "ms-settings:privacy-microphone")
        ok_s, msg_s = SettingsAdapter.open_page("display", dry_run=True)
        self.assertTrue(ok_s)
        self.assertIn("ms-settings:display", msg_s)
        ok_bad, _ = SettingsAdapter.open_page("registry hack", dry_run=True)
        self.assertFalse(ok_bad)

        # 4) WindowLayoutAdapter graceful handling on invalid HWND (0)
        wla = WindowLayoutAdapter()
        self.assertIsNone(wla.get_bounds(0))
        self.assertFalse(wla.move_resize(0, 0, 0, 800, 600))
        self.assertFalse(wla.restore(SavedWindowPlacement(hwnd=0, bounds=(0, 0, 800, 600))))

    def test_06_engine_broker_postcondition_and_desktop_speed_wiring(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            driver = _FakeDriver()
            sm = SessionManager(release_inputs_fn=driver.release_all)
            win_box = {
                "win": WindowInfo(hwnd=501, title="Notes - Notepad", class_name="Notepad", process_name="notepad.exe", bounds=(0, 0, 1000, 700))
            }
            perc = PerceptionService(
                uia_adapter=UIAAdapter(tree_provider=lambda _h: UITreeSnapshot(window_hwnd=501, window_title=win_box["win"].title)),
                capture_fn=lambda: Image.new("RGB", (800, 600), (15, 15, 15)),
                window_fn=lambda: win_box["win"],
                ocr_fn=lambda _im: [],
            )
            broker = InputBroker(sm, uia_adapter=perc.uia, driver=driver, speed_profile="fast", held_modifiers_fn=lambda: set())
            verifier = PostconditionVerifier(perc, top_windows_fn=lambda: [win_box["win"]])
            eng = ChiefEngine(
                history=HistoryStore(base / "hist"),
                logger=RotatingLog(base / "logs"),
                session_mgr=sm,
                perception=perc,
                input_broker=broker,
                verifier=verifier,
            )
            # Ensure non-password focused inspect for typing test
            eng.uia.inspect_focused = lambda: UIATarget(name="Editor", control_type="EditControl", rect=(10, 10, 500, 400), is_password=False)

            # 1) Unpatched ChiefEngine routes instant typing directly through InputBroker!
            with patch("chief.executor._clear_chief_hud_for_screen_action", return_value="Notes - Notepad"):
                res_ok = eng.execute("type hello broker", mode="drive", provider="fake:demo")
            self.assertTrue(res_ok.ok)
            self.assertEqual(driver.pastes, ["hello broker"])

            # 2) Planner step with unmet `expect` postcondition reports truthful error instead of false success!
            fake_events = [({"do": "scroll", "amount": -240, "expect": "window:NonExistentWindowXYZ", "verify_timeout_ms": 80}, "fake:demo")]
            with (
                patch("chief.executor._clear_chief_hud_for_screen_action", return_value="Notes - Notepad"),
                patch("chief.executor.capture_screen", return_value=Image.new("RGB", (800, 600), (15, 15, 15))),
                patch("chief.executor.wait_until_settled", return_value=(Image.new("RGB", (800, 600), (15, 15, 15)), 5.0, False)),
                patch("chief.executor.stream_actions_with_failover", return_value=iter(fake_events)),
            ):
                res_fail = eng.execute("scroll down and verify missing window", mode="drive", provider="fake:demo")
            self.assertFalse(res_fail.ok)
            self.assertEqual(res_fail.status, "error")
            self.assertIn("Postcondition failed", res_fail.error)
            self.assertEqual(res_fail.steps[-1].status, "error")

            # 3) ChiefDesktopApp exposes speed catalog and live-updates InputBroker.speed_profile
            app = ChiefDesktopApp(port=0, settings_path=base / "desktop.json", history_dir=base / "app_hist")
            snap = app.snapshot_state(include_catalog=True)
            self.assertIn("teach", snap["catalog"]["speeds"])
            self.assertEqual(app.engine.input_broker.speed_profile, "balanced")
            app.update_settings({"mouse_speed": "teach"})
            self.assertEqual(app.engine.input_broker.speed_profile, "teach")


if __name__ == "__main__":
    unittest.main()
