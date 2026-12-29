# CHIEF 5.0 — Module Ownership Map (`chief/` vs `src/freefall/`)

**Rule:** There is **one authoritative action path** for perception, policy evaluation, input injection, multitasking desktop locks, and verification. No model, plugin, or specialist agent may inject OS input bypassing `PolicyGate` and `InputBroker`.

```text
Experience Layer (Selen Glass Orb, Neon Menu, Settings Card, HUD, Voice, CLI, MCP, WS, Companion)
        │
        ▼
Orchestration Layer (SessionManager, MultiTaskManager, TaskPlanner, ClosedLoopOrchestrator, WorkflowScheduler)
        │
        ▼
Policy / Security Layer (PolicyGate, ApprovalRequest, SecretVault, SafetyHardening, SecurityV5)
        │
        ▼
Action Layer (InputBroker [single foreground desktop owner], PlaywrightBrowser, Office COM, App/File/Coding Adapters)
        │
        ▼
Verification Layer (PostconditionVerifier, IndependentQualityInspector, PerceptionService, LiveVision)
```

---

## 1. Exact Cross-Layer Imports (`chief/` → `src/freefall/`)

AST inspection across all `70` `chief/` Python files and `108` `src/freefall/` files confirms **only 3 `chief/` modules** import from `src/freefall/`:

| CHIEF Module | Imported Symbol(s) | Purpose |
|---|---|---|
| `chief/executor.py` | `freefall.typed_text` | Scrub typed text before persisting logs/history |
| `chief/input_broker.py` | `freefall.typed_text` | Register typed text into redaction buffer |
| `chief/storage.py` | `freefall.redact`, `freefall.typed_text` | Redact secrets & typed text in `RotatingLog` / `HistoryStore` |

All remaining `src/freefall/` modules (`105+` files) are isolated upstream macOS/reference code and are **never invoked directly** by CHIEF's desktop runtime (with `chief/live_bridge.py` inspecting optional `src/freefall/live/` availability safely).

---

## 2. AST-Verified Function-Level Ownership Map (Section 13 Requirement)

Scanned via Python `ast` across `70` files in `chief/` and `108` files in `src/freefall/`:

| Responsibility | Authoritative CHIEF Functions | Upstream `src/freefall/` Functions (Isolated) | Authority Rule |
|---|---|---|---|
| **Screen Capture (`8` in `chief/`, `26` in `freefall/`)** | `chief/perception.py:observe()`, `chief/vision.py:capture_screen()`, `chief/tools.py:_handle_observe_desktop()`, `chief/live_vision.py:ContinuousDesktopVideoStream`, `chief/overlay.py:render_overlay_frame()`, `chief/ai_pointer.py:render_frame()` | `src/freefall/capture/backends.py:grab()`, `src/freefall/brain/loop.py:_wait_frames()`, `src/freefall/live/agent.py:_frames()` | `PerceptionService` + `LiveVision` are sole Windows capture owners. |
| **Input Injection (`21` in `chief/`, `2` in `freefall/`)** | `chief/input_broker.py:move_to()/click()/scroll()/hotkey()/paste_text()`, `chief/browser_pw.py:click_element()/click_locator()`, `chief/executor.py:resolve_click_action()` | `src/freefall/brain/loop.py:clicks_keep_app()` | `InputBroker` + `MultiTaskManager` foreground desktop lock enforce single-owner OS input. |
| **Task Planning (`8` in `chief/`, `4` in `freefall/`)** | `chief/planner.py:build_plan()/_plan_with_llm()/run_goal()/run_graph()/replan_on_environment_change()`, `chief/multitask.py:decompose_multitask_request()` | `src/freefall/act/events.py:plan_events()`, `src/freefall/brain/loop.py:_replan_watch()`, `src/freefall/decide/base.py:needs_replan()` | `TaskPlanner` + `ClosedLoopOrchestrator` + `MultiTaskManager` are sole planners. |
| **Memory & Credential Storage (`11` in `chief/`, `4` in `freefall/`)** | `chief/secret_vault.py:save_key()`, `chief/memory_engine.py:remember()`, `chief/skydive_extensions.py:set_preference()/get_preference()/delete_preference()/list_preferences()`, `chief/macros.py:review_checkpoint()`, `chief/desktop.py:save_desktop_settings()`, `chief/pc_tools.py:remember()` (legacy) | `src/freefall/redact.py:remember_env()`, `src/freefall/typed_text.py:remember()` | `SecretVault` (WinCred/DPAPI) owns secrets; `ScopedMemoryEngine` / `ApprovedPreferenceStore` own DPAPI memory. |
| **Model & STT Calls (`11` in `chief/`, `0` matched in `freefall/` top-level)** | `chief/providers.py:call_model()/call_with_failover()/stream_actions_with_failover()/discover_provider_models()`, `chief/voice.py:transcribe_audio_array()/transcribe_faster_whisper()/_transcribe_gemini_status()/transcribe_openai()/transcribe_windows_offline()/transcribe_wav()` | `src/freefall/providers/` (isolated reference tree) | `chief/providers.py` is sole LLM provider & capability router; `chief/voice.py` owns local-first Whisper STT & Edge-TTS. |

---

## 3. Complete `chief/` Subpackage Inventory (`70` Python Files)

- **Core Control Plane & Safety (`9`):** `__init__.py`, `__main__.py`, `contracts.py`, `session.py`, `policy.py`, `safety_hardening.py`, `secret_vault.py`, `security_v5.py`, `storage.py`
- **Perception, Actuation & Verification (`6`):** `perception.py`, `live_vision.py`, `uia_adapter.py`, `vision.py`, `input_broker.py`, `verifier.py`
- **Planning, Multitasking & Scheduling (`8`):** `router.py`, `tools.py`, `planner.py`, `executor.py`, `macros.py`, `multitask.py`, `scheduler_v5.py`, `skydive_extensions.py`
- **Intelligence, Voice, Memory & Productivity (`12`):** `providers.py`, `voice.py`, `live_bridge.py`, `meeting.py`, `memory_engine.py`, `digital_twin.py`, `everyday.py`, `universal_search.py`, `smart_clipboard.py`, `undo_center.py`, `proactive.py`, `workflow_builder.py`
- **Experience, Selen Glass UI & Transport (`11`):** `cli.py`, `desktop.py`, `ui.py`, `server.py`, `companion.py`, `observability.py`, `theme.py`, `glass_orb.py`, `glass_icons.py`, `glass_menu_html.py`, `hud_html.py`, `overlay.py`, `ai_pointer.py`, `pc_tools.py`, `browser_pw.py`, `profiler.py`
- **Native Windows & Domain Adapters (`chief/adapters/`, `5`):** `__init__.py`, `windows_apps.py`, `documents.py`, `coding.py`, `research.py`
- **Multi-Agent Coordination (`chief/agents/`, `2`):** `__init__.py`, `supervisor.py`
- **Native Windows 11 Microsoft Office COM (`chief/office/`, `8`):** `__init__.py`, `com_worker.py`, `office_manager.py`, `powerpoint.py`, `excel.py`, `word.py`, `office_verifier.py`, `export_manager.py`
- **Evaluation, Benchmarks & Release Readiness (`chief/evaluation/`, `3`):** `__init__.py`, `benchmarks.py`, `release_readiness.py`
