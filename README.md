# Chief

A Windows screen agent combining `chief.py` (Tkinter + `google-genai` + `pyautogui` with 800×500 vector drawing/animation and image generation) with the complete integrated **`src/freefall/`** package (`freefall` v0.3.0).

## Contents
- `chief.py` & `run.bat` — Standalone Chief GUI assistant (screen actions, drawing, animation, image generation).
- `src/freefall/` & `pyproject.toml` — Complete 111-file `freefall` package (brain, capture, audio/STT/TTS, act/UIA, providers, decide, live, MCP server, safety gate, telemetry, server, tasks).
- `run_freefall.bat` — Runs `python -m freefall` using `src/` on `PYTHONPATH`.

## Setup & Run

### Chief GUI
1. Set your Gemini API key (optional — if unset, `chief.py` prompts on launch):
   ```bat
   set GEMINI_API_KEY=your_key_here
   ```
2. Run `run.bat` (creates `.venv`, installs dependencies, and starts `chief.py`).

### Freefall CLI
```bat
run_freefall.bat --help
```
(Install dependencies from `pyproject.toml` into `.venv` before running full `freefall` modes.)

## Safety
- **Failsafe:** Slam the mouse cursor into any screen corner to abort immediately (`pyautogui.FAILSAFE = True`).
- **Ask before acting:** Checked by default; prompts a confirmation dialog before desktop clicks, typing, hotkeys, or scrolling.
