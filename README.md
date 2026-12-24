# Chief

A Windows screen agent combining `chief.py` (Tkinter + `google-genai` + `pyautogui` with 800×500 vector drawing/animation and image generation) with **`chief_app/`** and the complete integrated **`src/freefall/`** package (`freefall` v0.3.0).

## Contents
- `chief.py` & `run.bat` — Chief GUI assistant with Freefall v0.3.x parity features, screen actions, drawing, animation, and image generation.
- `chief_app/` — Modular desktop parity layer reusing `src/freefall/`:
  - `frame_gate.py` — Dense `256×160` luma `FrameGate` with baseline retention, changed-region bounds, and busy-screen suppression.
  - `privacy_shield.py` — Password manager window masking, Private One-App Mode masking + click guard, secure-field guard, and first-run `ShareConsentStore`.
  - `history.py` — `HistoryStore` (up to 200 tasks) with 6-clock timing (`See / Send / Think / Act / App / Check + Wait`), typed-text redaction on disk, `Today`/`Yesterday`/`Earlier` grouping, search, Dry-run Replay gating, and Copy log.
  - `memory.py` — Toggleable local `MemoryStore` and `AppNotesBridge` (wraps `freefall.app_notes`, injected only when matching app is active).
  - `diagnostics.py` — `RotatingScrubbedLog` (`chief.log` → `chief.1.log`–`chief.3.log`) and `build_diagnostic_report` (key presence only, all secrets redacted).
  - `executor_guards.py` — 4 modes, pointer tolerance, dangerous chord blocking, modified-typing check, `release_all_inputs`, zero-LLM instant-command router (`freefall.instant`), `MicrophoneAudioWatch`, and `AnswerCardState`.
- `src/freefall/` & `pyproject.toml` — Complete `freefall` package (brain, capture, audio/STT/TTS, act/UIA, providers, decide, live, MCP server, safety gate, telemetry, server, tasks).
- `run_freefall.bat` — Runs `python -m freefall` using `src/` on `PYTHONPATH`.
- `tests/test_chief_freefall_features.py` — Offline verification suite.

## Operational Modes
- **dry-run** *(default)* — Plans and logs intended actions without injecting input.
- **guide** — Shows step explanations and visual circle/arrow cues on Chief's canvas without acting.
- **background** — Runs approved actions through Chief's safety checks.
- **drive** — Controls mouse and keyboard through safety checks and confirmation prompts.

## Key Features
- **Instant Commands (Zero LLM Call):** `scroll down`, `next tab`, `zoom in`, `undo`, `open notepad`, `press <chord>`, `type <text>`, `again`, `a little more` route through `freefall.instant` and still pass through all safety checks.
- **Privacy Shield:** Masks visible password manager windows (`1Password`, `Bitwarden`, `KeePassXC`, `KeePass`, `Dashlane`, `LastPass`, `Proton Pass`, `Credential Manager`) black by default. Enable **Private App** to mask everything outside one target app and block clicks/drags outside its window.
- **First-Run Share Consent:** Explicitly lists hosted services receiving screen images and text before sending any frame; re-prompts if the model/provider changes.
- **History & Answer Card:** Inspect grouped task history with 6-clock timings, Replay non-redacted tasks in `dry-run`, Copy logs, or use the Answer Card (**Copy**, **Insert**, **Dismiss**, or **Copy a report** on error).
- **Per-App Notes & Memory:** Manage isolated per-app notes (never override safety rules) and toggle/clear local memory.
- **Diagnostic Report:** Copies OS/version/mode/key-presence info plus up to 64 KB of rotated logs with all secrets scrubbed.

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

### Offline Verification Tests
```powershell
$env:PYTHONPATH = "src;."
python -m unittest discover -s tests -p "test_chief_*.py" -v
```

## Safety
- **Emergency Stop:** Double-press `Esc` within 1 second (or click **Stop (2×Esc)**) to abort and release held keys/buttons.
- **Corner Failsafe:** Slam the mouse cursor into any screen corner to abort immediately (`pyautogui.FAILSAFE = True`).
- **Ask before acting:** Checked by default; prompts a confirmation dialog before desktop actions.
