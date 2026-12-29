# CHIEF 5.0 — Windows-First Autonomous Real-Time Desktop Agent

A local-first Windows 10/11 autonomous desktop computer agent (upgraded from **CHIEF 4.0**; `CHIEF_GENERATION = "5.0"`, `CHIEF_VERSION = "4.0.0"` preserved for WiX `MajorUpgrade` compatibility) combining a **Selen Cosmic Glass Floating 3D Orb & Compact Glass Menu**, **30 custom 3D glass SVG icons**, **synchronized Win32 AI Arrow Pointer**, **click-through desktop annotation overlay (`Do` / `Teach` / `Watch` modes)**, **single-voice continuous offline-first Whisper voice control + live TTS barge-in + mid-task plan revision**, **native Windows 11 Microsoft Office COM automation (Word, Excel, PowerPoint)**, **Playwright Chromium browser automation**, **5-lane multitasking with single foreground desktop ownership**, **DeepSeek V4 (`deepseek-flash` / `deepseek-v4-pro`) & multi-provider `SecretVault`**, and an **impossible-to-bypass Safety Control Plane** (`PolicyGate`, parameter-bound 60s approvals, `<50 ms` `2×Esc` emergency stop, and physical human mouse takeover).

## Quick Start
- **Launch Chief (Floating Selen Cosmic Glass 3D Orb + System Tray):**
  ```powershell
  .\.venv\Scripts\python.exe chief.py
  ```
  *(Use `.\.venv\Scripts\pythonw.exe chief.py` for zero console window.)*
- **Open Full Selen Cosmic Glass HUD on launch:** `.\.venv\Scripts\python.exe chief.py gui --hud` *(or press `Ctrl+Shift+Space` anytime)*
- **Classic Tkinter HUD fallback:** `chief gui --tk`
- **Readiness Doctor & Diagnostics Bundle:** `chief doctor` (or `chief doctor --bundle diag.json`)
- **Benchmarks & Proof-Point Demo:** `chief bench --osworld` · `chief bench --e2e` · `chief bench --soak` · `chief bench --profile` · `chief demo`
- **Live Microphone & Screen Vision Checks:** `.\.venv\Scripts\python.exe mic_test.py` · `.\.venv\Scripts\python.exe upgrade_chief.py check`
- **Dry-Run CLI Task:** `chief run --dry-run --text "open notepad and write hello"`

## Shipped & Verified Architecture (`148` Tests — `144` Automated + `4` Live Windows 11 Office COM, `8/8` OSWorld, `7/7` Latency Budgets)
- **Control Plane & Safety Hardening (`chief/contracts.py`, `chief/session.py`, `chief/policy.py`, `chief/safety_hardening.py`, `chief/security_v5.py`):**
  - Authoritative `SessionManager`, `<1 ms` local `EventBus`, and `TamperEvidentAuditLog` (SHA-256 hash chain) shared across HUD, Voice, CLI, MCP, WebSocket, and Companion.
  - Central `PolicyGate` enforcing `PermissionScope`, `LEAST_PRIVILEGE_PROFILES`, `NetworkAllowlistPolicy`, `RiskLevel` (`low / medium / high / critical`), `Local-Only` privacy lock, `ShareConsentStore`, stale `TargetRef` expiry, UNC/ADS/reserved-device/browser-vault path blocks, 15s `DuplicateSubmitShield`, parameter-bound 60s `ApprovalRequest` cards, and `quarantine_injected_plan()`.
  - Priority `StopController`: global `2×Esc` within 1.0s and physical human mouse takeover (`>75 px` deviation or `(0, 0)` corner slam) abort active tasks and call `release_all_inputs()` in `<50 ms` (`16.0 ms` p95 under CPU load).
- **Perception, UIA Patterns & Centralized `InputBroker` (`chief/perception.py`, `chief/live_vision.py`, `chief/uia_adapter.py`, `chief/input_broker.py`, `chief/verifier.py`, `chief/ai_pointer.py`):**
  - Timestamped `DesktopState`, `DisplayTopologyTracker`, vectorized NumPy `changed_regions`, `TemporalScreenTracker`, secure-desktop/UAC auto-pause, `automation_id`-first UIA tree & pattern actuation, fresh pre-click re-resolution, and ephemeral `Windows.Media.Ocr` fallback.
  - Interruptible smooth pointer trajectories synchronized with `AIPointerController`, `FocusManager` wrong-window & password focus shield, and truthful `PostconditionVerifier`.
- **5-Lane Multitasking, Office COM & Productivity (`chief/multitask.py`, `chief/office/`, `chief/adapters/`, `chief/agents/supervisor.py`):**
  - Independent concurrent lanes (Research, File Ops, Document Generation, API/Background, and single-owner Foreground Desktop Control) with resource locks, 8 conflict checks, and boot-wired persistent `WorkflowScheduler`.
  - Native Windows 11 STA COM automation (`chief/office/`: Word, Excel, PowerPoint + `IndependentQualityInspector` + pure-Python OOXML fallback), 0 ms Office command routing, `FileExplorerAdapter`, sandboxed `coding` agent with SHA-256 edit guard and approval-gated `git push`, `research` brief exporter, `ScopedMemoryEngine`, signed `ConnectorRegistry`, `ComputerDigitalTwin`, `UniversalSearchEngine`, `UndoRecoveryCenter`, `SmartClipboardAssistant`, `VisualWorkflowBuilder`, and 9-specialist `MultiAgentSupervisor`.
- **Selen Cosmic Glass Shell, Voice & DeepSeek V4 (`chief/theme.py`, `chief/glass_*.py`, `chief/hud_html.py`, `chief/voice.py`, `chief/providers.py`, `chief/secret_vault.py`):**
  - Floating Selen Cosmic Glass 3D Orb (`selen-glass`), 30 custom 3D glass SVG icons, Neon Glass Context Menu, Deep-Violet Settings Card, ARIA + `prefers-reduced-motion` accessibility, and `_QuietThreadingHTTPServer`.
  - Single-voice `ChiefTTS` playback lock with Edge-TTS retry, anti-bleed guard, gender-matched SAPI fallback, multilingual (`en`/`hi`/`te`) detection, anti-echo barge-in, and `use_last_error=True` Win32 single-instance mutex.
  - DeepSeek V4 (`deepseek-flash` 1M multimodal vision+tools, `deepseek-v4-pro` 1M reasoning) + Gemini / OpenAI / Anthropic / OpenRouter / Ollama with WinCred + DPAPI `SecretVault` and `401`/`402` cross-vendor failover.

## Hotkeys & Emergency Controls
| Control | Action |
|---|---|
| `Esc` twice (`2×Esc` within 1s) | Immediate emergency stop & `release_all_inputs()` from any app |
| Physical mouse move (`>75 px`) / `(0,0)` corner | Human takeover in `drive` mode — cancels active pointer task immediately |
| `Ctrl + Alt + U` | Show / hide Floating Selen 3D Orb |
| `Ctrl + Shift + Space` | Open / focus Full Selen Glass HUD |
| `Ctrl + Alt + Space` | Toggle listening / interrupt Chief |

## Known Limitations (Disclosed Honestly)
- Elevated Administrator windows enforce Windows UIPI (`AccessDenied`); an unprivileged Chief process detects and reports UIPI cleanly rather than bypassing UAC.
- Custom/GPU-rendered apps with sparse UIA trees fall back to `Windows.Media.Ocr` or `1600px / q85` visual coordinates.
- `background` mode fails closed on Windows rather than faking background clicks that steal focus.
- Native Office COM requires desktop Microsoft Office (falls back cleanly to pure-Python OOXML otherwise); Outlook COM is unavailable if desktop Outlook is not installed.
- CHIEF never operates across locked sessions, UAC secure desktops, CAPTCHAs, or password/credential fields; production public MSI builds require an external Authenticode signing certificate.

## Architecture, Security & Benchmark Documentation
- [Verified Baseline & Section-13 Feature Matrix](docs/architecture/PHASE1_BASELINE_AUDIT.md)
- [AST Module Ownership Map (`chief/` vs `src/freefall/`)](docs/architecture/MODULE_OWNERSHIP_MAP.md)
- [20-Phase Implementation Checklist](docs/architecture/CHIEF5_IMPLEMENTATION_CHECKLIST.md)
- [Verified Windows 11 Benchmark Report](docs/benchmarks/VERIFIED_BENCHMARK_REPORT.md) · [CycloneDX 1.5 SBOM](docs/benchmarks/chief5_sbom.cdx.json)
- [Compatibility Matrix](docs/benchmarks/COMPATIBILITY_MATRIX.md) · [Threat Model](docs/security/THREAT_MODEL.md) · [Upgrade Guide](docs/user-guides/CHIEF5_UPGRADE_GUIDE.md)
