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

## 4. Ephemeral Data & Secret Flows
- **Secrets:** Read strictly at call time from environment variables or Windows Credential Manager (`CredReadW` in `chief/providers.py`). Never persisted to config, history, or logs; all logs and audit events pass through `redact_secrets()` and `freefall.typed_text`.
- **Screen & Audio:** Captured frames (`mss`) and microphone PCM buffers (`sounddevice`) stay in RAM by default (saved to disk only when the user explicitly requests a screenshot or studio artwork export). Password-manager windows are blacked out `(0, 0, 0)` prior to encoding.
- **Cloud Providers:** Disabled completely when `session.local_only = True`; gated by `ShareConsentStore` when `enforce_cloud_consent = True`.
