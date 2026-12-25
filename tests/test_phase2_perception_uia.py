"""CHIEF 4.0 Phase 2 Verification Suite — PerceptionService, Semantic UIA Tree/Patterns & Windows OCR."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from chief.contracts import ErrorCode
from chief.executor import ChiefEngine
from chief.perception import (
    OcrRegion,
    PerceptionService,
    WindowInfo,
    compute_changed_regions,
    extract_active_browser_tab,
    get_dpi_scale,
    get_monitors_info,
    run_windows_ocr,
)
from chief.server import ChiefMCPServer
from chief.storage import HistoryStore
from chief.uia_adapter import (
    UIAAdapter,
    UIAElementNode,
    UIAPatternResult,
    UITreeSnapshot,
)


class TestPhase2PerceptionUIA(unittest.TestCase):
    def test_01_monitors_dpi_and_incremental_changed_regions(self) -> None:
        scale = get_dpi_scale(0)
        self.assertGreaterEqual(scale, 0.75)
        self.assertLessEqual(scale, 4.0)

        mons = get_monitors_info()
        self.assertGreaterEqual(len(mons), 1)
        self.assertGreater(mons[0].width, 0)
        self.assertGreater(mons[0].height, 0)

        # Incremental tile-level changed_regions + static screenshot_ref reuse
        base_img = Image.new("RGB", (800, 500), (20, 20, 20))
        luma1, ratio1, regs1 = compute_changed_regions(None, base_img)
        self.assertEqual(ratio1, 1.0)
        self.assertEqual(regs1, [(0, 0, 800, 500)])

        # Identical frame -> 0 changed regions, 0.0 ratio
        luma2, ratio2, regs2 = compute_changed_regions(luma1, base_img)
        self.assertEqual(ratio2, 0.0)
        self.assertEqual(regs2, [])

        # Modify ONLY bottom-right quadrant -> changed_regions isolates bottom-right tiles!
        edited = base_img.copy()
        ImageDraw.Draw(edited).rectangle((650, 380, 780, 480), fill=(250, 250, 250))
        _luma3, ratio3, regs3 = compute_changed_regions(luma2, edited)
        self.assertGreater(ratio3, 0.005)
        self.assertTrue(regs3)
        for rx1, ry1, _rx2, _ry2 in regs3:
            self.assertGreaterEqual(rx1, 500)
            self.assertGreaterEqual(ry1, 300)

    def test_02_rolling_context_focus_switch_and_secure_desktop_pause(self) -> None:
        uia_calls: list[int | None] = []

        def _fake_tree(hwnd: int | None) -> UITreeSnapshot:
            uia_calls.append(hwnd)
            return UITreeSnapshot(
                window_hwnd=hwnd or 101,
                window_title="Untitled - Notepad",
                app_id="notepad.exe",
                nodes=[
                    UIAElementNode(
                        ref_id="#1",
                        name="Save",
                        role="button",
                        control_type="ButtonControl",
                        bounds=(100, 50, 180, 84),
                        automation_id="FileSave",
                        window_hwnd=hwnd or 101,
                        app_id="notepad.exe",
                        patterns=("invoke",),
                    )
                ],
            )

        state_box = {
            "win": WindowInfo(hwnd=101, title="Untitled - Notepad", class_name="Notepad", process_name="notepad.exe", bounds=(0, 0, 1200, 800)),
            "img": Image.new("RGB", (800, 600), (30, 30, 30)),
        }
        svc = PerceptionService(
            uia_adapter=UIAAdapter(tree_provider=_fake_tree),
            capture_fn=lambda: state_box["img"],
            window_fn=lambda: state_box["win"],
            ocr_fn=lambda _im: [],
            uia_cache_ttl_s=5.0,
        )

        # First observation populates cache
        b1 = svc.observe()
        self.assertEqual(len(uia_calls), 1)
        self.assertFalse(b1.focus_changed)
        ref1 = b1.state.screenshot_ref
        self.assertTrue(ref1.startswith("frm_"))

        # Second observation on same unchanged window reuses UIA cache AND screenshot_ref
        b2 = svc.observe()
        self.assertEqual(len(uia_calls), 1)
        self.assertEqual(b2.state.screenshot_ref, ref1)

        # Window switch -> invalidates UIA cache immediately!
        state_box["win"] = WindowInfo(
            hwnd=202,
            title="Docs - Google Chrome",
            class_name="Chrome_WidgetWin_1",
            process_name="chrome.exe",
            bounds=(0, 0, 1400, 900),
        )
        b3 = svc.observe()
        self.assertTrue(b3.focus_changed)
        self.assertTrue(b3.layout_invalidated)
        self.assertEqual(len(uia_calls), 2)
        self.assertEqual(extract_active_browser_tab(state_box["win"]), "chrome: Docs")

        # UAC / Lock screen secure desktop pauses capture safely without grabbing frames!
        state_box["win"] = WindowInfo(hwnd=999, title="User Account Control", process_name="consent.exe")
        b_sec = svc.observe()
        self.assertTrue(b_sec.paused_secure_desktop)
        self.assertIsNone(b_sec.frame)
        self.assertEqual(b_sec.state.foreground_window, "[SECURE_DESKTOP]")

    def test_03_semantic_uia_automation_id_priority_and_password_pattern_block(self) -> None:
        # Two "Submit" buttons: #1 has no matching aid, #2 has exact aid="PrimaryCheckoutSubmit"
        n1 = UIAElementNode("#1", "Submit", "button", "ButtonControl", (50, 50, 150, 90), automation_id="CancelStub")
        n2 = UIAElementNode("#2", "Submit", "button", "ButtonControl", (300, 400, 440, 450), automation_id="PrimaryCheckoutSubmit", patterns=("invoke",))
        pw = UIAElementNode("#3", "Account Password", "edit", "EditControl", (300, 200, 520, 240), automation_id="PwdInput", is_password=True, patterns=("value",))
        cust = UIAElementNode("#4", "", "custom", "CustomControl", (50, 120, 600, 500), unsupported_custom=True)

        snap = UITreeSnapshot(window_hwnd=55, window_title="App", app_id="app.exe", nodes=[n1, n2, pw, cust], has_unsupported_custom=True)

        # Stable automation_id beats positional order (#1)
        picked = snap.find_best(automation_id="PrimaryCheckoutSubmit", name="Submit", role="button")
        self.assertEqual(picked, n2)

        # Compact table redacts password fields and tags custom controls
        compact = snap.format_compact()
        self.assertIn("[PASSWORD-BLOCKED]", compact)
        self.assertNotIn("Account Password", compact)
        self.assertIn("[custom-fallback]", compact)

        # Pattern runner executes safe button Invoke, but HARD-DENIES password field SetValue / Invoke!
        invoked: list[tuple[str, str, str]] = []
        adapter = UIAAdapter(
            tree_provider=lambda _h: snap,
            pattern_runner=lambda node, pat, val: (
                invoked.append((node.ref_id, pat, val)) or UIAPatternResult(True, pat, node.name)
            ),
        )
        ok_inv = adapter.execute_pattern(n2, "invoke")
        self.assertTrue(ok_inv.ok)
        self.assertEqual(invoked, [("#2", "invoke", "")])

        bad_pw = adapter.execute_pattern(pw, "value", value="secret123")
        self.assertFalse(bad_pw.ok)
        self.assertEqual(bad_pw.error_code, ErrorCode.BLOCKED_BY_POLICY)
        self.assertEqual(len(invoked), 1)  # Password runner was NEVER invoked!

        # Elevated UIPI access-denied window reports cleanly without crashing
        denied_adapter = UIAAdapter(
            tree_provider=lambda _h: UITreeSnapshot(window_hwnd=77, window_title="Admin Tool", access_denied=True, error="access_denied")
        )
        res_den = denied_adapter.execute_pattern(n2.to_target_ref(), "invoke")
        self.assertFalse(res_den.ok)
        self.assertEqual(res_den.error_code, ErrorCode.PERMISSION_DENIED)

    def test_04_a12_stale_target_and_fresh_re_resolution_on_moved_or_closed_element(self) -> None:
        current_nodes = [
            UIAElementNode("#1", "Confirm Order", "button", "ButtonControl", (200, 200, 340, 250), automation_id="BtnConfirm", window_hwnd=42)
        ]
        adapter = UIAAdapter(tree_provider=lambda _h: UITreeSnapshot(window_hwnd=42, window_title="Shop", nodes=list(current_nodes)))

        initial_ref = adapter.resolve_target(automation_id="BtnConfirm", name="Confirm Order", role="button")
        self.assertIsNotNone(initial_ref)
        assert initial_ref is not None
        self.assertEqual(initial_ref.center, (270, 225))

        # 1) Window resizes / button moves to (600, 500..740, 550) -> re_resolve_fresh returns updated coordinates!
        current_nodes[0] = UIAElementNode(
            "#1", "Confirm Order", "button", "ButtonControl", (600, 500, 740, 550), automation_id="BtnConfirm", window_hwnd=42
        )
        refreshed = adapter.re_resolve_fresh(initial_ref)
        self.assertIsNotNone(refreshed)
        assert refreshed is not None
        self.assertEqual(refreshed.center, (670, 525))
        self.assertFalse(refreshed.is_stale())

        # 2) Dialog closes / button disappears -> re_resolve_fresh returns None (prevents blind click!)
        current_nodes.clear()
        self.assertIsNone(adapter.re_resolve_fresh(initial_ref))

    def test_05_ocr_fallback_hybrid_grounding_and_windows_ocr_ephemeral_cleanup(self) -> None:
        # Empty/custom canvas window forces PerceptionService to fall back to OCR visual grounding
        canvas_snap = UITreeSnapshot(
            window_hwnd=88,
            window_title="Canvas Studio",
            app_id="studio.exe",
            nodes=[UIAElementNode("#1", "", "custom", "CustomControl", (0, 0, 1200, 800), unsupported_custom=True)],
            has_unsupported_custom=True,
        )
        ocr_calls = 0

        def _fake_ocr(_img: Image.Image) -> list[OcrRegion]:
            nonlocal ocr_calls
            ocr_calls += 1
            return [
                OcrRegion(text="Deploy Release", bounds=(820, 40, 980, 82), confidence=0.94),
                OcrRegion(text="Save Draft", bounds=(640, 40, 790, 82), confidence=0.91),
            ]

        svc = PerceptionService(
            uia_adapter=UIAAdapter(tree_provider=lambda _h: canvas_snap),
            capture_fn=lambda: Image.new("RGB", (1200, 800), (18, 18, 24)),
            window_fn=lambda: WindowInfo(hwnd=88, title="Canvas Studio", process_name="studio.exe", bounds=(0, 0, 1200, 800)),
            ocr_fn=_fake_ocr,
        )
        bundle = svc.observe(run_ocr="auto")
        self.assertEqual(ocr_calls, 1)  # Triggered automatically because has_unsupported_custom=True
        target = svc.ground_target("Deploy Release", bundle=bundle)
        self.assertIsNotNone(target)
        assert target is not None
        self.assertEqual(target.center, (900, 61))
        self.assertEqual(target.role, "ocr_text")

        # Verify built-in Windows OCR leaves zero leftover chief_ocr_*.bmp temp files
        if os.name == "nt":
            test_im = Image.new("RGB", (420, 120), (255, 255, 255))
            ImageDraw.Draw(test_im).text((30, 40), "CHIEF OCR READY", fill=(0, 0, 0))
            _ = run_windows_ocr(test_im, timeout_s=6.0)
            leftovers = list(Path(tempfile.gettempdir()).glob("chief_ocr_*.bmp"))
            self.assertEqual(leftovers, [])

    def test_06_mcp_ui_tree_tool_and_planner_uia_untrusted_envelope(self) -> None:
        fake_snap = UITreeSnapshot(
            window_hwnd=303,
            window_title="Notepad",
            app_id="notepad.exe",
            nodes=[
                UIAElementNode("#1", "File", "menuitem", "MenuItemControl", (10, 30, 50, 55), automation_id="MenuBarFile", patterns=("expand_collapse",)),
                UIAElementNode("#2", "Secret Pin", "edit", "EditControl", (10, 80, 200, 110), is_password=True),
            ],
        )
        svc = PerceptionService(
            uia_adapter=UIAAdapter(tree_provider=lambda _h: fake_snap),
            capture_fn=lambda: Image.new("RGB", (1920, 1080), (15, 15, 15)),
            window_fn=lambda: WindowInfo(hwnd=303, title="Untitled - Notepad", process_name="notepad.exe", bounds=(0, 0, 1000, 700)),
            ocr_fn=lambda _im: [],
        )
        with tempfile.TemporaryDirectory() as td:
            eng = ChiefEngine(history=HistoryStore(Path(td)), perception=svc)
            mcp = ChiefMCPServer(mode="dry-run", provider="fake:demo", engine=eng)

            resp = mcp.handle_request({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "chief_get_ui_tree", "arguments": {"max_items": 10}}})
            payload = json.loads(resp["result"]["content"][0]["text"])
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["process_name"], "notepad.exe")
            self.assertEqual(len(payload["controls"]), 2)
            self.assertEqual(payload["controls"][1]["name"], "[PASSWORD-BLOCKED]")

            # Verify planner prompt receives semantic UIA controls wrapped inside <untrusted_data source="uia_tree">
            captured_prompts: list[str] = []

            def _spy_stream(_model, *, system_instruction="", prompt="", image=None):
                captured_prompts.append(prompt)
                yield {"say": "Inspected controls."}, "fake:demo"

            with patch("chief.executor.stream_actions_with_failover", side_effect=_spy_stream):
                res = eng.execute("click the first button on screen", mode="dry-run", provider="fake:demo")
            self.assertTrue(res.ok)
            self.assertEqual(len(captured_prompts), 1)
            self.assertIn('<untrusted_data source="uia_tree" authority="none">', captured_prompts[0])
            self.assertIn('aid=MenuBarFile', captured_prompts[0])
            self.assertIn('[PASSWORD-BLOCKED]', captured_prompts[0])


if __name__ == "__main__":
    unittest.main()
