"""CHIEF 5.0 Verification Suite — Floating 3D Glass Orb, 24 Custom Glass Icons,
Compact Glass Dropdown & Settings, Synchronized AI Arrow Pointer, SecretVault & DeepSeek Integration.
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from chief.ai_pointer import AIPointerController
from chief.desktop import ChiefDesktopApp
from chief.glass_icons import GLASS_ICONS, REQUIRED_ICON_NAMES, get_icon_svg, render_glass_icon_png
from chief.glass_menu_html import MENU_HTML, SETTINGS_HTML
from chief.glass_orb import ORB_THEMES, compute_safe_orb_position, glass_orb_frames
from chief.hud_html import HUD_HTML
from chief.input_broker import InputBroker, LowLevelDriver
from chief.perception import PerceptionService, WindowInfo
from chief.planner import ClosedLoopOrchestrator, TaskPlanner
from chief.policy import PolicyGate
from chief.providers import (
    CLOUD_BASE_URLS,
    PROVIDER_MODELS,
    VisionCapabilityError,
    call_model,
    call_with_failover,
    discover_provider_models,
    get_model_capabilities,
    select_best_model,
    select_vision_model,
    test_provider_connection,
)
from chief.secret_vault import SecretVault
from chief.session import SessionManager
from chief.storage import HistoryStore
from chief.tools import build_default_tool_registry
from chief.uia_adapter import UIAAdapter, UIAElementNode, UITreeSnapshot
from chief.verifier import PostconditionVerifier


class _FakeHTTPResponse:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self._body = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _RecordingDriver(LowLevelDriver):
    def __init__(self) -> None:
        self.pos = (100, 100)
        self.moves: list[tuple[int, int]] = []
        self.clicks: list[tuple[int, int, str, int]] = []
        self.pastes: list[str] = []

    def size(self) -> tuple[int, int]:
        return (1920, 1080)

    def position(self) -> tuple[int, int]:
        return self.pos

    def move_to(self, x: int, y: int, duration: float = 0.0) -> None:
        self.pos = (int(x), int(y))
        self.moves.append(self.pos)

    def click(self, button: str = "left", clicks: int = 1) -> None:
        self.clicks.append((self.pos[0], self.pos[1], button, clicks))

    def mouse_down(self, button: str = "left") -> None:
        pass

    def mouse_up(self, button: str = "left") -> None:
        pass

    def paste_text(self, text: str) -> None:
        self.pastes.append(text)

    def release_all(self) -> int:
        return 6


class TestPhase11GlassUIPointerDeepSeek(unittest.TestCase):
    def test_01_glass_orb_all_7_states_themes_transparency_and_multimonitor_clamping(self) -> None:
        for state in ("idle", "hover", "working", "listening", "waiting", "completed", "error"):
            frames = glass_orb_frames(state, size=64, n=4, theme="cyan-violet")
            self.assertEqual(len(frames), 4)
            self.assertEqual(frames[0].mode, "RGBA")
            self.assertEqual(frames[0].size, (64, 64))
            # Corners must remain fully transparent
            self.assertEqual(frames[0].getpixel((0, 0))[3], 0)
            # Center sphere pixels must be opaque/translucent glass
            self.assertGreater(frames[0].getpixel((32, 30))[3], 100)

        # Reduced motion renders 1 static frame
        static = glass_orb_frames("idle", size=64, n=12, reduced_motion=True)
        self.assertEqual(len(static), 1)
        self.assertIn("iridescent-glass", ORB_THEMES)
        self.assertIn("cyan-violet", ORB_THEMES)
        self.assertIn("ultron-crimson", ORB_THEMES)

        # Sculpted 3D iridescent ribbon orb renders rich multi-color pixels with transparent corners
        iri = glass_orb_frames("idle", size=96, n=2, theme="iridescent-glass")[0]
        self.assertEqual(iri.getpixel((0, 0))[3], 0)
        self.assertEqual(iri.getpixel((95, 95))[3], 0)
        uniq_colors = len(set(iri.resize((32, 32)).getdata()))
        self.assertGreater(uniq_colors, 180)

        # Multi-monitor clamping & default unobtrusive corner placement
        pos_def = compute_safe_orb_position(None, 96, [(0, 0, 1920, 1080), (1920, 0, 3840, 1080)])
        self.assertGreater(pos_def[0], 1700)
        pos_clamped = compute_safe_orb_position((9999, -200), 96, [(0, 0, 1920, 1080), (1920, 0, 3840, 1080)])
        self.assertEqual(pos_clamped, (3840 - 96, 0))

    def test_02_custom_3d_glass_icon_collection_all_24_svgs_no_emojis(self) -> None:
        self.assertEqual(len(REQUIRED_ICON_NAMES), 24)
        for name in REQUIRED_ICON_NAMES:
            self.assertIn(name, GLASS_ICONS)
            svg = get_icon_svg(name, size=22)
            self.assertTrue(svg.startswith("<svg"))
            self.assertIn("</svg>", svg)
            self.assertIn("#22d3ee", svg)
            self.assertIn("#8b5cf6", svg)
            # Ensure zero non-ASCII emoji icons in SVG markup
            self.assertTrue(all(ord(ch) < 128 for ch in svg), f"Unexpected non-ASCII character in icon '{name}'")

        png = render_glass_icon_png("chief_core", size=24)
        self.assertEqual(png.mode, "RGBA")
        self.assertEqual(png.size, (24, 24))

    def test_03_compact_glass_dropdown_all_15_items_and_settings_all_7_sections(self) -> None:
        required_menu_items = [
            "Start Task", "Ask CHIEF", "Voice Mode", "Computer Control", "AI Pointer",
            "Screen Vision", "Files", "Browser", "Coding", "Memory",
            "History", "Settings", "Pause / Resume", "Emergency Stop", "Exit",
        ]
        for label in required_menu_items:
            self.assertIn(label, MENU_HTML, f"Missing dropdown item '{label}'")
        # Image 3 Neon Glass Context Menu assertions
        self.assertIn("type a command or search", MENU_HTML)
        self.assertIn("neon-frame", MENU_HTML)
        self.assertIn("Actions", MENU_HTML)
        self.assertIn("Workspace", MENU_HTML)
        self.assertIn("System", MENU_HTML)
        self.assertIn("backdrop-filter:blur", MENU_HTML)
        self.assertNotIn("localStorage", MENU_HTML)

        required_sections = [
            "General", "Appearance", "AI Settings", "API Settings",
            "Computer Control", "Voice", "Security",
        ]
        for sec in required_sections:
            self.assertIn(sec, SETTINGS_HTML, f"Missing settings section '{sec}'")

        # Image 1 Deep-Violet Frosted Settings Card assertions
        for ui_tok in ("Dark and Light Mode", "light-mode", "ico-circle", "chev", "opt-ui-mode"):
            self.assertIn(ui_tok, SETTINGS_HTML, f"Missing settings theme token '{ui_tok}'")

        # Phase 1 Audit deliverables exist and contain verified baseline data
        for doc_rel in (
            "docs/architecture/PHASE1_BASELINE_AUDIT.md",
            "docs/architecture/MODULE_OWNERSHIP_MAP.md",
            "docs/architecture/CHIEF5_IMPLEMENTATION_CHECKLIST.md",
        ):
            self.assertTrue((ROOT / doc_rel).is_file(), f"Missing Phase 1 audit deliverable: {doc_rel}")

        for ctrl in (
            "Save API Key", "Test Connection", "Replace API Key", "Remove API Key",
            "https://api.deepseek.com", "api-key-input", "btn-key-eye", "btn-restore-cursor",
        ):
            self.assertIn(ctrl, SETTINGS_HTML, f"Missing settings control '{ctrl}'")
        # Ensure frontend settings never store credentials in localStorage
        self.assertNotIn("localStorage.setItem", SETTINGS_HTML)

        # Verify HUD preserves legacy required test IDs while applying Cyan/Violet glass theme
        for marker in ("C·H·I·E·F", "drawSphere", "#ff2a1f", "#22d3ee", "task-timeline", "approval-card", "screen-indicator", "next-step-hint"):
            self.assertIn(marker, HUD_HTML)

    def test_04_synchronized_ai_arrow_pointer_real_broker_move_click_drag_type_approval_restore(self) -> None:
        drv = _RecordingDriver()
        sm = SessionManager(release_inputs_fn=drv.release_all)
        sm.stop_controller._cursor_reader = drv.position
        ptr = AIPointerController(sm)
        node = UIAElementNode("#1", "Submit", "button", "ButtonControl", (400, 300, 520, 350), automation_id="BtnSubmit", patterns=("invoke",))
        uia = UIAAdapter(tree_provider=lambda _h: UITreeSnapshot(window_hwnd=1, window_title="App", app_id="app.exe", nodes=[node]))
        broker = InputBroker(sm, uia_adapter=uia, driver=drv, speed_profile="balanced", held_modifiers_fn=lambda: set())

        from chief.contracts import ActionRequest

        # 1) Real click drives target highlight + smooth trail + click ripple at exact real mouse position
        tref = uia.resolve_target(automation_id="BtnSubmit")
        res_clk = broker.execute(ActionRequest(action_type="click", target_ref=tref, parameters={"target": "Submit"}))
        self.assertEqual(res_clk.status, "attempted")
        snap = ptr.snapshot()
        self.assertEqual(snap["pos"], [drv.pos[0], drv.pos[1]])
        self.assertEqual(snap["pos"], [460, 325])
        self.assertGreaterEqual(snap["active_ripples"], 1)
        self.assertGreaterEqual(snap["trail_count"], 2)
        frame = ptr.render_frame(size=(800, 600))
        self.assertEqual(frame.mode, "RGBA")
        self.assertEqual(frame.getpixel((0, 0))[3], 0)
        # Pixel at real click center/arrow hotspot must be drawn
        self.assertGreater(frame.getpixel((462, 328))[3], 0)

        # 2) Real typing toggles typing state cleanly
        broker.execute(ActionRequest(action_type="type", parameters={"text": "hello"}))
        self.assertEqual(drv.pastes, ["hello"])
        self.assertEqual(ptr.snapshot()["state"], "idle")

        # 3) Real drag emits dragging waypoints
        res_dr = broker.execute(ActionRequest(action_type="drag", parameters={"points": [[100, 100], [300, 200]]}))
        self.assertEqual(res_dr.status, "attempted")
        self.assertGreaterEqual(ptr.snapshot()["event_count"], 5)

        # 4) Approval indicator & restore normal Windows cursor
        sm.bus.publish("approval_required", {"operation": "send_message"})
        self.assertEqual(ptr.snapshot()["state"], "approval")
        ptr.restore_normal_cursor()
        self.assertFalse(ptr.snapshot()["config"]["enabled"])
        empty = ptr.render_frame(size=(400, 300))
        self.assertEqual(empty.getpixel((200, 150))[3], 0)

    def test_05_secure_secret_vault_dpapi_save_replace_preserve_on_failure_remove_never_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vpath = Path(td) / "secrets.dpapi"
            vault = SecretVault(vault_path=vpath)
            fake_k1 = "sk-" + "alpha1111222233334444"
            fake_k2 = "sk-" + "bravo5555666677778888"

            # Save key -> encrypted at rest (plaintext NOT present in file!)
            ok, src = vault.save_key("deepseek", fake_k1)
            self.assertTrue(ok)
            self.assertEqual(src, "dpapi")
            raw_file = vpath.read_text(encoding="utf-8")
            self.assertNotIn("alpha1111", raw_file)

            # Key status NEVER returns raw key
            st = vault.key_status("deepseek", include_env=False)
            self.assertTrue(st["configured"])
            self.assertNotIn("alpha1111", json.dumps(st))

            # Failed replace preserves previous valid key!
            rep_fail = vault.replace_key_verified("deepseek", fake_k2, lambda _k: {"ok": False, "error": f"401 rejected {fake_k2}"})
            self.assertFalse(rep_fail["ok"])
            self.assertTrue(rep_fail["preserved_previous"])
            self.assertNotIn("bravo5555", rep_fail["error"])
            self.assertEqual(vault.get_key("deepseek", include_env=False)[0], fake_k1)

            # Successful replace switches to new key
            rep_ok = vault.replace_key_verified("deepseek", fake_k2, lambda _k: {"ok": True})
            self.assertTrue(rep_ok["ok"])
            self.assertTrue(rep_ok["replaced"])
            self.assertEqual(vault.get_key("deepseek", include_env=False)[0], fake_k2)

            # Remove clears stored key cleanly
            ok_rm, _msg = vault.remove_key("deepseek")
            self.assertTrue(ok_rm)
            self.assertFalse(vault.key_status("deepseek", include_env=False)["configured"])

    def test_06_deepseek_provider_default_selection_connection_test_model_discovery_and_vision_guard(self) -> None:
        self.assertTrue(PROVIDER_MODELS[0].startswith("deepseek:"))
        self.assertEqual(CLOUD_BASE_URLS["deepseek"], "https://api.deepseek.com")

        caps_chat = get_model_capabilities("deepseek:deepseek-chat")
        caps_r1 = get_model_capabilities("deepseek:deepseek-reasoner")
        self.assertTrue(caps_chat.text and caps_chat.tools and not caps_chat.vision and caps_chat.supports_temperature)
        self.assertTrue(caps_r1.reasoning and not caps_r1.vision and not caps_r1.supports_temperature)

        # Calling DeepSeek with an image raises VisionCapabilityError (never sends screenshot to text-only model)
        with self.assertRaises(VisionCapabilityError):
            call_model("deepseek:deepseek-chat", prompt="describe", image=Image.new("RGB", (64, 64)))

        # Default selection picks DeepSeek first when DeepSeek key is present
        with patch("chief.providers.resolve_key", side_effect=lambda v, vault=None: ("sk-mock", "dpapi") if v == "deepseek" else ("", "unset")):
            self.assertEqual(select_best_model(), "deepseek:deepseek-chat")
            self.assertEqual(select_vision_model("deepseek:deepseek-chat"), "")

        # Model discovery & connection test with mocked official DeepSeek `/models` response
        def _mock_opener(req, timeout=12.0):
            self.assertIn("api.deepseek.com/models", req.full_url)
            return _FakeHTTPResponse({"data": [{"id": "deepseek-chat"}, {"id": "deepseek-reasoner"}]})

        disc = discover_provider_models("deepseek", api_key="sk-" + "testmock000011112222", opener=_mock_opener)
        self.assertTrue(disc["ok"] and disc["live"])
        self.assertEqual([m["model"] for m in disc["models"]], ["deepseek-chat", "deepseek-reasoner"])

        conn = test_provider_connection("deepseek", model="deepseek-chat", api_key="sk-" + "testmock000011112222", opener=_mock_opener)
        self.assertTrue(conn["ok"] and conn["model_available"])
        self.assertEqual(conn["status"], "connected")

    def test_07_http_api_key_management_endpoints_models_pointer_permissions_and_env_example_safety(self) -> None:
        # 1) Ensure `.env.example` contains ONLY placeholder, never any real key
        env_ex = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn("DEEPSEEK_API_KEY=your_deepseek_api_key_here", env_ex)
        self.assertNotIn("sk-", env_ex)

        # 2) Exercise real local HTTP endpoints on ChiefDesktopApp with isolated SecretVault
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            vault = SecretVault(vault_path=base / "secrets.dpapi")
            app = ChiefDesktopApp(port=0, settings_path=base / "desktop.json", history_dir=base / "hist", vault=vault)
            app.tts.enabled = False
            app.server.start()
            try:
                url = f"http://127.0.0.1:{app.server.port}"

                def _get(path: str):
                    with urllib.request.urlopen(f"{url}{path}", timeout=4) as r:
                        return r.status, r.read().decode("utf-8")

                def _post(path: str, payload: dict):
                    req = urllib.request.Request(
                        f"{url}{path}",
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=4) as r:
                        return json.loads(r.read().decode("utf-8"))

                st_m, html_m = _get("/menu")
                self.assertEqual(st_m, 200)
                self.assertIn("Emergency Stop", html_m)
                st_s, html_s = _get("/settings")
                self.assertEqual(st_s, 200)
                self.assertIn("DeepSeek", html_s)

                st_i, raw_i = _get("/v1/chief/icons")
                self.assertEqual(st_i, 200)
                self.assertEqual(len(json.loads(raw_i)["icons"]), 24)

                # Save key via HTTP -> backend stores securely; status endpoint never exposes key
                fake_key = "sk-" + "httpvault0000111122223333"
                sv = _post("/v1/chief/api/key", {"op": "save", "provider": "deepseek", "api_key": fake_key, "base_url": "https://api.deepseek.com"})
                self.assertTrue(sv["ok"])
                _st, raw_api = _get("/v1/chief/api/status")
                self.assertNotIn("httpvault", raw_api)
                self.assertTrue(json.loads(raw_api)["providers"]["deepseek"]["configured"])

                # Pointer & permissions endpoints
                ptr_res = _post("/v1/chief/pointer", {"enabled": True, "color": "#8b5cf6", "click_effects": False})
                self.assertTrue(ptr_res["ok"])
                self.assertEqual(ptr_res["pointer"]["config"]["color"], "#8b5cf6")

                perm_res = _post("/v1/chief/permissions", {"scope": "write_files", "grant": False})
                self.assertTrue(perm_res["ok"])
                self.assertFalse(perm_res["granted"])

                rm_res = _post("/v1/chief/api/key", {"op": "remove", "provider": "deepseek"})
                self.assertTrue(rm_res["ok"])
            finally:
                app.server.stop()

    def test_08_end_to_end_deepseek_connected_to_chief_engine_and_planner(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            drv = _RecordingDriver()
            sm = SessionManager(release_inputs_fn=drv.release_all)
            sm.stop_controller._cursor_reader = drv.position
            pol = PolicyGate(sm)
            w = WindowInfo(hwnd=1, title="Notepad", class_name="Notepad", process_name="notepad.exe")
            perc = PerceptionService(
                uia_adapter=UIAAdapter(tree_provider=lambda _h: UITreeSnapshot(window_hwnd=1, window_title=w.title)),
                capture_fn=lambda: Image.new("RGB", (640, 480)),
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
            # Ensure planner executes a DeepSeek-proposed JSON plan through PolicyGate & PostconditionVerifier
            ds_plan = json.dumps(
                {
                    "goal": "create deepseek note",
                    "steps": [
                        {
                            "step_id": "s1",
                            "description": "Write deepseek_ok.md",
                            "tool_name": "write_workspace_doc",
                            "parameters": {"path": "deepseek_ok.md", "content": "Connected via DeepSeek"},
                        }
                    ],
                }
            )
            orch = ClosedLoopOrchestrator(reg, TaskPlanner(reg, llm_caller=lambda _m, _sys, _p: (ds_plan, "deepseek:deepseek-chat")))
            rep = orch.run_goal("create a note summarizing deepseek", mode="drive", model="deepseek:deepseek-chat")
            self.assertTrue(rep.ok)
            self.assertEqual((base / "ws" / "deepseek_ok.md").read_text(encoding="utf-8"), "Connected via DeepSeek")

            # Verify DeepSeek temperature omission on reasoning model (`deepseek-reasoner`)
            captured_payloads: list[dict] = []

            def _mock_chat(req, timeout=28.0):
                captured_payloads.append(json.loads(req.data.decode("utf-8")))
                return _FakeHTTPResponse({"choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 12}})

            with patch("chief.providers.resolve_key", return_value=("sk-mocktest00001111", "dpapi")):
                call_with_failover("deepseek:deepseek-reasoner", prompt="hi", temperature=0.7, opener=_mock_chat)
            self.assertNotIn("temperature", captured_payloads[0])


if __name__ == "__main__":
    unittest.main()
