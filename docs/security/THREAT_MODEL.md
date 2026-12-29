# CHIEF 5.0 Threat Model & Security Boundaries

**Applies to:** CHIEF Desktop Agent (`CHIEF_VERSION = "4.0.0"`, `CHIEF_GENERATION = "5.0"`)  
**Target OS:** Windows 10 / 11 (x64, non-elevated user context)  
**Primary enforcement modules:** `chief/policy.py`, `chief/safety_hardening.py`, `chief/security_v5.py`, `chief/secret_vault.py`, `chief/browser_pw.py`, `chief/adapters/coding.py`, `chief/connectors.py`

---

## 1. Security Invariants (Non-Negotiable)

1. **Single policy authority:** Every action path (HUD, voice, CLI, MCP, WebSocket, multi-agent supervisor) routes through `PolicyGate` and `SessionManager.action_lock`.
2. **Human priority over autonomy:** `2×Esc` within 1.0s, HUD/tray emergency stop, or physical mouse takeover (`>75 px` deviation or `(0, 0)` corner slam) halts active plans and calls `release_all_inputs()` locally in `<50 ms`.
3. **Never leak secrets:** API keys are stored exclusively in Windows Credential Manager (`CredWriteW`) or DPAPI (`CryptProtectData` fallback) via `SecretVault`, masked in UI, never written to `.env.example` or Git, never forwarded in frontend logs or LLM prompts, and scrubbed by `redact_secrets()`.
4. **Never bypass platform boundaries:** CHIEF refuses to act on password/OTP/card fields, pauses on UAC/locked desktops (`LockApp.exe`, `LogonUI.exe`, `consent.exe`), reports UIPI `AccessDenied` honestly, and never solves/bypasses CAPTCHAs.
5. **Least privilege by default:** `LEAST_PRIVILEGE_PROFILES` (`strict_readonly`, `workspace_only`, `coding_sandbox`, `standard_desktop`) constrain scopes; `MultiAgentSupervisor` enforces per-specialist tool allowlists.

---

## 2. Threat Matrix & Mitigations

| Threat ID | Threat Scenario | Attack Surface | Mitigation Implemented | Verification |
|---|---|---|---|---|
| **T01** | **Prompt injection via screen/webpage/doc** | UIA text, OCR, fetched HTML, PDF/DOCX text | `<untrusted_data authority="none">` framing, `detect_prompt_injection()`, and `quarantine_injected_plan()` blocking poisoned High/Critical plans | `test_phase8`, `B08` |
| **T02** | **Accidental or malicious double-submit / send** | Email/form submit, `Ctrl+Enter`, `send_message`, `git push` | `DuplicateSubmitShield` (15s cooldown), parameter-bound 60s single-use `ApprovalRequest`, draft-first `GmailConnector`, approval-gated `GitSafeWorkflow.push()` | `test_phase8`, `test_phase13`, `test_phase14`, `B05`, `B06` |
| **T03** | **Secret exposure in logs, UI, or Git** | API keys (`DEEPSEEK_API_KEY`, etc.), credentials, `.env` | `SecretVault` (WinCred + DPAPI), `redact_secrets()`, `.gitignore`, placeholder-only `.env.example`, `audit_chief.py` static secret scanner | `test_phase11`, `audit_chief.py` |
| **T04** | **Malicious file paths & escape from workspace** | UNC SMB shares, NTFS ADS, Win32 device names, `.pem`/`.pfx`/`.kdbx`, browser `User Data`, uploads/downloads | `validate_file_path()`, `FileExplorerAdapter` root containment, `save_download_safely()` blocking executables, `prepare_file_upload()` blocking `.env` and out-of-root paths | `test_phase8`, `test_phase12`, `test_phase13` |
| **T05** | **Unsafe shell or elevated execution** | Coding agent commands, terminal adapter | `SandboxedCommandRunner` (`SandboxQuota`: wall-time, output-size, `allow_network=False`, blocks `runas`/destructive shell patterns) & `TerminalAppAdapter` command guard | `test_phase13` |
| **T06** | **Unauthorized connector / tool invocation** | External MCP / plugins / connectors | HMAC-signed `ConnectorManifest`, `ConnectorRegistry` allowlist + per-minute rate limit + `PermissionScope` check, per-tool `MCP_TOOL_SCOPES` | `test_phase10`, `test_phase14` |
| **T07** | **Tampered audit history or unsigned update** | Local audit logs, update bundles | `TamperEvidentAuditLog` (SHA-256 hash chain detecting edits, deletions, broken links) and `verify_signed_update_manifest()` (HMAC + per-file SHA-256 verification) | `test_phase15` |
| **T08** | **Wrong-window keystrokes / stale click target** | Focus steal mid-task, moved UI element | `FocusManager.verify_focus_ready()`, pre-type held-modifier + password shield, fresh `re_resolve_fresh()` right before cursor click | `test_phase3`, `test_phase12` |
| **T09** | **Non-vision model image leakage / misuse** | Screenshot sent to text-only DeepSeek/LLM model | `MODEL_CAPABILITIES` guard in `chief/vision.py` & `chief/providers.py` raising `VisionCapabilityError` or falling back to vision model / OCR | `test_phase11` |
| **T10** | **Stale checkpoint replays sensitive action** | Resumed crashed task with old `approval_id` | `TaskCheckpointStore.review_checkpoint()` strips stale `approval_id` on pending HIGH/CRITICAL/submit steps and blocks blind replay of in-flight non-idempotent actions | `test_phase7`, `test_phase12`, `soak drill` |
| **T11** | **Unrestricted outbound network access** | Local-only privacy mode or untrusted hosts | `SessionManager.local_only` lock, `ShareConsentStore`, `NetworkAllowlistPolicy` allowing only explicitly allowlisted hosts (+ localhost) | `test_phase1`, `test_phase15` |
| **T12** | **Memory poisoning / cross-project bleed** | Persisted user preferences vs ephemeral task memory | `ScopedMemoryEngine` opt-in enforcement, DPAPI encryption at rest, isolated `profile`/`project`/`task` scopes, conflict detection, key rotation, verified delete | `test_phase13` |

---

## 3. Known Residual Risks & Honest Limits

- **UIPI boundary:** An unprivileged CHIEF process cannot inspect or control elevated Administrator windows; this is intentional Windows security behavior.
- **Authenticode signing:** Update manifests are integrity-verified via HMAC + SHA-256 and portable package rollback drills are automated; production public-release binaries still require a commercial EV/OV Authenticode code-signing certificate.
- **Optional Playwright browser:** Live DOM automation activates only when the user explicitly installs `playwright` and browsers; offline HTML table/MFA/download/upload tests verify the control logic deterministically.
- **Live microphone & display hardware:** Automated suites verify algorithms, framing, state transitions, and safety gates offline; acoustic room echo, Bluetooth Hands-Free profiles, and physical multi-monitor DPI transitions require live user hardware checks.
