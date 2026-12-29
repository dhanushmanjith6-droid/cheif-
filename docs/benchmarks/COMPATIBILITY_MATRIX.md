# CHIEF 5.0 Compatibility & Capability Matrix

This matrix distinguishes honestly between **verified automated tests**, **live Windows 11 integrations**, and **external/hardware-dependent limits**.

---

## 1. Platform & Runtime Support

| Component | Supported / Verified | Notes |
|---|---|---|
| **Operating System** | Windows 11 (verified on `10.0.26300-SP0`), Windows 10 x64 | Upstream `src/freefall/` macOS files are retained only as isolated reference; active `chief/` targets Windows. |
| **Python Runtime** | Python 3.12 (`3.12.15` verified in `.venv`) | `75` packages recorded in `docs/benchmarks/chief5_sbom.cdx.json`. |
| **Microsoft Office COM** | Desktop Word, Excel, PowerPoint via `pywin32==312` | Live STA COM verified (`test_phase18` **4/4 PASS**, `0` orphan processes); pure-Python OOXML fallback when Office is absent. |
| **Browser Automation** | `playwright==1.66.1` + Chromium (optional `browser` extra) | Installed and smoke-verified headless on Windows 11; falls back cleanly to Chrome/Edge UIA when absent. |
| **Display & DPI** | Single & multi-monitor, mixed DPI (`GetDpiForWindow` / `MonitorInfo`) | `DisplayTopologyTracker` tracks changes; physical monitor hot-unplug/replug requires live user verification. |
| **Accessibility** | Windows UI Automation (`uiautomation==2.0.29`), ephemeral `Windows.Media.Ocr`, HUD/Menu ARIA + `prefers-reduced-motion` | Password fields unconditionally blocked; GPU/custom canvases fall back to OCR/vision coordinates. |
| **Packaging** | WiX v4/v5 (`packaging/chief.wxs`, `Version="4.0.0.0"`), AppxManifest, winget, portable SHA-256 manifest + rollback drill | Commercial Authenticode certificate signing is external to local builds. |

---

## 2. Model Provider & Vision Matrix

| Provider | Default Endpoint | Key Storage | Discovery / Health Check | Vision & Failover Handling |
|---|---|---|---|---|
| **DeepSeek (Default)** | `https://api.deepseek.com` | `SecretVault` (WinCred / DPAPI) or `DEEPSEEK_API_KEY` | Live `/models` discovery + `test_provider_connection()` with `suggested_model` | **DeepSeek V4:** `deepseek-flash` (1M ctx, **Vision + Tools**), `deepseek-v4-pro` (1M ctx, Reasoning + Tools). Legacy `deepseek-chat` / `deepseek-reasoner` remain vision-blocked (`VisionCapabilityError`). `401`/`402` skips vendor straight to next configured provider. |
| **Gemini** | Google Generative AI API | `SecretVault` / `GEMINI_API_KEY` | Live `/models` check | Native multimodal (`gemini-3.5-flash-lite`, `gemini-3-flash-preview`, `gemini-4-hydrogen`, `gemini-3.8-flash`). |
| **OpenAI / OpenAI-Compat** | `https://api.openai.com/v1` (or custom URL) | `SecretVault` / `OPENAI_API_KEY` | `/models` discovery supported | Vision gated per model capabilities (`gpt-4.1-mini`, `gpt-4o-mini`, `gpt-4.1`). |
| **Anthropic** | Anthropic Messages API | `SecretVault` / `ANTHROPIC_API_KEY` | Health check supported | Vision supported on Claude multimodal models. |
| **Local (Ollama / LM Studio / vLLM)** | `http://127.0.0.1:*` | None required | Local endpoint probe | Available even when `local_only=True`. |
| **Fake Demo (`fake:demo`)** | In-process | None | Instant | Used strictly in offline tests/demos. |

---

## 3. Application & Workflow Adapter Matrix

| Adapter / Subsystem | Module | Status | Verification |
|---|---|---|---|
| **Selen Cosmic Glass Orb, 30 Icons, Menu, Settings & HUD** | `chief/theme.py`, `glass_*.py`, `hud_html.py`, `desktop.py` | Shipped & verified | Orb-only default launch (`--hud` opt-in), `selen_orb_preview.png`, `test_phase11`, `test_phase20`, `test_phase21`. |
| **Native Windows 11 Microsoft Office COM (Word/Excel/PowerPoint)** | `chief/office/` | Shipped & live-verified | `test_phase18` **4/4 PASS** on live Word, Excel & PowerPoint COM + `IndependentQualityInspector`. |
| **5-Lane Multitasking & Resource Lock Scheduler** | `chief/multitask.py`, `chief/scheduler_v5.py` | Shipped & verified | Single foreground desktop owner, 8 conflict checks, 9 HUD filters (`test_phase17`, `test_phase21`). |
| **File Explorer & Documents (DOCX/XLSX/PPTX/PDF + PNG charts)** | `chief/adapters/windows_apps.py`, `chief/adapters/documents.py` | Shipped & verified | Workspace-scoped atomic writes, version backup/restore (`test_phase13`, `B02`, `B03`, `B04`). |
| **Coding Agent (repo map, diff edit, sandboxed runner, git push gate)** | `chief/adapters/coding.py` | Shipped & verified | SHA-256 edit guard, `SandboxQuota`, approval-gated `git push` (`test_phase13`, `B05`). |
| **Browser Automation (tabs, MFA pause, downloads/uploads, tables)** | `chief/browser_pw.py` | Shipped & live-verified | Live headless Playwright Chromium DOM check + `test_phase12`, `B06`, `test_phase21`. |
| **Research Agent, Universal Search, Everyday, Undo, Workflows, Companion** | `chief/adapters/research.py`, `universal_search.py`, `everyday.py`, `undo_center.py`, `workflow_builder.py`, `companion.py`, `observability.py` | Shipped & verified | `test_phase14`, `test_phase19`, `B01`. |
| **Scoped Memory & Signed Connectors** | `chief/memory_engine.py`, `chief/connectors.py` | Shipped & verified | DPAPI encryption, HMAC manifests, rate limits, draft-first email (`test_phase13`, `test_phase14`). |
| **9-Specialist Supervisor + Independent Critic** | `chief/agents/supervisor.py` | Shipped & verified | Only `desktop_control` has click/type (`test_phase14`, `test_phase19`). |
| **Voice (`en`/`hi`/`te` detection, Edge-TTS retry, playback lock, mutex)** | `chief/voice.py`, `chief/desktop.py` | Shipped & verified | Single-voice playback lock, gender-matched SAPI fallback, Win32 `use_last_error=True` mutex (`test_phase5`, `test_phase20`). |

---

## 4. Known Unsupported / Refused Operations

- Bypassing CAPTCHAs, anti-bot gates, MFA prompts, or Windows UAC / SmartScreen dialogs.
- Reading, filling, clicking, or storing passwords, OTP codes, payment card fields, or browser credential vaults.
- Silent `background` clicks that steal foreground focus on Windows.
- Pushing Git commits, sending emails, or executing HIGH/CRITICAL actions without an unconsumed, parameter-bound `ApprovalRequest`.
