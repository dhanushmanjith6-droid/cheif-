# CHIEF 4.0 — Windows-First Autonomous Real-Time Desktop Agent

A local-first Windows 10/11 autonomous desktop computer agent combining an **Ultron Crimson Holographic HUD**, **Floating 3D Neural Orb**, **click-through Win32 desktop annotation overlay (`Teach` / `Do` / `Confirm` modes)**, **continuous offline-first Whisper voice control + live TTS barge-in + mid-task plan revision**, **semantic Windows UI Automation (`Invoke`/`Value`/`Toggle`/`Select`) + ephemeral Windows OCR fallback**, **optional Playwright DOM locator & cited research skill**, **crash-resumable task checkpoints**, **semantic reusable macros**, and an **impossible-to-bypass Safety Control Plane** (`PolicyGate`, parameter-bound 60s approvals, `<50 ms` `2×Esc` emergency stop, and physical human mouse takeover).

## Quick Start
- **Launch Chief (Floating 3D Crimson Orb + Holographic HUD + System Tray):**
  Press **`Win + R`**, type **`chief`**, and press **Enter** — or run:
  ```powershell
  .\.venv\Scripts\python.exe chief.py
  ```
- **Start Orb & Tray quietly (no HUD popup):** `chief gui --tray-only`
- **Classic Tkinter Crimson HUD fallback:** `chief gui --tk`
- **Readiness Doctor & Diagnostics Bundle:** `chief doctor` (or `chief doctor --bundle diag.json`)
- **Stage Latency Profiler (p50 / p95):** `chief bench --profile`
- **Live Microphone & Whisper Diagnostic:** `.\.venv\Scripts\python.exe mic_test.py`
- **Live Screen Vision Check:** `.\.venv\Scripts\python.exe upgrade_chief.py check`
- **Dry-Run CLI Task:** `chief run --dry-run --text "open notepad and write hello"`

## Shipped & Verified Architecture (`CHIEF 4.0.0` — 80 Automated Tests, `A01`–`A18` + Skydive Acceptance Green)
- **Control Plane & Safety Gate (`chief/contracts.py`, `chief/session.py`, `chief/policy.py`, `chief/safety_hardening.py`):**
  - Authoritative `SessionManager` & `<1 ms` local `EventBus` shared across HUD, Voice, CLI, MCP, and WebSocket.
  - Central `PolicyGate` enforcing `PermissionScope`, `RiskLevel` (`low / medium / high / critical`), `Local-Only` privacy lock, `ShareConsentStore` cloud consent, stale `TargetRef` observation expiry, UNC/ADS/reserved-device/browser-vault path blocks (`A18`), and 15-second `DuplicateSubmitShield`.
  - Single-use, 60-second parameter-bound `ApprovalRequest` cards (`A14`) and `quarantine_injected_plan()` blocking poisoned screen/web prompt-injection hijacks (`A11`).
  - Priority `StopController`: global `2×Esc` within 1.0s (`A08`) and physical human mouse takeover (`>75 px` deviation or `(0, 0)` corner slam, `A09`) abort active tasks and call `release_all_inputs()` in `<50 ms`.
- **Perception, UIA Patterns & Centralized `InputBroker` (`chief/perception.py`, `chief/uia_adapter.py`, `chief/input_broker.py`, `chief/verifier.py`):**
  - Timestamped `DesktopState`, multi-monitor/DPI metadata, `256×160` tile `changed_regions`, secure-desktop/UAC auto-pause, `automation_id`-first UIA tree & pattern actuation (`A01`, `A02`), fresh pre-click re-resolution (`A12`), and leak-free ephemeral `Windows.Media.Ocr` fallback.
  - Interruptible smooth pointer trajectories (`instant`, `fast`, `balanced`, `slow`, `teach`), pre-type held-modifier & password focus shield (`A15`), deterministic `TextWorkspaceAdapter` (`A03`) / `WindowLayoutAdapter` / `SettingsAdapter`, and truthful `PostconditionVerifier` (`VERIFIED` vs `ATTEMPTED_UNVERIFIED` vs `PARTIAL`, `A13`).
- **Task-Graph Planner, Real-Time Voice Collaboration & Overlay (`chief/tools.py`, `chief/planner.py`, `chief/voice.py`, `chief/overlay.py`, `chief/hud_html.py`):**
  - 18-tool schema-validated `ToolRegistry` + acyclic `TaskGraph` `ClosedLoopOrchestrator` with 1 safe idempotent retry, structured `fallback_node` recovery, and `LoopCircuitBreaker`.
  - Live voice barge-in during TTS/execution with speaker anti-echo filtering (`A05`), streaming partial transcripts & hybrid voice/text turn ledger (`A06`), and in-flight mid-task plan revision (`append` / `correction` / `replace`, `A07`) preserving 100% of completed steps.
  - Click-through Win32 annotation overlay (`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOACTIVATE` + `WDA_EXCLUDEFROMCAPTURE`) for **Teach Mode** (`A10`), **Do Mode**, and **Confirm Mode**, plus Ultron HUD Task Timeline, Pause/Resume, and interactive Approval Cards.
- **Browser Skills, Checkpoints, Macros & Profiler (`chief/browser_pw.py`, `chief/macros.py`, `chief/profiler.py`):**
  - Optional Playwright DOM locator & cited Markdown web research skill (`A04`), crash-resumable `TaskCheckpointStore` (`A16`), semantic `MacroRecorder` with mandatory `dry-run` preview (`A17`), and p50/p95 stage profiler + WiX rollback verifier (`docs/ARCHITECTURE_CHIEF4.md`).

## Hotkeys & Emergency Controls
| Control | Action |
|---|---|
| `Esc` twice (`2×Esc` within 1s) | Immediate emergency stop & `release_all_inputs()` from any app |
| Physical mouse move (`>75 px`) / `(0,0)` corner | Human takeover in `drive` mode — cancels active pointer task immediately |
| `Ctrl + Alt + U` | Show / hide Floating 3D Neural Orb |
| `Ctrl + Shift + Space` | Open / focus Holographic Chief HUD |
| `Ctrl + Alt + Space` | Toggle listening / interrupt Chief |

## Known Limitations (Disclosed Honestly)
- Elevated Administrator windows enforce Windows UIPI (`AccessDenied`); an unprivileged Chief process detects and reports UIPI cleanly rather than bypassing UAC.
- Custom/GPU-rendered apps with sparse UIA trees fall back to `Windows.Media.Ocr` or `1600px / q85` visual coordinates.
- `background` mode fails closed on Windows rather than faking background clicks that steal focus.
- Optional `playwright` DOM automation activates automatically if `playwright` is installed; otherwise browser tasks use Chief's UIA + single-tab Chrome/Edge controller (`0` mandatory extra packages).
- CHIEF never operates across locked sessions, UAC secure desktops, CAPTCHAs, or password/credential fields.

## CHIEF 5.0 Generation Upgrade (`CHIEF_GENERATION = "5.0"`, `CHIEF_VERSION = "4.0.0"`)
CHIEF 5.0 builds directly on the verified CHIEF 4.0 control plane while keeping `CHIEF_VERSION = "4.0.0"` for WiX `MajorUpgrade` compatibility:
- **Glass UI Shell & Synchronized AI Arrow Pointer:** 3D iridescent glass ribbon orb (`chief/glass_orb.py`), 24 custom SVG icons (`chief/glass_icons.py`), Neon Glass Context Menu with ARIA/arrow-key nav & privacy badges, Deep-Violet Settings Card with Dark/Light/High-Contrast/Text Scale (`chief/glass_menu_html.py`), and real `InputBroker`-synced AI pointer overlay (`chief/ai_pointer.py`).
- **DeepSeek-First Provider Layer & `SecretVault`:** WinCred + DPAPI secret storage (`chief/secret_vault.py`), live `/models` discovery, verified key replacement, and vision-capability gating (`chief/providers.py`, `chief/vision.py`).
- **20-Phase Autonomous Capabilities:** NumPy frame-diff/topology/backpressure, `FocusManager`, multilingual voice (`en`/`hi`/`te`), dynamic replanning & checkpoint approval stripping, multi-tab browser/MFA/upload/download guards, Windows app/file adapters (`chief/adapters/windows_apps.py`), pure-Python DOCX/XLSX/PPTX/PDF + PNG charts (`chief/adapters/documents.py`), sandboxed coding agent (`chief/adapters/coding.py`), DPAPI `ScopedMemoryEngine`, HMAC-signed `ConnectorRegistry`, research briefs (`chief/adapters/research.py`), `PersistentWorkflowScheduler`, `MultiAgentSupervisor` + `IndependentCriticVerifier`, `TamperEvidentAuditLog`, OSWorld `B01`–`B08` benchmarks, E2E/soak drills, and CycloneDX 1.5 SBOM (`chief bench --osworld`, `chief bench --e2e`, `chief bench --soak`, `chief demo`).
- **Docs:** [Upgrade Guide](docs/user-guides/CHIEF5_UPGRADE_GUIDE.md) · [Threat Model](docs/security/THREAT_MODEL.md) · [Compatibility Matrix](docs/benchmarks/COMPATIBILITY_MATRIX.md) · [20-Phase Checklist](docs/architecture/CHIEF5_IMPLEMENTATION_CHECKLIST.md).
