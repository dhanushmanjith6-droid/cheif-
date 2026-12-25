# Chief v3.2 (CHIEF 4.0 Autonomous Track — Phase 1 Control Plane)

A local-first Windows 11 desktop AI agent combining an **Ultron Crimson Holographic HUD**, **Floating 3D Neural Orb**, **continuous offline-first Whisper voice control + Indian Neural TTS**, **Windows UI Automation target clicking**, **Windows File Explorer local search**, **single-tab browser/YouTube reuse**, and the **CHIEF 4.0 Safety Control Plane** (`SessionManager`, `EventBus`, `<50 ms` `StopController` with `2×Esc` & human mouse takeover, and central `PolicyGate`).

## Quick Start
- **Launch Chief (Floating 3D Crimson Orb + Holographic HUD + System Tray):**
  Press **`Win + R`**, type **`chief`**, and press **Enter** — or run:
  ```powershell
  .\.venv\Scripts\python.exe chief.py
  ```
- **Start Orb & Tray quietly (no HUD popup):** `chief gui --tray-only`
- **Classic Tkinter Crimson HUD fallback:** `chief gui --tk`
- **Readiness Doctor:** `chief doctor`
- **Live Microphone & Whisper Diagnostic:** `.\.venv\Scripts\python.exe mic_test.py`
- **Live Screen Vision Check:** `.\.venv\Scripts\python.exe upgrade_chief.py check`
- **Dry-Run CLI Task:** `chief run --dry-run --text "open notepad and write hello"`

## Shipped & Verified Capabilities (`v3.2.0` + `CHIEF 4.0 Phase 1`)
- **Interaction Shell (`chief/desktop.py`, `chief/hud_html.py`):** Frameless Edge `--app` Crimson Holographic HUD (with duplicate-window deduplication), 60 FPS 3D Neural Sphere, Floating 3D Desktop Orb (`ChiefOrbWidget`), and Windows System Tray (`pystray`).
- **CHIEF 4.0 Phase 1 Control Plane (`chief/contracts.py`, `chief/session.py`, `chief/policy.py`):**
  - Authoritative `SessionManager` & local `<1 ms` `EventBus` shared across HUD, Voice, CLI, MCP, and WebSocket.
  - Central `PolicyGate` enforcing `PermissionScope`, `RiskLevel` (`low / medium / high / critical`), `Local-Only` privacy lock, `ShareConsentStore` cloud egress checks, stale-target observation expiry (`TargetRef.is_stale()`), protected file-path boundaries, and `<untrusted_data>` prompt-injection framing.
  - Single-use, 60s-expiring, parameter-bound `ApprovalRequest` gates for high/critical operations.
  - Priority `StopController`: global `2×Esc` within 1.0s and physical human mouse takeover (`>75 px` deviation or `(0, 0)` corner slam in `drive` mode) abort active tasks and call `release_all_inputs()` in `<50 ms`.
  - Localhost origin & bearer-token guards on HTTP HUD, MCP HTTP, and WebSocket Brain (`127.0.0.1`).
- **Windows Computer & App Control (`chief/executor.py`, `chief/pc_tools.py`, `chief/router.py`):**
  - Windows UI Automation target-first center clicking (`WindowsUIABackend`) with visual-coordinate fallback and hard `IsPassword` refusal on named lookup, coordinate hit-test, and focused typing.
  - App-first launching (installed `.exe`, UWP Store apps, Start Menu `.lnk` cache, existing-window focus deduplication) before web fallback.
  - Local **Windows File Explorer** search & open (`Desktop`, `Downloads`, `Documents`, `Pictures`, `Videos`, `Music`, `OneDrive`, plus `search-ms:` fallback; executables highlighted safely with `/select,` instead of auto-running).
  - Single-tab Chrome/Edge reuse (`Ctrl+L` navigation), organic YouTube watch resolution, Win32 media transport keys, WMI brightness, CoreAudio/Win32 volume & mute, and pre-filled Gmail draft composition.
- **Voice & Speech (`chief/voice.py`):**
  - Unbroken single-stream `sounddevice` capture, offline-first `faster-whisper` (`tiny.en` wake detector + `small.en` command/clean-dictation transcriber), and pipelined `ChiefTTS` (`en-IN-PrabhatNeural`, `Neerja`, Hindi, Telugu, and Ultron metallic DSP).

## Hotkeys & Emergency Controls
| Control | Action |
|---|---|
| `Esc` twice (`2×Esc` within 1s) | Immediate emergency stop & `release_all_inputs()` from any app |
| Physical mouse move (`>75 px`) / `(0,0)` corner | Human takeover in `drive` mode — cancels active pointer task immediately |
| `Ctrl + Alt + U` | Show / hide Floating 3D Neural Orb |
| `Ctrl + Shift + Space` | Open / focus Holographic Chief HUD |
| `Ctrl + Alt + Space` | Toggle listening / interrupt Chief |

## Known Limitations (Disclosed Honestly)
- Some custom/GPU-rendered apps expose partial UI Automation trees and fall back to screenshot coordinates (`1600px / q85`).
- `background` mode fails closed on Windows rather than faking background clicks that steal focus.
- Cloud vision/chat models transmit masked screen crops or prompts to your configured provider (`GEMINI_API_KEY` / `OPENAI_API_KEY`, read only from env or Windows Credential Manager); enable `Local-Only` mode for strict zero-cloud operation.
- CHIEF never operates across locked Windows sessions, UAC secure desktop prompts, CAPTCHAs, or password fields.
