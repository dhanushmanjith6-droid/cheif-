# Chief

A lightweight Windows screen agent built with Python + Tkinter + `google-genai` + `pyautogui` that can operate the desktop, draw/animate vector shapes on an 800×500 canvas, and generate images.

## Setup & Run
1. Set your Gemini API key (optional — if unset, `chief.py` prompts on launch):
   ```bat
   set GEMINI_API_KEY=your_key_here
   ```
2. Run `run.bat` (creates `.venv`, installs dependencies, and starts `chief.py`).

## Safety
- **Failsafe:** Slam the mouse cursor into any screen corner to abort immediately (`pyautogui.FAILSAFE = True`).
- **Ask before acting:** Checked by default; prompts a confirmation dialog before desktop clicks, typing, hotkeys, or scrolling.
