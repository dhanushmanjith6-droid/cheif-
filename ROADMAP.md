# Chief Public Roadmap (Reconciled Truthful Status — CHIEF 4.0 Track)

Status legend:
- `[x]` **Shipped & Tested** in automated test suite (`tests/test_chief_v2.py`, `tests/test_phase1_control_plane.py`, `tests/test_phase2_perception_uia.py`, `tests/test_phase3_broker_verifier.py`, `tests/test_phase4_tools_planner.py`)
- `[~]` **Partial** (working foundation shipped; full CHIEF 4.0 capability scheduled below)
- `[ ]` **Planned** (not yet implemented)

---

## Baseline v3.2 + CHIEF 4.0 Phases 1–4 (Shipped & Verified)
- [x] **Interaction Shell:** Ultron Crimson Holographic HUD (`chief/hud_html.py`, Edge `--app` single-window dedupe), Floating 3D Neural Orb (`ChiefOrbWidget`), System Tray (`pystray`), and Tkinter `--tk` fallback (`test_13`, `test_17`)
- [x] **Provider Layer:** 10+ model families over persistent keep-alive HTTP/SSE (`Gemini`, `OpenAI`, `Anthropic`, `OpenRouter`, `DeepSeek`, `Ollama`, `LM Studio`, `vLLM`, `OpenAI-compatible`, `ChatGPT Codex`, `fake:demo`) with `CredReadW` / env secret loading (`test_07`, `test_10`, `test_18`)
- [x] **Voice Pipeline:** Continuous single-stream mic listener, dual offline-first `faster-whisper` (`tiny.en` wake + `small.en` command/dictation), auto-gain, and pipelined Indian Neural + Ultron DSP `ChiefTTS` (`test_06`, `test_12`, `test_18`)
- [x] **FastRouter & Desktop Tools:** 0 ms deterministic routing, app-first Windows UWP/Start Menu launcher with window deduplication, Windows File Explorer local file search, single-tab browser/YouTube organic playback, media/volume/brightness controls, Gmail draft composer, Paint 2D/3D & Studio SVG/Anime (`test_01`–`test_05`, `test_11`, `test_14`, `test_16`–`test_18`)
- [x] **Windows UI Automation Target Clicking (Foundation):** `WindowsUIABackend` bounded BFS center-clicking with screenshot coordinate fallback and hard `IsPassword` refusal on named match, coordinate hit-test, and focused typing (`test_15`, `test_16`)
- [x] **Phase 1 — Control Plane & Safety Gate:** Typed `ActionRequest`/`ActionResult`/`ApprovalRequest`/`TargetRef` contracts (`chief/contracts.py`), `SessionManager` + `<1 ms` `EventBus` + `<50 ms` `StopController` (`2×Esc` & physical mouse takeover in `chief/session.py`), central `PolicyGate` + path/origin/prompt-injection guards (`chief/policy.py`), and authenticated localhost HTTP/MCP/WebSocket transports (`test_phase1_control_plane.py`)
- [x] **Phase 2 — Perception Service & Full UIA Adapter:** Timestamped `DesktopState` snapshots, multi-monitor/DPI metadata, tile-level `changed_regions` incremental frame diffing, rolling context invalidation & secure-desktop pause (`chief/perception.py`), compact `#id` UIA element tree serializer, `automation_id`-first resolution, UIA control patterns (`Invoke`, `Value`, `Toggle`, `SelectionItem`, `ExpandCollapse`), fresh target re-resolution (`chief/uia_adapter.py`), and ephemeral `Windows.Media.Ocr` fallback (`test_phase2_perception_uia.py`)
- [x] **Phase 3 — Centralized Input Broker, Safe App Adapters & Postcondition Verifier:** Single serialized `InputBroker` (`chief/input_broker.py`) with UIA pattern-first actuation, fresh-target re-resolution right before clicking, configurable cursor speed profiles (`instant`, `fast`, `balanced`, `slow`, `teach`), mid-trajectory `<15 ms` Stop/human-takeover abort + guaranteed `release_all()`, pre-type held-modifier & password focus shield, deterministic `TextWorkspaceAdapter` / `WindowLayoutAdapter` / `SettingsAdapter`, and per-step semantic `PostconditionVerifier` (`chief/verifier.py`, `test_phase3_broker_verifier.py`)
- [x] **Phase 4 — Typed ToolRegistry, Task-Graph Planner & Observe-Act-Verify-Recover Loop:** Strongly-typed 17-tool `ToolRegistry` with strict parameter schema validation, `PolicyGate` enforcement, and `idempotent` classification (`chief/tools.py`), validated acyclic `TaskGraph` DAG + hybrid deterministic/`FastRouter`/LLM `TaskPlanner` + `ClosedLoopOrchestrator` with 1 safe idempotent retry, structured `fallback_node` recovery, and truthful completion classification (`VERIFIED` vs `ATTEMPTED_UNVERIFIED` vs `PARTIAL` vs `BLOCKED` vs `FAILED` in `chief/planner.py`, `test_phase4_tools_planner.py`)

---

## CHIEF 4.0 Autonomous Desktop Agent Milestones (Phases 5–9)
- [~] **Phase 5 — Real-Time Voice/Text Collaboration:** Live voice barge-in while Chief speaks or acts, streaming partial transcripts in HUD, and mid-task plan revision (`correction` / `append` / `replace`) without losing completed steps
- [ ] **Phase 6 — HUD Task Timeline & Click-Through Desktop Overlay:** Topmost transparent Win32 annotation overlay (UIA bounding boxes, circles, arrows, numbered badges) for **Teach Mode**, **Do Mode**, and **Confirm Mode**, plus interactive HUD Approval Cards
- [ ] **Phase 7 — Playwright Browser Adapter, Checkpoints & Macros:** Optional Playwright DOM locator skill (`role`/`label`/`text` + origin policy), crash-resumable `TaskCheckpoint`, and semantic `MacroRecorder` with mandatory dry-run preview
- [ ] **Phase 8 — Adversarial Safety Hardening:** End-to-end prompt-injection, stale-target, duplicate-submit, and runaway-loop circuit-breaker test suite across all transports
- [~] **Phase 9 — Performance Profiling, Installer & Release:** Stage-by-stage p50/p95 latency benchmarks, verified WiX/MSIX clean-VM install/upgrade/rollback, and `A01`–`A18` release acceptance gates
