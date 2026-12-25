"""Live Interactive Microphone, Voice Level & Wake-Word Diagnostic for Chief.

Usage:
  .\\.venv\\Scripts\\python.exe mic_test.py             # Live 5-second voice test (meter + Whisper + wake check)
  .\\.venv\\Scripts\\python.exe mic_test.py fix         # Unmute Windows mic to 100%, enable Chief listening, auto-tune threshold
  .\\.venv\\Scripts\\python.exe mic_test.py --seconds 7 # Record for 7 seconds instead of 5
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from chief.router import normalize_command_text, route_step
from chief.storage import get_data_dir
from chief.voice import (
    CHUNK,
    SR,
    ChiefTTS,
    WakeListener,
    _is_wake_text,
    fix_mic_level,
    list_mics,
    normalize_audio_gain,
    parse_wake,
    pick_mic,
    transcribe_audio_array,
)


def _settings_path() -> Path:
    return get_data_dir() / "desktop.json"


def _load_saved_settings() -> dict:
    p = _settings_path()
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _save_settings(data: dict) -> Path:
    p = _settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return p


def _check_windows_mic_privacy() -> str:
    if os.name != "nt":
        return "n/a"
    try:
        import winreg

        paths = (
            (r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone", "Value"),
            (r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone\NonPackaged", "Value"),
        )
        statuses: list[str] = []
        for subkey, val_name in paths:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as k:
                    val, _ = winreg.QueryValueEx(k, val_name)
                    statuses.append(str(val))
            except OSError:
                statuses.append("Unknown")
        return f"System={statuses[0]}, DesktopApps={statuses[1]}"
    except Exception:
        return "Unable to read registry"


def _bar(rms: float, max_ref: float = 1200.0, width: int = 32) -> str:
    filled = int(min(1.0, max(0.0, rms / max_ref)) * width)
    return "#" * filled + "-" * (width - filled)


def run_live_capture(seconds: float = 5.0, mic_wanted: str = "") -> tuple[np.ndarray, float, float, float, int | None, str]:
    import sounddevice as sd

    dev = pick_mic(mic_wanted)
    dev_name = sd.query_devices(dev)["name"] if dev is not None else "default"
    print(f"\n[2/4] Selected physical mic: [{dev}] {dev_name}")
    print(f'      Get ready to say: "Hey Chief, open YouTube"')
    if sys.stdin.isatty():
        for n in (3, 2, 1):
            print(f"\r      Starting in {n}...", end="", flush=True)
            time.sleep(0.7)
        print("\r      SPEAK NOW!                ")
    print(f"      Recording for {seconds:.1f}s (Chief current trigger threshold = 240)\n")

    frames: list[np.ndarray] = []
    levels: list[float] = []
    total_chunks = max(10, int((seconds * SR) / CHUNK))

    with sd.InputStream(samplerate=SR, channels=1, dtype="int16", blocksize=CHUNK, device=dev) as stream:
        for i in range(total_chunks):
            chunk = stream.read(CHUNK)[0][:, 0]
            frames.append(chunk.copy())
            lv = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
            levels.append(lv)
            elapsed = (i + 1) * CHUNK / SR
            print(f"\r      [{_bar(lv)}] RMS={lv:6.1f}  ({elapsed:4.1f}s / {seconds:.1f}s)", end="", flush=True)
    print("\n")

    audio_i16 = np.concatenate(frames)
    audio_f32 = audio_i16.astype(np.float32) / 32768.0
    sorted_lv = sorted(levels)
    noise_floor = sorted_lv[max(0, len(sorted_lv) // 5)] if sorted_lv else 0.0
    peak_rms = max(levels) if levels else 0.0
    avg_rms = sum(levels) / max(1, len(levels))
    return audio_f32, noise_floor, avg_rms, peak_rms, dev, dev_name


def apply_fix(*, measured_peak: float | None = None, measured_noise: float | None = None) -> None:
    print("\n=== Applying Chief Mic & Listening Fix ===")
    mic_res = fix_mic_level()
    print(f"1. Windows mic level fix: {mic_res}")

    saved = _load_saved_settings()
    saved["listening"] = True
    saved.setdefault("direct_commands", False)
    saved.setdefault("hands_free", False)
    saved.setdefault("speak", True)

    # Auto-calibrate trigger threshold if mic is quieter than 240
    old_thr = float(saved.get("rms_threshold", 240.0))
    if measured_peak is not None and measured_peak > 12.0:
        noise = measured_noise or 5.0
        if measured_peak < 240.0:
            new_thr = round(max(26.0, min(180.0, max(noise * 2.5, measured_peak * 0.35))), 1)
        else:
            new_thr = round(max(60.0, min(240.0, max(noise * 2.5, 140.0))), 1)
    else:
        # Quiet-laptop friendly default when run directly via `mic_test.py fix`
        new_thr = min(old_thr, 65.0)
    saved["rms_threshold"] = new_thr

    path = _save_settings(saved)
    print(f"2. Updated {path}:")
    print(f"   - listening       = True  (unmuted Chief's ears!)")
    print(f"   - direct_commands = {saved['direct_commands']} (say 'Hey Chief' first)")
    print(f"   - hands_free      = {saved['hands_free']}")
    print(f"   - rms_threshold   = {new_thr} (was {old_thr})")
    print("\nFix applied! Now start Chief with:")
    print(r"  .\.venv\Scripts\python.exe chief.py")
    print('Wait until the HUD shows LISTENING · SAY "CHIEF", then say: "Hey Chief, open YouTube"')


def main() -> int:
    parser = argparse.ArgumentParser(description="Live microphone, voice level, and wake-word test for Chief.")
    parser.add_argument("action", nargs="?", default="test", choices=("test", "fix"))
    parser.add_argument("--seconds", type=float, default=5.0, help="Recording duration in seconds (default: 5.0)")
    parser.add_argument("--model", default="", help="Override Whisper model (e.g. small.en, base.en, tiny.en)")
    parser.add_argument("--mic", default="", help="Optional substring of microphone name to test")
    args = parser.parse_args()

    if args.model:
        os.environ["CHIEF_WHISPER_MODEL"] = args.model.strip()

    print("=== Chief Live Voice & Microphone Diagnostic ===")
    print(f"[1/4] Windows Mic Privacy: {_check_windows_mic_privacy()}")
    mics = list_mics()
    print(f"      Physical MME mics:   {mics or '(none detected)'}")
    saved = _load_saved_settings()
    cur_listen = saved.get("listening", True)
    cur_thr = float(saved.get("rms_threshold", 240.0))
    print(f"      Saved desktop.json:  listening={cur_listen}, rms_threshold={cur_thr}, direct={saved.get('direct_commands', False)}, hands_free={saved.get('hands_free', False)}")
    if not cur_listen:
        print("      [!] Chief's microphone is currently MUTED in desktop.json (listening=false)!")

    if args.action == "fix":
        # Measure a brief 3s voice sample first if interactive, then apply tailored fix
        peak = noise = None
        if sys.stdin.isatty():
            try:
                _, noise, _, peak, _, _ = run_live_capture(seconds=min(3.5, args.seconds), mic_wanted=args.mic)
            except Exception as exc:
                print(f"      (Skipping live calibration sample: {exc})")
        apply_fix(measured_peak=peak, measured_noise=noise)
        return 0

    try:
        audio, noise, avg_rms, peak_rms, _dev, _dev_name = run_live_capture(seconds=args.seconds, mic_wanted=args.mic)
    except Exception as exc:
        print(f"\n[ERROR] Could not open microphone: {exc}")
        print("Check: Windows Settings -> Privacy & security -> Microphone -> turn ON 'Let desktop apps access your microphone'.")
        return 1

    print(f"[3/4] Signal Levels:")
    print(f"      Noise floor RMS : {noise:6.1f}")
    print(f"      Average RMS     : {avg_rms:6.1f}")
    print(f"      Peak speech RMS : {peak_rms:6.1f}  (Chief trigger bar = {cur_thr:.0f})")
    raw_peak_f = float(np.abs(audio).max()) if audio.size else 0.0
    boosted_peak_f = float(np.abs(normalize_audio_gain(audio)).max()) if audio.size else 0.0
    print(f"      Float32 peak    : {raw_peak_f:.4f} -> after Ultron auto-gain: {boosted_peak_f:.4f}")

    if peak_rms < 10.0:
        print("\n[DIAGNOSIS] Microphone captured near-zero audio (silent or blocked)!")
        print("  1) Open Windows Settings -> Privacy & security -> Microphone -> enable 'Let desktop apps access your microphone'.")
        print("  2) Check your laptop F-key / physical mic mute LED.")
        print("  3) Run: .\\.venv\\Scripts\\python.exe mic_test.py fix")
        return 2
    if peak_rms < cur_thr:
        print(f"\n[WARN] Your voice peak ({peak_rms:.1f}) is quieter than Chief's trigger threshold ({cur_thr:.0f})!")
        print("       Run: .\\.venv\\Scripts\\python.exe mic_test.py fix")

    model_label = os.getenv("CHIEF_WHISPER_MODEL", "small.en")
    print(f"\n[4/4] Running Chief local Whisper STT (model={model_label}, first run may download model)...")
    t0 = time.perf_counter()
    txt, handled = transcribe_audio_array(audio, beam_size=5, fast_wake=False)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    norm = normalize_command_text(txt)
    print(f"      STT latency     : {dt_ms:.0f} ms (handled={handled})")
    print(f"      Raw transcript  : {txt!r}")
    print(f"      Normalized      : {norm!r}")

    if not norm:
        print("\n[DIAGNOSIS] Whisper heard no clear words in that clip.")
        print("  - Speak a bit closer to the mic, or run: .\\.venv\\Scripts\\python.exe mic_test.py fix")
        return 1

    wp = parse_wake(norm)
    wl = WakeListener(ChiefTTS(enabled=False), direct_commands=False, hands_free=False)
    ev, payload = wl.process_transcript(norm, now=50.0)
    print(f"      Wake detected?  : {_is_wake_text(norm)} (parse_wake={wp})")
    print(f"      Chief decision  : event={ev!r}, payload={payload!r}")
    if ev == "command" and payload:
        rt = route_step(payload, resolve_yt_autoplay=False)
        print(f"      Router action   : kind={rt.kind!r}, subject={rt.subject!r}, actions={rt.actions}")
    elif ev == "ignore":
        print('      Tip: Start your sentence with "Hey Chief, ..." (e.g. "Hey Chief, open YouTube").')

    if not cur_listen or peak_rms < cur_thr:
        print("\nNext step -> run:")
        print(r"  .\.venv\Scripts\python.exe mic_test.py fix")
    else:
        print("\nMicrophone & wake pipeline look healthy! Start Chief with:")
        print(r"  .\.venv\Scripts\python.exe chief.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
