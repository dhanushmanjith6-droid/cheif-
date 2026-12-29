"""Phase 23 — Always-On Personal AI Assistant Reliability Suite (Sections 1–13, Tests 1–16).

Verifies:
- Automatic Windows sign-in startup registration (minimized tray, never Windows Service) + state recovery
- Interchangeable WakeWordProvider (LocalWhisperWakeWordProvider, OpenWakeWordProvider, PorcupineWakeWordProvider)
- Zero cloud standby transmission & zero disk recording privacy guarantees
- Natural multi-turn ConversationSession with context carry-over, 15s timeout -> standby, manual exit
- Voice activation workflow ("Hey CHIEF" -> "Yes, I'm listening." -> PowerPoint creation + pre-task ack)
- 100% local voice interruption ("Stop" cancels active task while preserving unrelated background jobs)
- Voice multitasking controls ("Pause research", "Resume PowerPoint", "Show my running tasks", "Continue with next task")
- Background noise / TV dialogue false-wake rejection + duplicate cooldown suppression
- Mic disconnect/reconnect & ComponentSupervisor crash recovery via TypedComponentBus
- Single-instance duplicate process mutex guard
- Immediate microphone mute + all 9 Floating Glass Orb visual states + Always-On Settings UI & HTTP endpoints
"""

from __future__ import annotations

import ctypes
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

import numpy as np

from chief.always_on import (
    AssistantMessage,
    AssistantStateStore,
    ComponentSupervisor,
    TypedComponentBus,
    WindowsStartupManager,
    check_windows_mic_permission,
    is_workstation_locked,
)
from chief.cli import build_parser
from chief.contracts import ExecutionLane, ManagedTaskStatus
from chief.desktop import ChiefDesktopApp, _acquire_single_instance_mutex
from chief.glass_menu_html import SETTINGS_HTML
from chief.glass_orb import canonical_orb_state, glass_orb_frames
from chief.router import route_step
from chief.secret_vault import SecretVault
from chief.voice import ChiefTTS, WakeListener, clean_speech_text
from chief.voice_session import VoiceSessionManager, pre_task_acknowledgement
from chief.wake_word import (
    CHUNK,
    SR,
    LocalWhisperWakeWordProvider,
    OpenWakeWordProvider,
    PorcupineWakeWordProvider,
    analyze_speech_frame,
    evaluate_wake_providers,
    match_wake_phrase,
)


class TestPhase23AlwaysOnAssistant(unittest.TestCase):
    def test_01_windows_startup_minimized_and_state_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = AssistantStateStore(Path(td) / "assistant_state.json")
            mgr = WindowsStartupManager(state_store=store)
            cmd = mgr.startup_command(start_minimized=True)
            self.assertIn("start_chief.vbs", cmd)
            self.assertIn("--minimized", cmd)
            st = mgr.status()
            self.assertTrue(st["startup_script_exists"])
            self.assertTrue(st["interactive_user_session"])
            self.assertFalse(st["windows_service"])

            store.save({"always_on_enabled": True, "muted": True, "wake_phrase": "Hey CHIEF", "conversation_timeout_s": 15.0})
            loaded = store.load()
            self.assertTrue(loaded["muted"])
            self.assertEqual(loaded["conversation_timeout_s"], 15.0)

            # CLI parser accepts --minimized cleanly at top-level and under `gui`
            args_root = build_parser().parse_args(["--minimized"])
            self.assertTrue(args_root.minimized)
            args_gui = build_parser().parse_args(["gui", "--minimized"])
            self.assertTrue(args_gui.minimized)

    def test_02_duplicate_process_prevention_mutex(self) -> None:
        if os.name != "nt":
            self.skipTest("Win32 mutex test is Windows-only")
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_bool

        mname = f"Local\\ChiefPhase23Mutex_{os.getpid()}_{int(time.time() * 1000)}"
        h1 = k32.CreateMutexW(None, False, mname)
        try:
            self.assertTrue(bool(h1))
            # Second acquire on identical name MUST fail cleanly (prevents duplicate processes)
            self.assertFalse(_acquire_single_instance_mutex(mname))
        finally:
            if h1:
                k32.CloseHandle(h1)

    def test_03_interchangeable_wake_providers_offline_and_zero_cloud_standby(self) -> None:
        # Provider evaluation on this host
        with tempfile.TemporaryDirectory() as td:
            vault = SecretVault(Path(td) / "secrets.dpapi", use_wincred=False)
            ev = evaluate_wake_providers(vault=vault)
            self.assertEqual(ev["selected_default"], "local_whisper_vad")
            names = {p["name"] for p in ev["providers"]}
            self.assertEqual(names, {"local_whisper_vad", "openwakeword", "porcupine"})
            for p in ev["providers"]:
                self.assertTrue(p["local_only"])
                # Wake-word language support must honestly stay ("en",) and NOT claim unvalidated Telugu wake
                self.assertEqual(p["supported_wake_languages"], ["en"])

            # Picovoice key stored strictly in SecretVault (never hardcoded!)
            ok_pv, _ = vault.save_key("picovoice", "pv_test_access_key_123456")
            self.assertTrue(ok_pv)
            porc = PorcupineWakeWordProvider(vault=vault)
            self.assertTrue(porc.requires_access_key)
            self.assertEqual(porc._resolve_access_key()[0], "pv_test_access_key_123456")
            oww = OpenWakeWordProvider()
            self.assertFalse(oww.requires_access_key)

        # Offline + zero cloud audio during standby verification
        def _forbid_network(*_a, **_kw):
            raise AssertionError("Cloud network access MUST NOT happen during standby wake detection!")

        local_p = LocalWhisperWakeWordProvider(
            wake_phrase="Hey CHIEF",
            sensitivity=0.65,
            cooldown_s=2.5,
            transcribe_fn=lambda _arr: "Hey Chief, open PowerPoint and create a presentation about AI",
        )
        t = np.linspace(0.0, 0.5, SR // 2, dtype=np.float32)
        speech_like = 0.25 * np.sin(2.0 * np.pi * 650.0 * t)
        with patch("urllib.request.urlopen", side_effect=_forbid_network):
            det = local_p.evaluate_utterance(speech_like, sample_rate=SR, now=100.0)
        self.assertTrue(det.detected)
        self.assertFalse(det.wake_only)
        self.assertIn("open PowerPoint", det.trailing_command)
        self.assertEqual(local_p.stats.standby_cloud_bytes_sent, 0)
        self.assertEqual(local_p.stats.disk_recordings_saved, 0)

        # Custom wake phrase works locally
        self.assertTrue(local_p.set_wake_phrase("Hey Jarvis"))
        m_ok, _c, tail, _r = match_wake_phrase("Hey Jarvis open Chrome", wake_phrase="Hey Jarvis")
        self.assertTrue(m_ok)
        self.assertEqual(tail, "open Chrome")

    def test_04_tv_noise_rejection_and_duplicate_wake_suppression(self) -> None:
        local_p = LocalWhisperWakeWordProvider(
            wake_phrase="Hey CHIEF",
            sensitivity=0.65,
            cooldown_s=2.5,
            noise_rejection=True,
            transcribe_fn=lambda _arr: "Hey Chief",
        )
        # 60 Hz hum / low rumble rejected by spectral band-ratio VAD
        t = np.linspace(0.0, CHUNK / float(SR), CHUNK, endpoint=False, dtype=np.float32)
        hum = (np.sin(2.0 * np.pi * 60.0 * t) * 4000.0).astype(np.int16)
        v_hum = local_p.score_frame(hum, noise_floor_rms=180.0, rms_threshold=240.0)
        self.assertFalse(v_hum["is_speech"])
        self.assertGreaterEqual(local_p.stats.tv_noise_rejected, 1)

        # Human vocal-band 700 Hz burst passes Stage-1 VAD quickly (<5ms steady-state avg)
        voice_f = (np.sin(2.0 * np.pi * 700.0 * t) * 3500.0).astype(np.int16)
        for _ in range(20):
            v_sp = local_p.score_frame(voice_f, noise_floor_rms=180.0, rms_threshold=240.0)
        self.assertTrue(v_sp["is_speech"])
        self.assertLess(local_p.stats.avg_frame_ms, 5.0)

        # TV dialogue & rhyme false-wake blocking
        for false_line in (
            "The fire chief spoke about the wildfire tonight",
            "What a brief relief for the thief",
            "The police chief held a press conference",
        ):
            ok_m, _cf, _tl, reason = match_wake_phrase(false_line, wake_phrase="Hey CHIEF")
            self.assertFalse(ok_m, f"TV/rhyme line falsely triggered wake: {false_line!r} ({reason})")

        # Duplicate accidental wake within cooldown suppressed
        tone = (0.2 * np.sin(2.0 * np.pi * 600.0 * np.linspace(0, 0.4, int(SR * 0.4), dtype=np.float32)))
        d1 = local_p.evaluate_utterance(tone, now=200.0)
        d2 = local_p.evaluate_utterance(tone, now=201.0)
        self.assertTrue(d1.detected)
        self.assertFalse(d2.detected)
        self.assertEqual(d2.reason, "duplicate_suppressed")
        self.assertEqual(local_p.stats.duplicate_suppressed, 1)

    def test_05_conversation_mode_context_timeout_and_voice_powerpoint(self) -> None:
        states: list[str] = []
        spoken: list[str] = []
        dispatched: list[str] = []

        vsm = VoiceSessionManager(
            conversation_timeout_s=15.0,
            ack_chime=False,
            on_state=states.append,
            on_speak=spoken.append,
            on_dispatch_command=dispatched.append,
        )
        # Wake-only -> "Yes, I'm listening." + wake_detected -> listening
        r_wake = vsm.on_wake_detected()
        self.assertTrue(r_wake["accepted"])
        self.assertEqual(r_wake["reply"], "Yes, I'm listening.")
        self.assertIn("wake_detected", states)
        self.assertEqual(states[-1], "listening")

        # Multi-turn conversation with automatic topic carry-over (exact prompt example)
        vsm.on_user_utterance("Open Chrome.")
        vsm.on_assistant_response_done("Chrome is open.")
        vsm.on_user_utterance("Search for the latest AI developments.")
        vsm.on_assistant_response_done("I'm researching them now.")
        r3 = vsm.on_user_utterance("Make a report.")
        self.assertIn("latest AI developments", r3["resolved_command"])
        self.assertIn("Word report", r3["resolved_command"])
        self.assertEqual(r3["pre_ack"], "I'll create your report now.")

        # Voice PowerPoint creation pre-acknowledgement + full office routing
        self.assertEqual(
            pre_task_acknowledgement("Open PowerPoint and create a presentation about artificial intelligence."),
            "I'll prepare your presentation.",
        )
        r_ppt = route_step("Open PowerPoint and create a presentation about artificial intelligence.")
        self.assertEqual(r_ppt.kind, "office")
        self.assertEqual(r_ppt.intent_type, "office_presentation")

        # Automatic standby return after conversation timeout
        vsm.set_timeout(3.0)
        vsm.session.last_response_end_ts = time.monotonic() - 4.0
        vsm.session.last_activity_ts = time.monotonic() - 4.0
        self.assertTrue(vsm.session.check_timeout())

        # Manual standby exit
        vsm.session.start()
        r_exit = vsm.on_user_utterance("That's all")
        self.assertEqual(r_exit["mode"], "manual_standby")
        self.assertEqual(vsm.state, "standby")

    def test_06_local_stop_preserves_unrelated_bg_tasks_and_voice_multitask(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app = ChiefDesktopApp(
                port=0,
                settings_path=Path(td) / "desktop.json",
                history_dir=Path(td) / "history",
                vault=SecretVault(Path(td) / "secrets.dpapi", use_wincred=False),
            )
            app.tts.enabled = False
            try:
                bg_done = threading.Event()
                fg_cancelled = threading.Event()
                started_fg = threading.Event()
                started_bg = threading.Event()

                def _bg_research(t):
                    started_bg.set()
                    for _ in range(15):
                        if t.cancel_token.is_cancelled:
                            return {"ok": False, "error": "cancelled"}
                        time.sleep(0.03)
                    bg_done.set()
                    return {"ok": True, "summary": "bg research survived"}

                def _fg_desktop(t):
                    started_fg.set()
                    for _ in range(60):
                        if t.cancel_token.is_cancelled:
                            fg_cancelled.set()
                            return {"ok": False, "error": "cancelled"}
                        time.sleep(0.03)
                    return {"ok": True}

                t_bg = app.multitask.submit(
                    name="Research: AI",
                    description="research AI",
                    lane=ExecutionLane.RESEARCH,
                    runner_fn=_bg_research,
                )
                t_fg = app.multitask.submit(
                    name="Desktop Control: demo",
                    description="foreground task",
                    lane=ExecutionLane.DESKTOP_CONTROL,
                    runner_fn=_fg_desktop,
                )
                self.assertTrue(started_bg.wait(2.0))
                self.assertTrue(started_fg.wait(2.0))

                # Saying "Stop" locally MUST stop only foreground task & keep unrelated background task alive!
                intr = app.voice_session.handle_local_interrupt("Stop.")
                self.assertTrue(intr["handled"])
                self.assertEqual(intr["kind"], "stop_current")
                self.assertTrue(fg_cancelled.wait(2.0))
                self.assertTrue(bg_done.wait(3.0), "Unrelated background task was wrongly cancelled by 'Stop'!")
                self.assertEqual(t_fg.status, ManagedTaskStatus.CANCELLED)
                self.assertEqual(t_bg.status, ManagedTaskStatus.COMPLETED)

                # All Section-8 voice multitasking commands route deterministically
                for phrase in (
                    "Pause the research task",
                    "Resume the PowerPoint task",
                    "Show my running tasks",
                    "Cancel the file organization",
                    "Prioritize the presentation",
                    "Continue with the next task",
                ):
                    rr = route_step(phrase)
                    self.assertEqual(rr.kind, "task_control", f"Failed voice task control route: {phrase!r}")

                # Pronunciation & speed/volume polish on TTS
                self.assertEqual(clean_speech_text("CHIEF uses DeepSeek API for PPTX"), "Chief uses Deep Seek A P I for PowerPoint")
                self.assertEqual(app.tts.set_speed(1.25), "+25%")
                self.assertAlmostEqual(app.tts.set_volume(0.70), 0.70, places=2)
            finally:
                app.shutdown()

    def test_07_supervisor_crash_recovery_mute_orb_states_and_settings_api(self) -> None:
        # Supervisor crash recovery & typed internal messages
        bus = TypedComponentBus()
        seen_msgs: list[AssistantMessage] = []
        bus.subscribe("*", seen_msgs.append)
        sup = ComponentSupervisor(bus=bus)
        state_box = {"alive": False, "restarts": 0}

        def _restart():
            state_box["restarts"] += 1
            state_box["alive"] = True

        sup.register("wake_word_service", is_alive_fn=lambda: state_box["alive"], restart_fn=_restart, status="healthy")
        restarted = sup.check_once()
        self.assertEqual(restarted, ["wake_word_service"])
        self.assertEqual(state_box["restarts"], 1)
        self.assertTrue(any(m.kind == "component_restarted" for m in seen_msgs))

        sup.record_error("wake_word_service", "USB Mic disconnected sk-secret1234567890", is_audio=True)
        snap = sup.snapshot()
        self.assertGreaterEqual(snap["process_ram_mb"], 1.0)
        self.assertNotIn("sk-secret1234567890", json.dumps(snap))

        # All 9 orb states render cleanly with distinct muted vs standby mic badges
        for st_name in ("standby", "wake_detected", "listening", "thinking", "speaking", "working", "waiting", "error", "muted"):
            fr = glass_orb_frames(st_name, size=64, n=1, reduced_motion=True)
            self.assertEqual(len(fr), 1)
            self.assertEqual(fr[0].size, (64, 64))
            self.assertEqual(fr[0].getpixel((0, 0))[3], 0)
        self.assertEqual(canonical_orb_state("muted"), "muted")
        self.assertEqual(canonical_orb_state("wake_detected"), "wake_detected")

        # Settings HTML includes dedicated Always-On Assistant panel & privacy/health controls
        for marker in (
            'id="sec-always-on"',
            'id="ao-autostart"',
            'id="ao-start-min"',
            'id="ao-wake-phrase"',
            'id="ao-timeout"',
            'id="ao-mute"',
            'id="btn-ao-mic-test"',
            'id="ao-priv-cloud"',
            'id="ao-health"',
        ):
            self.assertIn(marker, SETTINGS_HTML)

        # Live local HTTP API endpoints + immediate mic mute
        with tempfile.TemporaryDirectory() as td:
            app = ChiefDesktopApp(
                port=0,
                settings_path=Path(td) / "desktop.json",
                history_dir=Path(td) / "history",
                vault=SecretVault(Path(td) / "secrets.dpapi", use_wincred=False),
            )
            app.tts.enabled = False
            app.server.start()
            try:
                base = f"http://127.0.0.1:{app.server.port}"
                with urllib.request.urlopen(f"{base}/v1/chief/assistant/status", timeout=5) as r:
                    ast = json.loads(r.read().decode("utf-8"))
                self.assertTrue(ast["ok"])
                self.assertEqual(ast["privacy"]["standby_cloud_bytes_sent"], 0)
                self.assertEqual(ast["privacy"]["disk_recordings_saved"], 0)

                req_m = urllib.request.Request(
                    f"{base}/v1/chief/assistant/mute",
                    data=json.dumps({"muted": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Origin": base},
                    method="POST",
                )
                with urllib.request.urlopen(req_m, timeout=5) as r:
                    mres = json.loads(r.read().decode("utf-8"))
                self.assertTrue(mres["ok"])
                self.assertTrue(mres["muted"])
                self.assertEqual(app.state, "muted")
                self.assertFalse(app.ears.is_running)

                # Windows privacy & lock-screen checks run safely
                perm = check_windows_mic_permission()
                self.assertIn("allowed", perm)
                self.assertIsInstance(is_workstation_locked(), bool)
            finally:
                app.shutdown()

    def test_08_zero_terminal_launcher_icon_and_shortcuts(self) -> None:
        from chief.launcher_setup import generate_chief_ico, install_zero_terminal_launchers, resolve_windowless_python

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ico = generate_chief_ico(tmp / "chief.ico")
            self.assertTrue(ico.is_file())
            self.assertGreater(ico.stat().st_size, 1000)

            pyw = resolve_windowless_python(Path(__file__).resolve().parent.parent)
            self.assertTrue(pyw.is_file())
            if os.name == "nt":
                self.assertEqual(pyw.name.lower(), "pythonw.exe")
                res = install_zero_terminal_launchers(
                    desktop_dir=tmp / "desk",
                    start_menu_dir=tmp / "menu",
                    enable_autostart=False,
                )
                self.assertTrue(res["ok"], res)
                self.assertTrue(Path(res["desktop_shortcut"]["path"]).is_file())
                self.assertTrue(Path(res["start_menu_shortcut"]["path"]).is_file())
                self.assertTrue(Path(res["desktop_stop_shortcut"]["path"]).is_file())
                self.assertTrue(Path(res["start_menu_stop_shortcut"]["path"]).is_file())
                self.assertTrue(Path(res["stop_icon_path"]).is_file())

    def test_09_live_screen_routing_repeated_wake_and_orb_restore(self) -> None:
        from chief.router import split_commands
        from chief.voice import parse_wake

        # Repeated name ("Chief, Chief, Chief") MUST stay wake_only (never sent to LLM chat)
        wp = parse_wake("Chief, Chief, Chief")
        self.assertTrue(wp.triggered)
        self.assertTrue(wp.wake_only)
        self.assertEqual(wp.command, "")
        m_ok, _cf, tail, _rej = match_wake_phrase("Chief, Chief, Chief")
        self.assertTrue(m_ok)
        self.assertEqual(tail, "")

        # Live screen queries route to vision explain (NOT text-only chat!)
        for q in ("can you see my screen", "what is on my screen", "look at my screen", "read this window"):
            self.assertEqual(route_step(q).kind, "explain", f"Live screen query misrouted: {q!r}")

        # YouTube Music + play merges cleanly with autoplay_media flag
        parts = split_commands("open youtube music and play a song")
        self.assertEqual(len(parts), 1)
        r_m = route_step(parts[0])
        self.assertEqual(r_m.kind, "instant")
        self.assertTrue(r_m.actions[0].get("autoplay_media"))

        # POST /v1/chief/show_orb restores hidden orb immediately
        with tempfile.TemporaryDirectory() as td:
            app = ChiefDesktopApp(
                port=0,
                settings_path=Path(td) / "desktop.json",
                history_dir=Path(td) / "history",
                vault=SecretVault(Path(td) / "secrets.dpapi", use_wincred=False),
            )
            app.tts.enabled = False
            app.server.start()
            try:
                app.update_settings({"widget": False})
                self.assertFalse(app.settings["widget"])
                base = f"http://127.0.0.1:{app.server.port}"
                req = urllib.request.Request(
                    f"{base}/v1/chief/show_orb",
                    data=b"{}",
                    headers={"Content-Type": "application/json", "Origin": base},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(body["ok"])
                self.assertTrue(app.settings["widget"])
            finally:
                app.shutdown()

    def test_10_invisible_until_wake_and_color_changing_listening_orb(self) -> None:
        from chief.desktop import should_orb_be_visible

        # Standby / idle / muted -> invisible when auto_hide_orb=True
        for hidden_st in ("idle", "standby", "muted", "paused", "starting"):
            self.assertFalse(should_orb_be_visible(hidden_st, widget_enabled=True, auto_hide_orb=True))
        # Wake detected / listening / hearing / follow / thinking / speaking / working -> VISIBLE!
        for active_st in ("wake_detected", "listening", "hearing", "follow", "thinking", "speaking", "working"):
            self.assertTrue(should_orb_be_visible(active_st, widget_enabled=True, auto_hide_orb=True))
        # Manual summon hold reveals orb even in idle
        self.assertTrue(should_orb_be_visible("idle", widget_enabled=True, auto_hide_orb=True, manual_hold_active=True))

        # Listening orb animation genuinely cycles color across frames (aurora spectrum)
        frames = glass_orb_frames("listening", size=64, n=12, reduced_motion=False)
        self.assertEqual(len(frames), 12)
        means = [np.asarray(fr, dtype=np.float32)[:, :, :3].mean(axis=(0, 1)) for fr in (frames[0], frames[4], frames[8])]
        diff_04 = float(np.linalg.norm(means[0] - means[1]))
        diff_48 = float(np.linalg.norm(means[1] - means[2]))
        self.assertGreater(diff_04, 4.0, f"Listening orb did not shift color cleanly between frames 0 and 4: {means}")
        self.assertGreater(diff_48, 4.0, f"Listening orb did not shift color cleanly between frames 4 and 8: {means}")
        self.assertIn('id="ao-auto-hide"', SETTINGS_HTML)

    def test_11_strict_hey_chief_speaker_guard_and_indian_accent_training(self) -> None:
        from chief.accent_trainer import IndianAccentProfile, WindowsSpeakerActivityMonitor

        with tempfile.TemporaryDirectory() as td:
            prof = IndianAccentProfile(Path(td) / "indian_accent_profile.json")
            # Built-in Indian-English / Hinglish / Bollywood / Tollywood corrections from real sessions
            self.assertEqual(prof.apply_corrections("play isque hue song"), "play Ishq Hai song")
            self.assertEqual(prof.apply_corrections("Play Xalima Song"), "Play Zaalima Song")
            self.assertEqual(prof.apply_corrections("play the next cycle"), "play the next song")
            self.assertEqual(prof.apply_corrections("Exist all the patterns"), "close all tabs")
            self.assertEqual(prof.apply_corrections("open power point"), "open PowerPoint")

            # Personal calibration auto-learns phonetic rule & persists cleanly
            cal = prof.learn_from_calibration(
                "Hey Chief, play Zaalima song on YouTube",
                "Hey Chief, play Saleema song on YouTube",
                peak_rms=920.0,
            )
            self.assertTrue(cal["ok"])
            self.assertIn("saleema", cal["learned"])
            self.assertEqual(cal["learned"]["saleema"], "Zaalima")
            reloaded = IndianAccentProfile(Path(td) / "indian_accent_profile.json")
            self.assertEqual(reloaded.apply_corrections("play saleema song"), "play Zaalima song")

            # Strict "Hey CHIEF" wake-only enforcement: bare "Chief" & YouTube/speaker dialogue ignored!
            tts = ChiefTTS(enabled=False)
            tts.last_spoken_end = 100.0
            ears = WakeListener(
                tts,
                strict_wake_only=True,
                speaker_echo_guard=True,
                indian_accent_mode=True,
                accent_profile=reloaded,
                direct_commands=False,
                hands_free=False,
            )
            # Stray single words & speaker lyrics NEVER trigger (even right after TTS!)
            for stray in ("Chief", "Chief open Chrome", "Let them.", "Peace be upon you.", "It's really not different."):
                ev, _p = ears.process_transcript(stray, now=102.0)
                self.assertEqual(ev, "ignore", f"Stray/speaker text should NOT trigger in strict mode: {stray!r}")

            # Explicit "Hey Chief" + Indian song mishearing triggers AND fixes accent!
            ev_cmd, payload_cmd = ears.process_transcript("Hey Chief, play Xalima song on YouTube", now=105.0)
            self.assertEqual(ev_cmd, "command")
            self.assertEqual(payload_cmd, "play Zaalima song on YouTube")
            # Immediately after command in strict mode, conversing MUST be False so speakers cannot follow up!
            self.assertFalse(ears.conversing)
            self.assertEqual(ears.process_transcript("Let them.", now=106.0)[0], "ignore")

            # Standalone "Hey Chief" arms ONE immediate command, then returns strictly to standby
            ev_w, ack_msg = ears.process_transcript("Hey Chief", now=120.0)
            self.assertEqual(ev_w, "wake_ack")
            self.assertEqual(ack_msg, "Yes, I'm listening.")
            ev_follow, follow_cmd = ears.process_transcript("play the next cycle", now=122.0)
            self.assertEqual(ev_follow, "command")
            self.assertEqual(follow_cmd, "play the next song")
            self.assertFalse(ears.conversing)
            self.assertEqual(ears.process_transcript("random speaker voice", now=124.0)[0], "ignore")

            # Speaker monitor detects active speaker playback & enforces echo tail
            mon = WindowsSpeakerActivityMonitor(active_threshold=0.025, tail_s=1.0)
            with patch.object(mon, "read_peak", return_value=0.35):
                # Simulate active peak update
                mon.last_peak = 0.35
                mon.last_active_ts = 50.0
                active_now, pk_now = mon.is_speaker_playing(now=50.0)
            self.assertTrue(active_now)
            self.assertAlmostEqual(pk_now, 0.35, places=2)
            with patch.object(mon, "read_peak", return_value=0.0):
                self.assertTrue(mon.is_speaker_playing(now=50.6)[0])  # still inside 1.0s tail
                self.assertFalse(mon.is_speaker_playing(now=51.5)[0])  # past tail -> silent

            # Live HTTP API & Settings UI for Indian Accent Trainer + Speaker Shield
            for marker in ('id="ao-strict-wake"', 'id="ao-speaker-guard"', 'id="ao-indian-accent"', 'id="btn-ao-train-accent"'):
                self.assertIn(marker, SETTINGS_HTML)

            app = ChiefDesktopApp(
                port=0,
                settings_path=Path(td) / "desktop.json",
                history_dir=Path(td) / "history",
                vault=SecretVault(Path(td) / "secrets.dpapi", use_wincred=False),
            )
            app.tts.enabled = False
            app.server.start()
            try:
                base = f"http://127.0.0.1:{app.server.port}"
                with urllib.request.urlopen(f"{base}/v1/chief/assistant/status", timeout=5) as r:
                    st = json.loads(r.read().decode("utf-8"))
                self.assertTrue(st["strict_wake_only"])
                self.assertTrue(st["speaker_echo_guard"])
                self.assertTrue(st["indian_accent_mode"])

                req_tr = urllib.request.Request(
                    f"{base}/v1/chief/assistant/train_accent",
                    data=json.dumps(
                        {"prompt": "Hey Chief, play Zaalima song on YouTube", "raw_heard": "Hey Chief, play Jalima song on YouTube", "peak_rms": 600.0}
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Origin": base},
                    method="POST",
                )
                with urllib.request.urlopen(req_tr, timeout=5) as r:
                    tr_res = json.loads(r.read().decode("utf-8"))
                self.assertTrue(tr_res["ok"])
                self.assertEqual(tr_res["learned"].get("jalima"), "Zaalima")

                req_add = urllib.request.Request(
                    f"{base}/v1/chief/assistant/accent_correction",
                    data=json.dumps({"op": "add", "heard": "natu song", "intended": "Naatu Naatu song"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Origin": base},
                    method="POST",
                )
                with urllib.request.urlopen(req_add, timeout=5) as r:
                    add_res = json.loads(r.read().decode("utf-8"))
                self.assertTrue(add_res["ok"])
                self.assertEqual(app.accent_profile.apply_corrections("play natu song"), "play Naatu Naatu song")
            finally:
                app.shutdown()


if __name__ == "__main__":
    unittest.main()
