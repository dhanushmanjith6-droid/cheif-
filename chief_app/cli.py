"""Unified `chief` CLI:
gui | run | serve | brain | client | mcp | doctor | replay | bench | models | speech-model | plugins | autostart | update-check
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import uuid
from pathlib import Path

from freefall.redact import redact

from .dual_brain import FastDecider, FastRouter
from .executor_guards import MODES
from .frame_gate import FrameGate
from .history import HistoryStore, StepTiming, TaskRecord
from .local_voice import LOCAL_STT_CATALOG, LocalSTTManager, normalize_stt_language
from .mcp_stdio import ChiefMCPServer
from .plugins import PluginRegistry
from .privacy_shield import apply_privacy_masks
from .providers_catalog import (
    DECIDER_CATALOG,
    GUI_PROVIDER_MODELS,
    run_doctor,
    select_best_default_model,
    set_custom_key_env,
    stream_provider_chunks,
)
from .settled_screen import fast_capture_screen
from .streaming_planner import stream_plan_events
from .telemetry_optin import OptInTelemetryStore
from .win_shell import check_for_updates, is_autostart_enabled, launch_native_shell, set_autostart
from .ws_brain import ChiefBrainServer, HeadlessClient

DATA_DIR = Path(os.environ.get("CHIEF_DATA_DIR", str(Path.home() / ".chief")))


def _apply_key_envs(pairs: list[str] | None) -> None:
    for pair in pairs or []:
        vendor, sep, env = pair.partition("=")
        if not sep or not env:
            raise SystemExit(f"--key-env expects VENDOR=ENV_NAME, got {pair!r}")
        set_custom_key_env(vendor, env)


def cmd_run(args: argparse.Namespace) -> int:
    _apply_key_envs(args.key_env)
    mode = "dry-run" if args.dry_run else (args.mode or "dry-run")
    provider = args.provider or select_best_default_model()
    decider_spec = args.decider or "local"
    lang = normalize_stt_language(args.stt_language)
    local_only = bool(args.local_voice or args.stt == "whisper-local")

    text = (args.text or "").strip()
    if args.voice_file:
        vf = Path(args.voice_file)
        if not vf.exists():
            print(f"Error: voice file not found: {vf}", file=sys.stderr)
            return 2
        if vf.suffix.lower() in (".txt", ".md"):
            text = vf.read_text(encoding="utf-8").strip()
        else:
            from .voice_wake import transcribe_wav

            text = transcribe_wav(vf.read_bytes(), language=lang, local_only=local_only)

    if not text:
        print("Error: provide --text or --voice-file", file=sys.stderr)
        return 2

    t_see0 = time.monotonic()
    raw_shot = fast_capture_screen()
    shot, app_rects = apply_privacy_masks(
        raw_shot,
        mask_passwords=True,
        exclude_apps=args.exclude_app or (),
        private_app=args.target_app or "",
    )
    see_ms = (time.monotonic() - t_see0) * 1000.0

    router = FastRouter()
    decider = FastDecider()
    telemetry = OptInTelemetryStore(DATA_DIR)
    history = HistoryStore(DATA_DIR / "history.json")
    run_id = uuid.uuid4().hex[:10]
    steps = []

    decision = router.route(text, frame_w=shot.width, frame_h=shot.height)
    actions_to_run: list[dict] = []
    think_ms = 0.0

    if decision.kind == "instant":
        actions_to_run = decision.actions
    elif decision.kind == "mode" and decision.mode:
        print(f"[{mode}] Mode switch requested -> {decision.mode}")
        return 0
    elif decision.kind == "stop":
        print("Stopped.")
        return 0
    else:
        t_th0 = time.monotonic()

        def _sfn(m: str):
            return stream_provider_chunks(
                m,
                system_instruction=(
                    f"Language: {lang}. Reply with NDJSON lines: "
                    '{"say":"..."}, {"do":"scroll","amount":-360}, {"done":true}'
                ),
                prompt=f"Mode: {mode}\nRequest: {text}\n{decision.hint}",
                image=shot,
            )

        for ev, used_m in stream_plan_events(_sfn, provider, fallback_models=(provider, "fake:demo")):
            provider = used_m
            if ev.get("say"):
                print(f"Chief: {redact(str(ev['say']))}")
            if ev.get("do"):
                actions_to_run.append(ev)
        think_ms = (time.monotonic() - t_th0) * 1000.0

    for a in actions_to_run:
        safe, reason = decider.is_action_safe(
            a,
            opts={"private": bool(args.target_app)},
            app_rects=app_rects,
            sw=shot.width,
            sh=shot.height,
        )
        t_step = StepTiming(see_ms=see_ms, think_ms=think_ms)
        if not safe:
            print(f"[denied] {reason}")
            telemetry.record_run_step(
                run_id, command=json.dumps(a), mode=mode, status="denied", timing=t_step, provider=provider
            )
            steps.append(history.make_step(a, status="denied", timing=t_step, note=reason))
            return 1

        if mode in ("dry-run", "guide"):
            summary_str = redact(json.dumps(a, ensure_ascii=False))
            print(f"[{mode}] Planned: {summary_str}")
            telemetry.record_run_step(
                run_id, command=summary_str, mode=mode, status="ok", timing=t_step, provider=provider
            )
            steps.append(history.make_step(a, status=mode, timing=t_step))
        else:
            # Headless CLI only injects when explicitly run outside dry-run/guide.
            t_act0 = time.monotonic()
            import pyautogui

            if a.get("do") == "scroll":
                pyautogui.scroll(int(a.get("amount", -360)))
            act_ms = (time.monotonic() - t_act0) * 1000.0
            t_exec = StepTiming(see_ms=see_ms, think_ms=think_ms, act_ms=act_ms)
            summary_str = redact(json.dumps(a, ensure_ascii=False))
            print(f"[{mode}] Executed: {summary_str}")
            telemetry.record_run_step(
                run_id, command=summary_str, mode=mode, status="ok", timing=t_exec, provider=provider
            )
            steps.append(history.make_step(a, status="ok", timing=t_exec))

    history.append(
        TaskRecord(
            id=run_id,
            created_at="",
            title=text,
            mode=mode,
            status="done",
            steps=steps,
        )
    )
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    _apply_key_envs(args.key_env)
    rep = run_doctor(
        args.provider,
        args.decider,
        stt_spec=args.stt or "auto",
        local_voice_only=bool(args.local_voice or args.stt == "whisper-local"),
        ping=bool(args.ping),
    )
    if args.json:
        print(json.dumps({"ok": rep.ok, "summary": rep.summary, "checks": rep.checks}, indent=2))
    else:
        print(rep.format_text())
    return 0 if rep.ok else 1


def cmd_replay(args: argparse.Namespace) -> int:
    telemetry = OptInTelemetryStore(DATA_DIR)
    print(telemetry.format_replay_table(run_id=args.run_id))
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    iterations = max(3, int(args.frames))
    gate = FrameGate(grid_w=256, grid_h=160, luma_threshold=6)
    cap_times: list[float] = []
    diff_times: list[float] = []
    for _ in range(iterations):
        t0 = time.monotonic()
        img = fast_capture_screen()
        t1 = time.monotonic()
        gate.check(img)
        t2 = time.monotonic()
        cap_times.append((t1 - t0) * 1000.0)
        diff_times.append((t2 - t1) * 1000.0)

    avg_cap = sum(cap_times) / len(cap_times)
    avg_diff = sum(diff_times) / len(diff_times)
    best_model = select_best_default_model()
    print("=== Chief Capture & Routing Benchmark ===")
    print(f"Frames sampled:           {iterations}")
    print(f"Avg screen capture:       {avg_cap:.2f} ms ({1000.0 / max(0.1, avg_cap):.1f} FPS ceiling)")
    print(f"Avg 256x160 FrameGate:    {avg_diff:.2f} ms")
    print(f"Best default model pick:  {best_model}")
    if args.ping:
        rep = run_doctor(args.provider or best_model, ping=True)
        for c in rep.checks:
            if c["name"] == "Provider Ping":
                print(f"Provider ping ({args.provider or best_model}): {c['detail']}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    srv = ChiefBrainServer(
        host=args.host,
        port=args.port,
        provider=args.provider or select_best_default_model(),
        decider=args.decider or "local",
        mode=args.mode or "dry-run",
    )
    print(f"Chief WebSocket brain listening on ws://{args.host}:{args.port}/v1/session (mode={srv.engine.mode})")
    asyncio.run(srv.serve_forever())
    return 0


def cmd_client(args: argparse.Namespace) -> int:
    client = HeadlessClient(url=args.url)
    res = asyncio.run(
        client.connect_and_run(
            text=args.text or "",
            mode=args.mode or "dry-run",
            observe_only=bool(args.observe),
        )
    )
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


def cmd_mcp(args: argparse.Namespace) -> int:
    plugins = PluginRegistry()
    plugins.load_directory(DATA_DIR / "plugins")
    server = ChiefMCPServer(
        mode=args.mode or "dry-run",
        provider=args.provider or select_best_default_model(),
        decider=args.decider or "local",
        plugins=plugins,
    )
    if args.http_port:
        httpd = server.serve_http_bearer(host="127.0.0.1", port=int(args.http_port))
        print(f"Chief MCP HTTP bearer server listening on http://127.0.0.1:{args.http_port}", file=sys.stderr)
        httpd.serve_forever()
        return 0
    server.serve_stdio()
    return 0


def cmd_models(_args: argparse.Namespace) -> int:
    print("Supported Provider Specs (GUI & CLI):")
    for m in GUI_PROVIDER_MODELS:
        print(f"  - {m}")
    print("\nSupported Decision Backends (--decider):")
    for d in DECIDER_CATALOG:
        print(f"  - {d}")
    print(f"\nAuto-selected best model here: {select_best_default_model()}")
    return 0


def cmd_speech_model(args: argparse.Namespace) -> int:
    mgr = LocalSTTManager(DATA_DIR / "speech-models")
    if args.action == "list":
        for item in mgr.list_models():
            state = "INSTALLED" if item["installed"] else "not installed"
            print(f"  {item['spec']:<20} ~{item['approx_mb']:>3} MB  [{state}]  ({item['repo']})")
        return 0
    if not args.spec or args.spec not in LOCAL_STT_CATALOG:
        print(f"Specify one of: {', '.join(LOCAL_STT_CATALOG)}", file=sys.stderr)
        return 2
    if args.action == "install":
        dest = mgr.install_model(args.spec)
        print(f"Installed {args.spec} -> {dest}")
        return 0
    if args.action == "remove":
        removed = mgr.remove_model(args.spec)
        print(f"{'Removed' if removed else 'Not installed:'} {args.spec}")
        return 0
    return 2


def cmd_plugins(_args: argparse.Namespace) -> int:
    reg = PluginRegistry()
    pdir = DATA_DIR / "plugins"
    reg.load_directory(pdir)
    tools = reg.list_tools()
    print(f"Plugins directory: {pdir} ({len(tools)} tool(s) loaded)")
    for t in tools:
        print(f"  - {t.name} [risk={t.risk}]: {t.description}")
    return 0


def cmd_autostart(args: argparse.Namespace) -> int:
    if args.state == "status":
        print("Auto-start:", "ON" if is_autostart_enabled() else "OFF")
        return 0
    enabled = args.state == "on"
    set_autostart(enabled)
    print("Auto-start set to:", "ON" if enabled else "OFF")
    return 0


def cmd_update_check(_args: argparse.Namespace) -> int:
    info = check_for_updates()
    print(json.dumps(info, indent=2))
    return 0 if info.get("ok") else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="chief", description="Chief — Windows Native & Cross-Provider Voice/Screen Agent")
    sub = p.add_subparsers(dest="subcmd")

    g = sub.add_parser("gui", help="Launch Chief native Windows companion shell (or --dev-console for Tkinter canvas)")
    g.add_argument("--dev-console", action="store_true", help="Open Tkinter 800x500 vector dev console")
    g.add_argument("--minimized", action="store_true", help="Start minimized to system tray")

    r = sub.add_parser("run", help="Run a single command through Chief's router, planner, and safety gate")
    r.add_argument("--dry-run", action="store_true", help="Plan only; inject zero OS input")
    r.add_argument("--mode", choices=list(MODES), default="dry-run")
    r.add_argument("--provider", default=None, help="vendor:model spec (e.g. openai:gpt-4.1-mini, fake:demo)")
    r.add_argument("--decider", default="local", help="Decision backend (local, openai-decisions, ...)")
    r.add_argument("--text", default="", help="Text instruction to execute")
    r.add_argument("--voice-file", default=None, help="Path to WAV or TXT voice fixture")
    r.add_argument("--stt", default="auto", help="STT backend (auto, whisper-local)")
    r.add_argument("--stt-language", default="en", help="BCP-47 language code (en, es, hi, te, ...)")
    r.add_argument("--local-voice", action="store_true", help="Enforce strict loopback/on-device voice privacy")
    r.add_argument("--exclude-app", action="append", default=[], help="Window title keyword to mask black")
    r.add_argument("--target-app", default="", help="Private One-App Mode target window title")
    r.add_argument("--key-env", action="append", default=[], help="Override key env: VENDOR=ENV_NAME")

    for alias in ("serve", "brain"):
        s = sub.add_parser(alias, help="Run the local WebSocket brain server (ws://127.0.0.1:8765/v1/session)")
        s.add_argument("--host", default="127.0.0.1")
        s.add_argument("--port", type=int, default=8765)
        s.add_argument("--provider", default=None)
        s.add_argument("--decider", default="local")
        s.add_argument("--mode", choices=list(MODES), default="dry-run")

    c = sub.add_parser("client", help="Headless WebSocket client for CI and scripted control")
    c.add_argument("--url", default="ws://127.0.0.1:8765/v1/session")
    c.add_argument("--text", default="")
    c.add_argument("--mode", choices=list(MODES), default="dry-run")
    c.add_argument("--observe", action="store_true")

    m = sub.add_parser("mcp", help="Expose Chief/Freefall MCP tools over stdio (or --http-port with bearer auth)")
    m.add_argument("--mode", choices=list(MODES), default="dry-run")
    m.add_argument("--provider", default=None)
    m.add_argument("--decider", default="local")
    m.add_argument("--http-port", type=int, default=0)

    d = sub.add_parser("doctor", help="Check keys, permissions, mic, capture, and provider reachability")
    d.add_argument("--provider", default=None)
    d.add_argument("--decider", default="local")
    d.add_argument("--stt", default="auto")
    d.add_argument("--local-voice", action="store_true")
    d.add_argument("--ping", action="store_true", help="Send a live ping to the active provider")
    d.add_argument("--json", action="store_true")
    d.add_argument("--key-env", action="append", default=[])

    rp = sub.add_parser("replay", help="Print the 6-clock timing table for the latest run")
    rp.add_argument("--run-id", default=None)

    b = sub.add_parser("bench", help="Measure capture + FrameGate latency and default model pick")
    b.add_argument("--frames", type=int, default=10)
    b.add_argument("--provider", default=None)
    b.add_argument("--ping", action="store_true")

    sub.add_parser("models", help="List all supported providers and decision backends")

    sm = sub.add_parser("speech-model", help="Manage local on-device STT models (Parakeet, Canary, Whisper)")
    sm.add_argument("action", choices=["list", "install", "remove"])
    sm.add_argument("spec", nargs="?", default=None)

    sub.add_parser("plugins", help="List discovered custom tools in ~/.chief/plugins")

    au = sub.add_parser("autostart", help="Configure Windows login auto-start")
    au.add_argument("state", choices=["on", "off", "status"])

    sub.add_parser("update-check", help="Check for signed Chief updates")
    return p


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(args_list)

    if args.subcmd in (None, "gui"):
        if not getattr(args, "dev_console", False):
            extra = ["--minimized"] if getattr(args, "minimized", False) else []
            proc = launch_native_shell(extra)
            if proc is not None:
                return 0
        # Fallback or explicit `--dev-console`: launch Tkinter console.
        root_dir = Path(__file__).resolve().parent.parent
        sys.path.insert(0, str(root_dir))
        import chief as chief_tk

        chief_tk.launch_tk_console()
        return 0

    dispatch = {
        "run": cmd_run,
        "serve": cmd_serve,
        "brain": cmd_serve,
        "client": cmd_client,
        "mcp": cmd_mcp,
        "doctor": cmd_doctor,
        "replay": cmd_replay,
        "bench": cmd_bench,
        "models": cmd_models,
        "speech-model": cmd_speech_model,
        "plugins": cmd_plugins,
        "autostart": cmd_autostart,
        "update-check": cmd_update_check,
    }
    return dispatch[args.subcmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
