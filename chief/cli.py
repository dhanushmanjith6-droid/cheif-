"""Chief v2.0 Unified CLI:
chief [gui | voice | run | doctor | replay | bench | models | serve | client | mcp | autostart]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import threading
import time
from pathlib import Path

from . import CHIEF_VERSION
from .executor import ChiefEngine
from .providers import DECIDER_CATALOG, PROVIDER_MODELS, prewarm_connections, run_doctor, select_best_model
from .router import MODES, normalize_command_text
from .server import ChiefBrainServer, ChiefMCPServer, HeadlessClient, is_autostart_enabled, set_autostart
from .storage import HistoryStore
from .vision import FrameGate, capture_screen
from .voice import INDIAN_VOICES, ChiefTTS, fix_mic_level, prewarm_stt, record_utterance, transcribe_wav


def cmd_voice(args: argparse.Namespace) -> int:
    provider = args.provider or select_best_model()
    fix_mic_level()
    prewarm_connections()
    prewarm_stt()
    tts = ChiefTTS(enabled=not args.mute, voice=args.voice or "Indian Male (Prabhat)")
    tts.prewarm_common()
    engine = ChiefEngine()
    print(f"Chief v{CHIEF_VERSION} Voice Control (provider={provider}, voice={tts.voice})")
    print("Supports multi-command instructions like: 'open notepad and write hello and open paint and draw a 3D cube'")
    tts.speak("Hello! Chief is ready. Press Enter whenever you want to speak.")

    while True:
        try:
            choice = input("\nPress Enter to speak (or 'q' to quit): ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            break
        if choice == "q":
            break
        stop_ev = threading.Event()
        print("Listening... speak clearly (pause 0.7s when done, or press Enter to send immediately)...")

        def _wait_enter() -> None:
            try:
                input()
            except Exception:
                pass
            stop_ev.set()

        threading.Thread(target=_wait_enter, daemon=True).start()
        wav, peak, heard = record_utterance(
            manual_stop_event=stop_ev,
            chunk_ms=60,
            speech_rms=28.0,
            silence_end_s=0.70,
            max_utterance_s=9.0,
            idle_timeout_s=7.0,
            min_speech_frames=2,
            warmup_chunks=5,
            keep_all_on_manual_stop=True,
        )
        if not heard or len(wav) <= 800:
            print(f"No speech caught (peak RMS={peak:.1f}). Check mic volume or try again.")
            continue
        print("Transcribing...")
        txt = normalize_command_text(transcribe_wav(wav))
        if not txt:
            print("Could not transcribe speech. Try again.")
            continue
        print(f"Heard: {txt}")
        tts.speak(f"Got it. {txt[:90]}")
        res = engine.execute(txt, mode=args.mode or "drive", provider=provider, on_log=print)
        if res.answer:
            tts.speak(res.answer.splitlines()[0][:180])
    tts.stop()
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    mode = "dry-run" if args.dry_run else (args.mode or "dry-run")
    text = (args.text or "").strip()
    if args.voice_file:
        vf = Path(args.voice_file)
        if not vf.exists():
            print(f"Voice file not found: {vf}", file=sys.stderr)
            return 2
        text = vf.read_text(encoding="utf-8").strip() if vf.suffix.lower() in (".txt", ".md") else transcribe_wav(vf.read_bytes())
    if not text:
        print("Provide --text or --voice-file.", file=sys.stderr)
        return 2
    engine = ChiefEngine()
    res = engine.execute(
        text,
        mode=mode,
        provider=args.provider or select_best_model(),
        private_app=args.target_app or "",
        exclude_apps=tuple(args.exclude_app or ()),
        on_log=print,
    )
    return 0 if res.ok else (2 if res.status == "denied" else 1)


def cmd_doctor(args: argparse.Namespace) -> int:
    if getattr(args, "bundle", None) is not None:
        from .skydive_extensions import build_diagnostics_bundle
        from .storage import RotatingLog

        eng = ChiefEngine()
        out_fp = Path(args.bundle) if str(args.bundle).strip() else None
        bundle = build_diagnostics_bundle(
            session_mgr=eng.session_mgr,
            history=eng.history,
            logger=RotatingLog(),
            out_path=out_fp,
        )
        print(json.dumps(bundle, indent=2))
        return 0
    rep = run_doctor(args.provider)
    print(json.dumps({"ok": rep.ok, "checks": rep.checks}, indent=2) if args.json else rep.format_text())
    return 0 if rep.ok else 1


def cmd_replay(args: argparse.Namespace) -> int:
    print(HistoryStore().format_replay_table(run_id=args.run_id))
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    if getattr(args, "osworld", False):
        from .evaluation.benchmarks import run_osworld_benchmarks

        res = run_osworld_benchmarks()
        for r in res:
            print(f"[{'PASS' if r.passed else 'FAIL'}] {r.bench_id} {r.title} ({r.elapsed_ms:.1f} ms) — {r.evidence}")
        passed = sum(1 for r in res if r.passed)
        print(f"OSWorld Benchmark Summary: {passed}/{len(res)} PASS")
        return 0 if passed == len(res) else 1
    if getattr(args, "e2e", False):
        from .evaluation.benchmarks import run_e2e_latency_benchmark

        rep = run_e2e_latency_benchmark(iterations=max(5, int(args.frames)))
        print(json.dumps(rep, indent=2))
        return 0 if rep["ok"] else 1
    if getattr(args, "soak", False):
        from .evaluation.benchmarks import run_soak_and_recovery_drill

        rep = run_soak_and_recovery_drill(cycles=max(5, int(args.frames)))
        print(json.dumps(rep, indent=2))
        return 0 if rep["ok"] else 1
    if getattr(args, "profile", False):
        from .profiler import format_benchmark_table, run_latency_benchmark

        stats = run_latency_benchmark(iterations=max(5, int(args.frames)))
        print(format_benchmark_table(stats))
        return 0 if all(s.within_budget for s in stats.values()) else 1
    n = max(3, int(args.frames))
    gate = FrameGate()
    cap_ms, diff_ms = [], []
    for _ in range(n):
        t0 = time.monotonic()
        im = capture_screen()
        t1 = time.monotonic()
        gate.check(im)
        t2 = time.monotonic()
        cap_ms.append((t1 - t0) * 1000.0)
        diff_ms.append((t2 - t1) * 1000.0)
    print(f"=== Chief v{CHIEF_VERSION} Benchmark ===")
    print(f"Frames sampled:      {n}")
    print(f"Avg screen capture:  {sum(cap_ms)/n:.2f} ms")
    print(f"Avg 256x160 diff:    {sum(diff_ms)/n:.2f} ms")
    print(f"Best model pick:     {select_best_model()}")
    return 0


def cmd_demo(_args: argparse.Namespace) -> int:
    from .evaluation.benchmarks import run_proof_point_demo

    rep = run_proof_point_demo()
    print(json.dumps(rep, indent=2))
    return 0 if rep.get("ok") else 1


def cmd_models(_args: argparse.Namespace) -> int:
    print("Providers:")
    for p in PROVIDER_MODELS:
        print(f"  - {p}")
    print("\nDeciders:")
    for d in DECIDER_CATALOG:
        print(f"  - {d}")
    print("\nIndian Neural Voices:")
    for k, v in INDIAN_VOICES.items():
        print(f"  - {k}: {v}")
    print(f"\nAuto-selected model: {select_best_model()}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    srv = ChiefBrainServer(host=args.host, port=args.port, mode=args.mode, provider=args.provider)
    print(f"Chief WebSocket Brain listening on ws://{args.host}:{args.port}/v1/session (mode={srv.mode})")
    asyncio.run(srv.serve_forever())
    return 0


def cmd_client(args: argparse.Namespace) -> int:
    cli = HeadlessClient(url=args.url)
    payload = {"type": "observe"} if args.observe else {"type": "run", "text": args.text or "", "mode": args.mode}
    res = asyncio.run(cli.send(payload))
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


def cmd_mcp(args: argparse.Namespace) -> int:
    srv = ChiefMCPServer(mode=args.mode, provider=args.provider)
    if args.http_port:
        httpd = srv.build_http_server(port=int(args.http_port))
        print(f"Chief MCP HTTP listening on http://127.0.0.1:{args.http_port}", file=sys.stderr)
        httpd.serve_forever()
        return 0
    srv.serve_stdio()
    return 0


def cmd_stop(_args: argparse.Namespace) -> int:
    """Trigger immediate local emergency stop on any running CHIEF instance (used by Taskbar Emergency Stop shortcut)."""
    import urllib.request

    stopped = False
    for port in range(8765, 8777):
        base = f"http://127.0.0.1:{port}"
        try:
            req = urllib.request.Request(
                f"{base}/v1/chief/stop",
                data=b"{}",
                headers={"Content-Type": "application/json", "Origin": base},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=0.8) as resp:
                if resp.status == 200:
                    stopped = True
                    break
        except Exception:
            continue
    if stopped:
        print("CHIEF emergency stop sent.")
        return 0
    print("No running CHIEF instance found on ports 8765-8776.")
    return 0


def cmd_autostart(args: argparse.Namespace) -> int:
    if args.action == "install-shortcuts":
        from .launcher_setup import install_zero_terminal_launchers

        res = install_zero_terminal_launchers(enable_autostart=True)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if args.action == "status":
        print(f"Auto-start: {'ENABLED' if is_autostart_enabled() else 'DISABLED'}")
        return 0
    st = set_autostart(args.action == "enable")
    print(f"Auto-start: {'ENABLED' if st else 'DISABLED'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="chief", description=f"Chief v{CHIEF_VERSION} — Freefall-aligned Windows AI Agent")
    p.add_argument("--minimized", action="store_true", help="Start minimized in system tray + floating orb without opening full HUD")
    sub = p.add_subparsers(dest="cmd")

    pg = sub.add_parser("gui", help="Launch Selen Cosmic Glass Floating 3D Orb + Tray (add --hud for full HUD window)")
    pg.add_argument("--tk", action="store_true", help="Launch classic Tkinter HUD instead of Edge App HUD")
    pg.add_argument("--hud", action="store_true", help="Open full Selen Glass HUD window on launch")
    pg.add_argument("--tray-only", action="store_true", help="Start Floating 3D Orb & System Tray without immediately opening HUD")
    pg.add_argument("--minimized", action="store_true", help="Start minimized in system tray + floating orb without opening full HUD")

    pv = sub.add_parser("voice", help="Interactive terminal voice mode (Indian neural voice)")
    pv.add_argument("--provider", default=None)
    pv.add_argument("--mode", choices=MODES, default="drive")
    pv.add_argument("--voice", default=None)
    pv.add_argument("--mute", action="store_true")

    pr = sub.add_parser("run", help="Run a single or multi-step command")
    pr.add_argument("--text", default="")
    pr.add_argument("--voice-file", default=None)
    pr.add_argument("--mode", choices=MODES, default="dry-run")
    pr.add_argument("--dry-run", action="store_true")
    pr.add_argument("--provider", default=None)
    pr.add_argument("--target-app", default="")
    pr.add_argument("--exclude-app", action="append", default=[])

    pd = sub.add_parser("doctor", help="Check screen capture, mic, neural voice, API keys, or export redacted diagnostics bundle")
    pd.add_argument("--provider", default=None)
    pd.add_argument("--json", action="store_true")
    pd.add_argument("--bundle", nargs="?", const="", default=None, help="Export secret-scrubbed JSON diagnostics bundle")

    prep = sub.add_parser("replay", help="Print 6-clock timing table for the latest run")
    prep.add_argument("run_id", nargs="?", default=None)

    pb = sub.add_parser("bench", help="Benchmark capture, stage p50/p95 latencies, OSWorld tasks, E2E & soak drills")
    pb.add_argument("--frames", type=int, default=10)
    pb.add_argument("--profile", action="store_true", help="Run stage-by-stage p50/p95 latency profiler")
    pb.add_argument("--osworld", action="store_true", help="Run 8-task OSWorld-style benchmark suite")
    pb.add_argument("--e2e", action="store_true", help="Run E2E latency & CPU-load emergency stop benchmark")
    pb.add_argument("--soak", action="store_true", help="Run repeated soak & crash-recovery drill")

    sub.add_parser("demo", help="Run safe repeatable proof-point demo")

    sub.add_parser("models", help="List supported providers, deciders, and Indian neural voices")

    ps = sub.add_parser("serve", help="Run local WebSocket brain server")
    ps.add_argument("--host", default="127.0.0.1")
    ps.add_argument("--port", type=int, default=8765)
    ps.add_argument("--mode", choices=MODES, default="dry-run")
    ps.add_argument("--provider", default=None)

    pc = sub.add_parser("client", help="Send a command to Chief WebSocket brain")
    pc.add_argument("--url", default="ws://127.0.0.1:8765/v1/session")
    pc.add_argument("--text", default="")
    pc.add_argument("--mode", choices=MODES, default="dry-run")
    pc.add_argument("--observe", action="store_true")

    pm = sub.add_parser("mcp", help="Expose Freefall-compatible MCP tools over stdio or HTTP")
    pm.add_argument("--mode", choices=MODES, default="dry-run")
    pm.add_argument("--provider", default=None)
    pm.add_argument("--http-port", type=int, default=0)

    pa = sub.add_parser("autostart", help="Manage Windows login auto-start and zero-terminal desktop/Start Menu shortcuts")
    pa.add_argument("action", choices=("status", "enable", "disable", "install-shortcuts"), default="status", nargs="?")
    sub.add_parser("stop", help="Trigger immediate Emergency Stop on the running CHIEF assistant")
    return p


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    known_cmds = {
        "gui", "voice", "run", "doctor", "replay", "bench", "demo",
        "models", "serve", "client", "mcp", "autostart", "stop", "-h", "--help",
    }
    if raw_args and raw_args[0] not in known_cmds and not raw_args[0].startswith("-"):
        # Support direct commands like: `chief open whatsapp` or `.\chief.bat open paint 3d and draw a 3d cube`
        raw_args = ["run", "--mode", "drive", "--text", " ".join(raw_args)]
    parser = build_parser()
    args = parser.parse_args(raw_args)
    if args.cmd in (None, "gui"):
        if getattr(args, "tk", False):
            from .ui import launch_gui

            return launch_gui()
        from .desktop import launch_desktop, load_desktop_settings

        st = load_desktop_settings()
        start_min = bool(getattr(args, "minimized", False)) or bool(getattr(args, "tray_only", False))
        want_hud = (bool(getattr(args, "hud", False)) or bool(st.get("open_hud_on_startup", False))) and not start_min
        return launch_desktop(open_hud_now=want_hud)
    dispatch = {
        "voice": cmd_voice,
        "run": cmd_run,
        "doctor": cmd_doctor,
        "replay": cmd_replay,
        "bench": cmd_bench,
        "demo": cmd_demo,
        "models": cmd_models,
        "serve": cmd_serve,
        "client": cmd_client,
        "mcp": cmd_mcp,
        "autostart": cmd_autostart,
        "stop": cmd_stop,
    }
    return dispatch[args.cmd](args)
