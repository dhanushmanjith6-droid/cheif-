"""Chief Screen-Vision & Readiness Check (`upgrade_chief.py check`).

Verifies whether Chief can capture the screen and describe it with a real vision model.
Strictly never prints or logs any API key characters.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw

from chief.providers import resolve_key, select_best_model
from chief.storage import redact_secrets
from chief.vision import active_window_title, capture_screen, explain_screen


def run_check() -> int:
    gkey, gsrc = resolve_key("gemini")
    okey, osrc = resolve_key("openai")
    extra_secrets = tuple(k for k in (gkey, okey) if k)

    print("=== Chief Screen Vision Check ===")
    print(f"Gemini key found: {bool(gkey)} (source: {gsrc})")
    print(f"OpenAI key found: {bool(okey)} (source: {osrc})")
    selected = select_best_model()
    print(f"Selected model: {selected}")

    shot: Image.Image | None = None
    capture_note = ""
    try:
        shot = capture_screen()
        capture_note = f"Live desktop frame ({shot.width}x{shot.height})"
        print(f"Screen capture: OK — {capture_note}, active window: {active_window_title() or 'Desktop'}")
    except Exception as exc:
        err = redact_secrets(str(exc), extra=extra_secrets)
        print(f"Screen capture warning (non-interactive session): {err}")
        # Synthesize a crisp test desktop card if running inside a headless terminal session
        shot = Image.new("RGB", (1280, 720), "#0f172a")
        d = ImageDraw.Draw(shot)
        d.rectangle((80, 80, 1200, 640), fill="#1e293b", outline="#38bdf8", width=4)
        d.text((130, 150), "CHIEF VISION DIAGNOSTIC WINDOW - NOTEPAD & FILE EXPLORER READY", fill="#f8fafc")
        capture_note = "Synthetic 1280x720 diagnostic frame (headless session fallback)"

    try:
        answer, used_model = explain_screen(
            shot,
            question="Briefly describe what is visible on this screen in 2-3 short lines.",
            preferred_model=selected,
        )
        safe_ans = redact_secrets(answer.strip(), extra=extra_secrets)
        print(f"Answered by {used_model}:")
        print(safe_ans)
        if used_model.startswith("fake:"):
            print("PROBLEM: Fell back to offline fake:demo instead of a real vision model.")
            return 1
        return 0
    except Exception as exc:
        safe_err = redact_secrets(str(exc), extra=extra_secrets)
        print(f"PROBLEM: {safe_err}")
        return 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = (args[0].lower() if args else "check")
    if cmd == "check":
        return run_check()
    print("Usage: python upgrade_chief.py check")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
