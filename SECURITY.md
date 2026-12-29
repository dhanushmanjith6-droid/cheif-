# Security Policy & Threat Model Summary

CHIEF can observe your screen, hear your microphone, and inject mouse/keyboard events in `drive` mode. Security and privacy are enforced in code rather than prompt instructions alone. Full threat model: [THREAT_MODEL.md](docs/security/THREAT_MODEL.md).

## Core Guarantees

1. **API Keys & Secrets (`chief/secret_vault.py`)**
   - Keys are stored in **Windows Credential Manager** (`CredWriteW` / `CredReadW` / `CredDeleteW`) with Current-User **DPAPI** encrypted vault fallback (`~/.chief/secrets.dpapi`), or read from environment variables (`DEEPSEEK_API_KEY`, etc.).
   - Keys are **never** written to source code, `.env.example`, browser `localStorage`, config JSON, history, prompts, screenshots, or logs.
   - Key replacement (`replace_key_verified`) validates the new key before overwriting the previous valid key.
   - All logs and diagnostics pass through `redact_secrets()` (`freefall.redact`) and `freefall.typed_text`.

2. **Operational Mode Defaults (Honest Disclosure)**
   - **CLI (`chief run`)** defaults to `dry-run` (plans without injecting OS input).
   - **Desktop GUI (`chief.py` / Orb / HUD)** defaults to `drive` mode with `direct_commands=False` and `hands_free=False` (wake word `"Chief"` required by default) and explicit approval gates for high-risk actions.
   - **`background` mode** fails closed on Windows rather than faking background clicks that steal focus.

3. **Screen, Vision & Input Privacy**
   - Password-manager windows (`1Password`, `Bitwarden`, `KeePassXC`, `KeePass`, `Dashlane`, `LastPass`, `Proton Pass`, `Credential Manager`) and sensitive UIA password/secret controls are masked solid black before any vision request.
   - `WDA_EXCLUDEFROMCAPTURE` hides CHIEF overlays/orb from screen capture.
   - Images are **never** sent to non-vision models (e.g., `deepseek-chat` / `deepseek-reasoner` raise `VisionCapabilityError`).
   - Local-Only Privacy Lock (`session.local_only=True`) blocks all cloud provider egress.

4. **Input Injection & OS Boundary Safety**
   - Central `PolicyGate` enforces `PermissionScope`, `RiskLevel`, single-use 60-second parameter-bound `ApprovalRequest` cards, 15-second `DuplicateSubmitShield`, and `LoopCircuitBreaker`.
   - Pre-type checks refuse typing into password fields, while `Ctrl`/`Alt` modifiers are held, or when foreground window/app focus drifted (`STALE_STATE`).
   - Hard blocks protect UNC SMB paths, NTFS Alternate Data Streams, reserved Win32 device names, credential vaults, locked desktops, UAC prompts, and CAPTCHAs.
   - Double-press `Esc` within 1s, HUD/Orb/Tray Stop, spoken `"stop"`, or physical mouse movement (`>75 px` / `(0,0)` corner) aborts locally in `<50 ms` and calls `release_all_inputs()`.

5. **Tamper-Evident Auditing & Prompt-Injection Containment**
   - Screen text, OCR, web pages, and document contents are wrapped in `<untrusted_data authority="none">` and quarantined (`quarantine_injected_plan`).
   - `TamperEvidentAuditLog` (`chief/security_v5.py`) maintains a SHA-256 hash-chained audit ledger.

## Reporting a Vulnerability

Please report security issues privately via GitHub Security Advisories at `https://github.com/dhanushmanjith6-droid/cheif-/security/advisories`. Include reproduction steps and redacted output from `chief doctor --bundle`.
