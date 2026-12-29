# CHIEF 4.0 -> CHIEF 5.0 Upgrade & Operator Guide

This guide covers upgrading an existing CHIEF 4.0 installation to **CHIEF 5.0** (`CHIEF_VERSION = "4.0.0"`, `CHIEF_GENERATION = "5.0"`), configuring DeepSeek V4 / Gemini securely, and running verification commands.

> **Compatibility Guarantee:** Package/manifest versions remain `4.0.0` (`Version="4.0.0.0"` in `packaging/chief.wxs`) to preserve clean WiX upgrade compatibility with existing CHIEF 4.0 installs. All legacy HUD markers, CLI flags, and hotkeys remain supported.

---

## 1. What's New in CHIEF 5.0

- **Selen Cosmic Glass Shell (Orb-Only Launch):** Default `chief.py` opens only the floating **Selen Cosmic Glass 3D Orb** (`#0f1d36` cosmic navy, `#65b2e3`/`#79bfed` ice cyan, `#7c87dc` amethyst violet) + System Tray (pass `--hud` or press `Ctrl+Shift+Space` for the full 3-panel HUD). Includes **30 custom 3D glass SVG icons**, Neon Glass Context Menu, Deep-Violet Settings Card, ARIA + `prefers-reduced-motion` accessibility, and `_QuietThreadingHTTPServer` (zero benign `WinError 10053` console noise).
- **Synchronized AI Arrow Pointer:** Driven by real `InputBroker` `pointer_*` events with motion trail, target highlight box, click ripple, typing/dragging/approval badges, Win32 overlay pump, and `restore_normal_cursor()`.
- **DeepSeek V4 & Multi-Provider `SecretVault`:** Supports **DeepSeek V4** (`deepseek-flash` 1M multimodal vision+tools & `deepseek-v4-pro` 1M reasoning) alongside Gemini, OpenAI, Anthropic, OpenRouter, and local Ollama. Stores keys in Windows Credential Manager + DPAPI (`SecretVault`), strips accidental quotes/brackets, deletes both modern and legacy WinCred entries on removal, and fails over cleanly across vendors on `401`/`402`.
- **Single-Voice Audio Reliability & Win32 Mutex:** `ChiefTTS` enforces a strict playback serialization lock, retries `edge_tts` before fallback, prevents PCM→MCI→SAPI replay bleed, matches Windows SAPI fallback by culture + gender, and uses a `use_last_error=True` Win32 named mutex (`Local\ChiefDesktop`) so duplicate CHIEF instances cannot talk over each other.
- **Native Windows 11 Microsoft Office COM & Playwright:** Dedicated STA COM worker (`chief/office/`) for real Word, Excel, and PowerPoint automation with `IndependentQualityInspector` + pure-Python OOXML fallback, 0 ms Office routing (`make a presentation on ...`), and `playwright==1.66.1` + Chromium browser DOM automation.
- **5-Lane Multitasking & Extensions 1–14:** Parallel Research / Files / Documents / API lanes with single foreground desktop owner, 8 conflict checks, persistent boot-wired `WorkflowScheduler`, `ComputerDigitalTwin`, `UniversalSearchEngine`, `UndoRecoveryCenter`, `SmartClipboardAssistant`, `MeetingIntelligenceService`, `ProactiveAssistant`, `VisualWorkflowBuilder`, `CompanionServer`, `ObservabilityTracker`, and 9-specialist `MultiAgentSupervisor`.

---

## 2. Upgrading From CHIEF 4.0

1. **Close any running CHIEF instance** (Right-click orb/tray → **Quit Chief**, or `2×Esc`).
2. **Pull or copy the updated repository** into your CHIEF folder and install optional extras as needed:
   ```powershell
   .\.venv\Scripts\python.exe -m pip install -e ".[chief,browser]"
   .\.venv\Scripts\playwright.exe install chromium
   ```
3. **Configure your API key securely** (never put real keys in `.env.example` or Git):
   - Launch CHIEF, click the floating orb → **Settings → API Settings**, select **DeepSeek** (or **Gemini**), paste a freshly generated API key, click **Save API Key**, then click **Test Connection** (auto-discovers `deepseek-flash` / `deepseek-v4-pro`) and **Set as Default**.
   - To clear any stale key, click **Remove API Key** (clears both `Chief:<ENV>` and legacy `<ENV>` WinCred entries and auto-switches to your next configured provider).
4. **Launch cleanly:**
   ```powershell
   cd C:\Users\VICTUS\.gemini\antigravity\scratch\Chief
   .\.venv\Scripts\python.exe chief.py
   ```
   *(Use `.\.venv\Scripts\pythonw.exe chief.py` for zero console window, or `chief.py gui --hud` to open the full Selen HUD immediately.)*

---

## 3. Verification & Benchmark Commands

```powershell
# Run full automated unit & integration tests (144 tests across 21 modules)
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v

# Run OSWorld-style 8-task benchmark suite (B01-B08)
.\.venv\Scripts\python.exe chief.py bench --osworld

# Run E2E latency + emergency-stop under CPU load benchmark
.\.venv\Scripts\python.exe chief.py bench --e2e

# Run crash-recovery soak drill (0 duplicate non-idempotent executions)
.\.venv\Scripts\python.exe chief.py bench --soak

# Run stage latency profiler, proof-point demo & diagnostics bundle
.\.venv\Scripts\python.exe chief.py bench --profile
.\.venv\Scripts\python.exe chief.py demo
.\.venv\Scripts\python.exe chief.py doctor --bundle diag.json
```

---

## 4. Rollback Guidance

- Portable distributions ship a SHA-256 `manifest.json`; `run_install_upgrade_rollback_uninstall_drill()` verifies backup restoration and hash parity.
- For MSI/WiX installs, uninstalling or rolling back uses standard Windows transactional `MajorUpgrade` without deleting `SecretVault` credentials or DPAPI memory unless explicitly removed.
- To reset only UI layout/theme settings without touching secrets, delete `%USERPROFILE%\.chief\desktop.json` (auto-recreated with `selen-glass` defaults on next launch).
