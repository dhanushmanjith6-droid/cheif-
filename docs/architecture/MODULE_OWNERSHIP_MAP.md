# CHIEF 5.0 — Module Ownership Map (`chief/` vs `src/freefall/`)

**Rule:** There must be **one authoritative action path** for desktop perception, policy evaluation, input injection, and verification. No model, plugin, or legacy module may inject OS input bypassing `PolicyGate` and `InputBroker`.

```text
Experience Layer (Glass Orb, Neon Menu, Violet Settings, HUD, Voice, CLI, MCP, WS)
        │
        ▼
Orchestration Layer (SessionManager, TaskPlanner, ClosedLoopOrchestrator, WorkflowScheduler)
        │
        ▼
Policy / Security Layer (PolicyGate, ApprovalRequest, SecretVault, SafetyHardening)
        │
        ▼
Action Layer (InputBroker, BrowserAdapter, File/Spreadsheet/App Adapters)
        │
        ▼
Verification Layer (PostconditionVerifier + PerceptionService + ContinuousDesktopVideoStream)
```

---

## 1. Exact Cross-Layer Imports (`chief/` → `src/freefall/`)

AST inspection confirmed **only 3 `chief/` modules** import from `src/freefall/`:

| CHIEF Module | Imported Symbol(s) | Reason |
|---|---|---|
| `chief/executor.py` | `freefall.typed_text` | Scrub typed text before persisting logs/history |
| `chief/input_broker.py` | `freefall.typed_text` | Register typed text into redaction buffer |
| `chief/storage.py` | `freefall.redact`, `freefall.typed_text` | Redact secrets & typed text in `RotatingLog` / `HistoryStore` |

All other `src/freefall/` modules (`105+` files, `~31,000` lines) are **not imported by `chief/`** and represent the upstream macOS-first Freefall reference tree.

---

## 2. Responsibility Ownership Matrix

| Capability | Authoritative CHIEF Owner | Coexisting / Legacy Duplicate | Target Phase 2 Action |
|---|---|---|---|
| **Screen Capture & Diffing** | `chief/perception.py` + `chief/live_vision.py` | `chief/vision.py` (helpers), `src/freefall/capture/` | Keep `chief/perception.py` as single owner; retain `vision.py` for `explain_screen()` + `FrameGate` wrapper |
| **UI Automation & OCR** | `chief/uia_adapter.py` + `chief/perception.py` | `WindowsUIABackend` in `chief/executor.py`, `src/freefall/act/ax.py` (macOS) | Unify `executor.py` onto `UIAAdapter` |
| **Input Injection** | `chief/input_broker.py` (`InputBroker`) | Legacy `pyautogui` calls in `executor.py`, `pc_tools.py`, `ui.py`, `src/freefall/act/` | Route remaining calls through `InputBroker`; keep `src/freefall/act/` isolated |
| **Emergency Stop & Takeover** | `chief/session.py` (`StopController`) | `src/freefall/safety/killswitch.py`, `src/freefall/act/interrupt*.py` | Keep `StopController` sole authority |
| **Policy & Approvals** | `chief/policy.py` + `chief/safety_hardening.py` | `src/freefall/safety/gate.py` (`3232L`) | Keep `chief/policy.py` sole gate |
| **Planning & Orchestration** | `chief/planner.py` + `chief/tools.py` | `src/freefall/brain/loop.py` (`3746L` total in `brain/`) | Keep `ClosedLoopOrchestrator` sole executor |
| **Model Providers & Discovery** | `chief/providers.py` (DeepSeek default) | `src/freefall/providers/` (`15` files, `3850L`) | Consolidate optional realtime/live adapters selectively in Phase 5 |
| **Voice / STT / TTS** | `chief/voice.py` (`1773L`) | `src/freefall/audio/` (`8` files), `src/freefall/live/` (`9` files) | Benchmark & selectively adopt streaming/VAD concepts in Phase 5 |
| **Memory & Credentials** | `chief/secret_vault.py` + `chief/skydive_extensions.py` (`ApprovedPreferenceStore`) | `chief/pc_tools.py` (`MemoryStore` plaintext JSON), `src/freefall/app_notes.py` | Consolidate user preferences into DPAPI `ApprovedPreferenceStore` in Phase 12 |
| **History & Checkpoints** | `chief/storage.py` + `chief/macros.py` | `src/freefall/tasks/`, `src/freefall/server/routines.py` | Keep `HistoryStore` + `TaskCheckpointStore` sole authorities |
| **MCP / HTTP / WS Servers** | `chief/server.py` + `chief/desktop.py` | `src/freefall/mcp/`, `src/freefall/server/` (`2999L`) | Keep `ChiefMCPServer` + `ChiefHUDServer` sole authorities |
| **Redaction & Privacy** | `freefall.redact` + `freefall.typed_text` (wrapped by `chief/storage.py`) | None | Keep shared; add regression tests in Phase 17 |
| **UI / Glass Experience** | `chief/glass_orb.py`, `chief/glass_icons.py`, `chief/glass_menu_html.py`, `chief/hud_html.py`, `chief/ai_pointer.py`, `chief/overlay.py` | `chief/ui.py` (Tk fallback) | Preserve `ui.py` strictly as thin fallback |
| **macOS-Only Modules** | N/A (Windows-first CHIEF) | `src/freefall/act/quartz.py`, `pyobjc` deps in `pyproject.toml` | Gate behind `sys_platform == 'darwin'` and mark upstream-only |

---

## 3. Complete `chief/` Module Inventory (`35` files)

| Module | Lines | Primary Layer |
|---|---:|---|
| `chief/__init__.py`, `chief/__main__.py` | `15` | Lifecycle |
| `chief/contracts.py` | `336` | Contracts |
| `chief/session.py` | `585` | Orchestration / Control Plane |
| `chief/policy.py` | `430` | Security / Policy |
| `chief/safety_hardening.py` | `221` | Security / Policy |
| `chief/secret_vault.py` | `369` | Security / Credentials (WinCred + DPAPI) |
| `chief/perception.py` | `793` | Perception |
| `chief/live_vision.py` | `426` | Perception (Continuous Stream) |
| `chief/uia_adapter.py` | `619` | Perception / Semantic UIA |
| `chief/vision.py` | `277` | Perception / Vision Failover |
| `chief/input_broker.py` | `712` | Actuation |
| `chief/verifier.py` | `257` | Verification |
| `chief/tools.py` | `1097` | Typed Tool Registry (20 tools) |
| `chief/planner.py` | `1209` | Orchestration / DAG Planner |
| `chief/router.py` | `769` | Fast Deterministic Router |
| `chief/providers.py` | `1157` | Intelligence / Providers (DeepSeek Default) |
| `chief/executor.py` | `2778` | Legacy + Engine Composition Root |
| `chief/pc_tools.py` | `1075` | OS Helpers / Reminders / Legacy Memory |
| `chief/browser_pw.py` | `409` | Browser Adapter (Optional Playwright) |
| `chief/macros.py` | `456` | Checkpoints & Semantic Macros |
| `chief/skydive_extensions.py` | `510` | DPAPI Prefs, Spreadsheet, Scheduler, Diagnostics |
| `chief/storage.py` | `471` | History, Audit Log & Redaction |
| `chief/profiler.py` | `502` | Benchmarks, Packaging & A01–A18 Gates |
| `chief/server.py` | `408` | MCP & WebSocket Server |
| `chief/cli.py` | `298` | CLI Experience |
| `chief/voice.py` | `1773` | Voice (Whisper STT + Edge TTS + Barge-In) |
| `chief/overlay.py` | `342` | Click-Through Annotation Overlay |
| `chief/ai_pointer.py` | `375` | Synchronized Glass AI Arrow Pointer |
| `chief/glass_icons.py` | `277` | 24 Custom 3D Glass SVG Icons |
| `chief/glass_orb.py` | `296` | Floating 3D Iridescent Ribbon Glass Orb |
| `chief/glass_menu_html.py` | `~420` | Neon Glass Context Menu + Violet Settings Card |
| `chief/hud_html.py` | `~990` | Glass HUD Shell |
| `chief/desktop.py` | `~1575` | Desktop App & Local HTTP/SSE Server |
| `chief/ui.py` | `961` | Classic Tkinter Fallback UI |
