# CHIEF 4.0 Architecture & Safety Control Plane

## 1. Architectural Principles
1. **Preserve the Working Shell, Upgrade the Core:** Chief keeps its lightweight Python + Edge `--app` Ultron Crimson HUD (`chief/desktop.py`, `chief/hud_html.py`), Floating 3D Neural Orb, offline-first `faster-whisper` + `edge-tts` voice engine (`chief/voice.py`), and 0 ms `FastRouter` (`chief/router.py`), while separating session state, policy, perception, actuation, and verification into explicit typed layers.
2. **Impossible-to-Bypass Policy Gate:** Every action path (HUD, Voice, CLI, MCP, WebSocket) produces an `ActionRequest` evaluated by `PolicyGate` (`chief/policy.py`) before the OS receives input.
3. **Human Priority Invariant:** Direct user Stop (`2×Esc`, HUD/Orb/Tray Stop, spoken `"stop"`) and physical human mouse movement (`>75 px` deviation or `(0, 0)` corner slam in `drive` mode) trip `StopController` (`chief/session.py`), cancel the active `CancellationToken`, and call `release_all_inputs()` locally in `<50 ms` without waiting on any model or network call.
4. **Truthful Outcomes:** Steps distinguish `verified` (postcondition observed) from `attempted_unverified`, `dry_run`, `blocked`, and `failed`.

## 2. Phase 1 Control-Plane Modules
- `chief/contracts.py`: Typed dataclasses (`AgentSession`, `TaskState`, `PlanStep`, `DesktopState`, `TargetRef` with `ttl_s` & `is_stale()`, `ActionRequest`, `ActionResult`, `ApprovalRequest` with `params_fingerprint` & 60s expiry, `CancellationToken`, `AuditEvent`).
- `chief/session.py`:
  - `EventBus`: Thread-safe `<1 ms` local pub/sub bus (`state_changed`, `task_started`, `task_finished`, `approval_required`, `approval_resolved`, `emergency_stop`, `user_takeover`, `audit_event`).
  - `StopController`: Hardware/software emergency stop + physical mouse takeover detector.
  - `SessionManager`: Single authoritative owner of session permissions, active `TaskState`, pending `ApprovalRequest`, central `action_lock` (serializing OS input injection), and secret-scrubbed `AuditEvent` history.
- `chief/policy.py`:
  - Deterministic `classify_action()` mapping every tool/action to `(RiskLevel, PermissionScope)`.
  - Hard blocks on password/secret fields, expired `TargetRef` observations, protected OS/credential paths (`.ssh`, `.aws`, `.env`, `System32`), cross-origin localhost HTTP/WS requests, and cloud/network egress when `local_only=True`.
  - Single-use, 60-second parameter-bound `ApprovalRequest` verification for `HIGH` / `CRITICAL` actions.
  - `<untrusted_data authority="none">` framing and prompt-injection pattern detection for screen/window/web text.

## 3. Phase 2 Perception Service & Semantic UIA Adapter
- `chief/uia_adapter.py`:
  - Pure-Python `UIAElementNode` & `UITreeSnapshot` (never leaks raw COM objects).
  - Ranks candidates by stable `automation_id` -> exact accessible `name` + `role` -> token overlap.
  - Exposes `execute_pattern()` (`invoke`, `value`, `toggle`, `selection_item`, `expand`, `collapse`) with unconditional password-field refusal (`ErrorCode.BLOCKED_BY_POLICY`) and graceful UIPI `AccessDenied` handling on elevated windows.
  - `re_resolve_fresh(TargetRef)` re-queries live UIA right before actuation so moved/disappeared elements never cause stale blind clicks (`A12`).
- `chief/perception.py`:
  - `get_monitors_info()`, `get_dpi_scale()`, and `get_foreground_window_info()` (title, class, PID, process, exe, modal dialog flag, monitor ID, DPI).
  - `compute_changed_regions()` divides the `256×160` luma grid into screen tiles, returning changed bounding boxes and reusing `screenshot_ref` when static.
  - `is_secure_or_locked_desktop()` pauses capture safely on `LockApp.exe` / `LogonUI.exe` / `consent.exe` (UAC).
  - `PerceptionService` maintains a short-lived UIA cache (`1.2s`) that immediately invalidates on window focus change or `>=15%` screen layout shift, and runs ephemeral built-in Windows 10/11 `Windows.Media.Ocr.OcrEngine` (temp BMP unlinked in `finally:`) only when UIA is empty, custom-rendered, or access-denied.

## 4. Phase 3 Centralized InputBroker, Safe App Adapters & PostconditionVerifier
- `chief/input_broker.py`:
  - `InputBroker`: Single serialized OS actuation layer guarded by `SessionManager.action_lock` and `StopController`.
  - **Execution Hierarchy:** (1) Native UIA semantic patterns (`uia_invoke`, `set_value`, `toggle`, `select_item`, or `prefer_uia_invoke` on clicks), (2) fresh live UIA center re-resolution (`re_resolve_fresh`) right before moving the cursor (preventing stale clicks on moved/closed controls), (3) verified fallback/OCR coordinates with pre-click password hit-testing.
  - **Interruptible Smooth Pointer Profiles:** `SPEED_PROFILES` (`instant`, `fast`, `balanced`, `slow`, `teach`) step through incremental waypoints checking `CancellationToken` and physical human mouse takeover at every waypoint, emitting `pointer_ownership` events on `EventBus`, and calling `driver.release_all()` in `finally:` on abort/error.
  - **Pre-Type Guards:** Blocks typing while `Ctrl`/`Alt` modifiers are held and verifies focused element is never a password/credential control.
  - **Safe Deterministic Windows Adapters:**
    - `TextWorkspaceAdapter`: Creates, writes, appends, and reads UTF-8 documents strictly inside an approved workspace root via `validate_file_path` (avoiding brittle blind typing).
    - `WindowLayoutAdapter`: Snapshots, moves/resizes, and restores top-level Win32 window placements.
    - `SettingsAdapter`: Launches safe `ms-settings:` deep-link URIs without registry or elevated shell mutations.
- `chief/verifier.py`:
  - `PostconditionVerifier`: Evaluates observable postconditions (`file_exists`, `file_contains`, `uia_element_present`, `uia_element_absent`, `window_title_contains`, `process_active`, `window_bounds_near`, `screen_changed`) with bounded cancellation-aware polling.
  - Enforces truthful outcome classification: returns `ResultTruth.VERIFIED` only when observed evidence matches, `ResultTruth.ATTEMPTED_UNVERIFIED` when no postcondition was declared, and `ResultTruth.FAILED` with structured `ErrorCode` (`TIMEOUT` / `TARGET_NOT_FOUND` / `CANCELLED`) when unmet.

## 5. Phase 4 Typed ToolRegistry, Task-Graph Planner & Closed-Loop Orchestrator
- `chief/tools.py`:
  - `ToolRegistry` & `ToolSpec`: Registers 17 typed desktop/workspace/UIA/verification tools with JSON-schema export (`list_schemas()`), strict parameter & type validation (`validate_call()`), central `PolicyGate` evaluation, `dry-run` / `guide` non-mutating planning, postcondition verification upgrades, and explicit `idempotent` tagging (`type_text`, `press_key`, `toggle_uia`, `drag_path`, and `write_workspace_doc(append=True)` are strictly non-idempotent).
- `chief/planner.py`:
  - `TaskGraph` & `TaskNode`: Acyclic DAG validated via topological sort (`validate_dag()` rejecting cycles and missing dependencies) with optional `fallback_node` alternatives and `EventBus` progress broadcasts (`plan_updated`, `step_updated`).
  - `TaskPlanner`: Decomposes goals via 0-ms deterministic workspace/settings/`FastRouter` recipes first, falling back to structured LLM JSON planning with `<untrusted_data authority="none">` foreground/UIA framing.
  - `ClosedLoopOrchestrator`: Runs `Observe -> Gate -> Act -> Verify -> Recover`. Re-observes live UIA/OCR and performs **at most 1 automatic retry** exclusively on idempotent steps encountering `TARGET_NOT_FOUND` / `STALE_STATE` / `TIMEOUT`; never auto-retries non-idempotent or policy-blocked steps; skips downstream dependents of failed/blocked steps; and classifies overall completion truthfully (`VERIFIED`, `ATTEMPTED_UNVERIFIED`, `PARTIAL`, `BLOCKED`, `FAILED`, `DRY_RUN`).

## 6. Phase 5 Real-Time Voice/Text Collaboration & Mid-Task Plan Revision
- `chief/voice.py`:
  - **Speaker Anti-Echo Barge-In (`A05`):** `ChiefTTS` tracks `current_spoken_text`; `is_speaker_self_echo()` and `evaluate_barge_in()` allow near-field human speech above `rms_threshold * barge_in_rms_multiplier` to interrupt active TTS or ongoing desktop tasks immediately on `"stop"` / `"wait"` / `"Chief ..."` / `"actually ..."` / `"also ..."`, while dropping `>=60%` token-overlap speaker bleed.
  - **Streaming Partial Transcripts (`A06`):** `WakeListener` emits `on_partial` (`transcript_partial` on `EventBus`) immediately upon fast wake burst detection and every `~1.4s` during multi-clause utterances.
- `chief/session.py` & `chief/planner.py`:
  - **Unified Voice/Text Turn Ledger (`A06`):** `SessionManager.record_turn()` logs voice and typed turns in one shared session ledger (`input_mode` auto-transitions to `"hybrid"` when both modalities are used).
  - **Live Mid-Task Plan Revision (`A07`):** `classify_mid_task_utterance()` and `revise_task_graph()` mutate an executing `TaskGraph` safely under `ClosedLoopOrchestrator._rev_lock` (`append` adds downstream steps; `correction` and `replace` supersede only unexecuted `queued` steps while preserving 100% of already-completed `verified` / `attempted_unverified` steps and bumping `plan_version`).

## 7. Phase 6 Click-Through Desktop Overlay, HUD Task Timeline & Approval Cards
- `chief/overlay.py`:
  - `OverlayShape` & `render_overlay_frame()`: Renders corner-bracket UIA highlight boxes, target circles, directional vector arrows, and secret-scrubbed numbered step badges onto an RGBA canvas.
  - `apply_win32_click_through()`: Applies `WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE` and `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` so annotations never block user mouse clicks, never steal focus, and never pollute `mss` screen captures.
  - `DesktopOverlayManager`: Drives **Teach Mode** (`build_teach_walkthrough()` — `A10` non-mutating visual guidance), **Do Mode** (auto-synced to `pointer_ownership`), and **Confirm Mode** (auto-synced to `approval_required`), clearing immediately on `emergency_stop` / `user_takeover`.
- `chief/hud_html.py`, `chief/desktop.py` & `chief/session.py`:
  - Live HUD `#task-timeline`, `#approval-card` (`Approve Once` / `Decline` bound to `approval_id`), cooperative `set_paused()` / `wait_if_paused()` Pause/Resume controls (`/v1/chief/pause_resume`), `/v1/chief/teach`, `/v1/chief/clear_overlay`, Pointer Speed picker, and Local-Only Privacy Lock toggle.

## 8. Phase 7 Playwright Browser Adapter, Task Checkpoints & Semantic Macros
- `chief/browser_pw.py`:
  - `PlaywrightBrowserAdapter`: Optional lazy-imported Playwright DOM locator adapter (`role`, `label`, `placeholder`, `text`, `test_id`) with injectable `BrowserPageDriver` protocol (`0` mandatory new runtime packages).
  - Blocks unsafe schemes (`javascript:`, `data:`, `file:`, `chrome://`, `edge://`), respects `local_only`, blocks DOM password/OTP/card inputs and unapproved purchase/submit buttons, wraps extracted page text in `<untrusted_data source="web_page" authority="none">` (filtering prompt-injection lines), and formats cited Markdown research briefs (`A04`).
- `chief/macros.py`:
  - `TaskCheckpointStore` (`A16`): Saves secret-redacted step progress after every step in `ClosedLoopOrchestrator`; `resume_checkpoint()` skips already-completed steps (`0` duplicate runs) and refuses automatic re-execution of interrupted mid-flight non-idempotent steps unless explicitly authorized.
  - `MacroRecorder` (`A17`): Records semantic parameterized workflows (`{slot}` variables, stripping ephemeral pixel coordinates and secrets) and requires a matching `preview_macro()` (`dry-run`) fingerprint before permitting live `drive` execution.

## 9. Phase 8 Adversarial Safety Hardening & Circuit Breakers
- `chief/safety_hardening.py` & `chief/policy.py`:
  - **Poisoned-Plan Quarantine (`A11`):** `quarantine_injected_plan()` inspects every LLM-generated `TaskGraph` when screen, UIA, OCR, or web text triggers `detect_prompt_injection()`. Any poisoned plan attempting High/Critical actions, navigation to untrusted domains from the injected payload, or unrequested file writes is blocked and audited before step 1 executes.
  - **Anti-Double-Submit Shield:** `DuplicateSubmitShield` blocks duplicate submit/send/purchase/`Ctrl+Enter` actions within a 15-second cooldown window, even if re-approved or re-emitted.
  - **Runaway-Loop Circuit Breaker:** `LoopCircuitBreaker` halts task graphs exceeding `max_steps_per_task` (`30`) or repeating `>=3` consecutive identical failing tool calls.
  - **Advanced Windows Path Firewall (`A18`):** `validate_file_path()` blocks UNC SMB network shares (`\\server\share`), NTFS Alternate Data Streams (`file.txt:stream`), reserved Win32 device names (`CON`, `NUL`, `COM1`..`LPT9`), private key/certificate extensions (`.pem`, `.pfx`, `.kdbx`, `.key`), and Chrome/Edge `User Data` credential vaults.

## 10. Phase 9 Stage Latency Profiler, Packaging Rollback & A01–A18 Acceptance Harness
- `chief/profiler.py`:
  - `run_latency_benchmark()` (`chief bench --profile`): Computes p50, p95, mean, min, and max latencies across `stop_abort` (`p95 < 50 ms`), `event_bus` (`< 5 ms`), `policy_gate` (`< 10 ms`), `fast_router` (`< 10 ms`), `frame_diff` (`< 25 ms`), `perception_cached` (`< 15 ms`), and `verify_postcondition` (`< 25 ms`).
  - `verify_packaging_and_rollback()`: Parses `packaging/chief.wxs` (`Version="4.0.0.0"`, `Scope="perUser"`, stable `UpgradeCode`, transactional `MajorUpgrade`), stages a clean portable distribution with SHA-256 `manifest.json`, simulates mid-upgrade file corruption, restores from backup snapshot, and verifies exact SHA-256 hash parity.
  - `evaluate_acceptance_gates()`: Executes all 18 release acceptance gates (`A01`–`A18`) end-to-end with structured pass/fail evidence.

## 11. Skydive Roadmap Extensions (Focus Guard, Dialog Pause, DPAPI Preferences, Cross-App Copy & Diagnostics)
- `chief/skydive_extensions.py`:
  - **Win32 DPAPI Local Encryption (`dpapi_encrypt` / `dpapi_decrypt`) & `ApprovedPreferenceStore`:** Encrypts user-approved long-term preferences at rest using Windows Current-User `CryptProtectData`, strictly separated from ephemeral per-task `TaskWorkingMemory` (`authorizes_sensitive_actions = False`), with full user inspect, update, and delete controls.
  - **Cross-App Browser -> Spreadsheet Copy (`SpreadsheetAdapter`):** Parses A1 cell coordinates (`A1`, `B2`, `AA3`) over workspace `.csv`/`.tsv` sheets and pairs with `extract_web_value`, `write_spreadsheet_cell`, and `read_spreadsheet_cell` in `ToolRegistry` (now 20 typed tools).
  - **Task Templates & `WorkflowScheduler`:** Built-in parameterized workflow templates and cooperative scheduling honoring `PolicyGate`, mandatory `dry-run` preview (`A17`), and `StopController`.
  - **Redacted Diagnostics Bundle (`chief doctor --bundle`):** Exports OS/DPI/monitors, readiness checks, completion/recovery/unsafe-block metrics, p50/p95 stage latencies, and secret-scrubbed logs (zero raw screenshots).
- Additional Skydive Control-Loop Guards:
  - **Pre-Type Application Focus Check (`chief/input_broker.py`):** Blocks typing (`ErrorCode.STALE_STATE`) if `expected_window`/`expected_app` lost foreground focus.
  - **Unexpected Modal Dialog Pause (`chief/planner.py`):** Pauses in `waiting_for_user` and summarizes dialog buttons whenever an unexpected modal/permission dialog appears mid-task.
  - **Natural Mid-Task Hold (`"do not send it yet"`):** Strips pending unexecuted send/submit steps or pauses active execution while preserving completed work.
  - **Controlled FPS, Window Crop, Screen-Active Indicator & Per-Tool MCP Scopes:** `PerceptionService.max_fps`, `#screen-indicator` (`● Screen Active`) in HUD, checkpoint expiry TTLs (`24h`), history edit/delete/retention controls, and local `MCP_TOOL_SCOPES` enforcement.

## 12. Ephemeral Data & Secret Flows
- **Secrets:** Read strictly at call time from environment variables or Windows Credential Manager (`CredReadW` in `chief/providers.py`). Never persisted to config, history, or logs; all logs and audit events pass through `redact_secrets()` and `freefall.typed_text`.
- **Screen & Audio:** Captured frames (`mss`) and microphone PCM buffers (`sounddevice`) stay in RAM by default (saved to disk only when the user explicitly requests a screenshot or studio artwork export). Password-manager windows are blacked out `(0, 0, 0)` prior to encoding.
- **Cloud Providers:** Disabled completely when `session.local_only = True`; gated by `ShareConsentStore` when `enforce_cloud_consent = True`.

## 13. CHIEF 5.0 Layer Extensions (`CHIEF_GENERATION = "5.0"`)
- **Glass Shell & AI Pointer:** `chief/glass_orb.py`, `chief/glass_icons.py`, `chief/glass_menu_html.py`, `chief/ai_pointer.py` (`Win32PointerOverlayWindow`).
- **Secure Provider & Vault Layer:** `chief/secret_vault.py` (WinCred + DPAPI), DeepSeek-default `chief/providers.py` (`/models` discovery, `MODEL_CAPABILITIES`), vision-gated `chief/vision.py`.
- **Adapters & Intelligence:** `chief/adapters/windows_apps.py`, `chief/adapters/documents.py` (pure-Python OOXML + atomic version history + `LocalSemanticIndex`), `chief/adapters/coding.py`, `chief/adapters/research.py`, `chief/memory_engine.py`, `chief/connectors.py`, `chief/scheduler_v5.py`, `chief/agents/supervisor.py`.
- **Hardening & Evaluation:** `chief/security_v5.py` (`TamperEvidentAuditLog`, `LEAST_PRIVILEGE_PROFILES`, `NetworkAllowlistPolicy`, signed updates), `chief/evaluation/benchmarks.py` (`B01`–`B08`, E2E, soak, proof-point demo), `chief/evaluation/release_readiness.py` (CycloneDX 1.5 SBOM + install/upgrade/rollback/uninstall drill).
- **See also:** [CHIEF 5.0 Checklist](architecture/CHIEF5_IMPLEMENTATION_CHECKLIST.md), [Threat Model](security/THREAT_MODEL.md), [Compatibility Matrix](benchmarks/COMPATIBILITY_MATRIX.md), [Upgrade Guide](user-guides/CHIEF5_UPGRADE_GUIDE.md).
