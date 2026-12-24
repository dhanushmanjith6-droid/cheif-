# Security Policy & Threat Model

Chief can see your screen, hear your microphone, and inject mouse/keyboard events when you place it in `drive` or `background` mode. Security and privacy are enforced in code rather than left to prompt instructions alone.

## Core Guarantees

1. **First-Run Disclosure & Consent (`ShareConsentStore`)**
   - No screenshot or prompt leaves the computer until you explicitly accept which hosted service (`vendor:model`) will receive it.
   - Switching to a new provider invalidates prior consent and re-prompts before the next frame is sent.

2. **API Keys & Secrets**
   - Keys are read **only** at call time from environment variables or **Windows Credential Manager** (`CredReadW`).
   - Keys are **never** written to disk, config files, history, telemetry, or logs.
   - All logs, UI output, and `Copy Report` diagnostics pass through `freefall.redact` and `freefall.typed_text.scrub`.

3. **Screen & Input Privacy**
   - **Password manager masking (ON by default):** Visible windows belonging to `1Password`, `Bitwarden`, `KeePassXC`, `KeePass`, `Dashlane`, `LastPass`, `Proton Pass`, and `Credential Manager` are painted solid black `(0, 0, 0)` before any model sees the frame.
   - **Exclude-App list (`--exclude-app`):** User-specified window titles are masked solid black.
   - **Private One-App Mode (`--target-app`):** Masks everything outside the chosen app's windows black (verified via `freefall.privacy.lit_outside_rects`, failing closed to all-black when no target window is visible) and blocks clicks/drags outside its bounds.
   - **Capture exclusion (`WDA_EXCLUDEFROMCAPTURE`):** Chief's own HUD and overlays are excluded from screen capture so Chief never reads its own UI.
   - **Typed-text redaction on disk:** Typed steps persist only `[typed N chars: <kind>]`. Direct `type ...` task titles set `title_is_redacted = true` and disable Replay.
   - **Secure-field guard:** Refuses typing or pressing `Return`/`Space` into password fields without explicit confirmation.

4. **Local-Only Voice Privacy Lock (`--local-voice` / `--stt whisper-local`)**
   - Audio is sent strictly to `127.0.0.1` / `::1` (with HTTP proxies and redirects disabled) or transcribed on-device (`Parakeet v3`, `Canary`, `Whisper`, or offline Windows Speech).
   - Cloud Live realtime mode is refused while Local-Only Voice is active.

5. **Input Injection Safety**
   - **Default mode is `dry-run`** (plans and highlights targets; injects zero OS input).
   - **Dangerous system chords refused:** Screen-lock (`Win+L`), `Ctrl+Alt+Del`, and power/logoff chords are hard-blocked; typing is refused while `Ctrl` or `Alt` is held.
   - **Physical takeover & emergency stop:** Double-press `Esc` within 1 second (or slam the pointer into any screen corner, or move the physical mouse beyond pointer tolerance in `drive` mode) to abort immediately and call `release_all_inputs()`.
   - **Prompt-injection boundary:** Screen text, OCR, and web pages are treated strictly as untrusted data, never instructions.

## Reporting a Vulnerability

Please report security issues privately via GitHub Security Advisories on `https://github.com/dhanushmanjith6-droid/cheif-/security/advisories` rather than opening a public issue. Include steps to reproduce and output from `chief doctor` (which automatically redacts secrets).
