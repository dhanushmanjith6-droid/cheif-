# CHIEF 5.0 Compatibility & Capability Matrix

This matrix distinguishes honestly between **verified offline/unit behavior**, **built-in Windows live integration**, and **optional external dependencies**.

---

## 1. Platform & Runtime Support

| Component | Supported / Verified | Notes |
|---|---|---|
| **Operating System** | Windows 11 (verified on `10.0.26300-SP0`), Windows 10 x64 | Linux/macOS upstream `src/freefall/` files are retained only as reference; active `chief/` targets Windows. |
| **Python Runtime** | Python 3.12 (`3.12.15` verified in `.venv`) | `0` mandatory new external runtime packages beyond `.venv`. |
| **Display & DPI** | Single & multi-monitor, mixed DPI (`GetDpiForWindow` / `MonitorInfo`) | `DisplayTopologyTracker` detects monitor changes live; physical unplug/replug requires live user verification. |
| **Accessibility** | Windows UI Automation (`uiautomation`), ephemeral `Windows.Media.Ocr` | Password fields unconditionally blocked; GPU/custom canvases fall back to OCR/vision coordinates. |
| **Packaging** | WiX v4/v5 (`packaging/chief.wxs`, `Version="4.0.0.0"`), AppxManifest, winget, portable SHA-256 manifest + rollback drill | Commercial Authenticode certificate signing is external to local builds. |

---

## 2. Model Provider & Vision Matrix

| Provider | Default Endpoint | Key Storage | Discovery / Health Check | Vision Handling |
|---|---|---|---|---|
| **DeepSeek (Default)** | `https://api.deepseek.com` | `SecretVault` (WinCred / DPAPI) or `DEEPSEEK_API_KEY` | Live `/models` discovery + `test_provider_connection()` | Capability-gated (`MODEL_CAPABILITIES`); blocks sending raw images to text-only models; falls back to vision model or OCR. |
| **Gemini** | Google Generative AI API | `SecretVault` / `GEMINI_API_KEY` | Live connectivity check | Native multimodal when vision-capable model selected. |
| **OpenAI / OpenAI-Compat** | `https://api.openai.com/v1` (or custom URL) | `SecretVault` / `OPENAI_API_KEY` | `/models` discovery supported | Vision gated per model capabilities. |
| **Anthropic** | Anthropic Messages API | `SecretVault` / `ANTHROPIC_API_KEY` | Health check supported | Vision supported on Claude multimodal models. |
| **Local (Ollama / LM Studio / vLLM)** | `http://127.0.0.1:*` | None required | Local endpoint probe | Available even when `local_only=True`. |
| **Fake Demo (`fake:demo`)** | In-process | None | Instant | Used strictly in offline tests/demos. |

---

## 3. Application & Workflow Adapter Matrix

| Adapter / Subsystem | Module | Status | Real-Device Verification |
|---|---|---|---|
| **File Explorer (find, rename, move, dupes, organize)** | `chief/adapters/windows_apps.py` | Shipped & unit-tested | Workspace-scoped; live Explorer UI navigation verified via UIA fallback. |
| **Documents (TXT/MD/CSV/TSV/DOCX/XLSX/PPTX/PDF + PNG charts)** | `chief/adapters/documents.py` | Shipped & unit-tested | Pure-Python OOXML/ZIP read & write + atomic versioned backup/restore. |
| **Coding Agent (repo map, diff edit, sandboxed runner, git push gate)** | `chief/adapters/coding.py` | Shipped & unit-tested | Blocks SHA-256 concurrent overwrite, `runas`, network by default, unapproved `git push`. |
| **Browser Automation (tabs, MFA pause, safe download/upload, HTML tables)** | `chief/browser_pw.py` | Shipped & unit-tested | Live DOM control requires optional `playwright` package; otherwise uses Chrome/Edge UIA. |
| **Windows Settings / VS Code / Terminal / Office catalogue** | `chief/adapters/windows_apps.py` | Shipped & unit-tested | Safe `ms-settings:` deep links; destructive terminal commands blocked. |
| **Research Agent (source scoring, contradictions, cited MD/DOCX/PPTX)** | `chief/adapters/research.py` | Shipped & unit-tested | Offline deterministic synthesis; live web fetch gated by `PolicyGate` + `local_only`. |
| **Scoped Memory (opt-in DPAPI, conflict check, key rotation, delete)** | `chief/memory_engine.py` | Shipped & unit-tested | Separated `profile`, `project`, and `task` scopes; DPAPI current-user encryption. |
| **Signed Connectors (Registry + Gmail draft-first + RO SQLite + stubs)** | `chief/connectors.py` | Shipped & unit-tested | GitHub/Drive/Calendar/M365 expose opt-in OAuth connection checks (`SecretVault`-backed). |
| **Persistent Scheduler & Folder Trigger** | `chief/scheduler_v5.py` | Shipped & unit-tested | JSON disk persistence, timezone-aware, missed-run skip, re-approval on scope/var change. |
| **Multi-Agent Supervisor + Independent Critic** | `chief/agents/supervisor.py` | Shipped & unit-tested | Per-specialist tool allowlist + filesystem/evidence critic verification. |
| **Glass Orb, Neon Context Menu, Settings Card & AI Pointer** | `chief/glass_*.py`, `chief/ai_pointer.py` | Shipped & preview-tested | Orb preview rendered (`glass_orb_preview.png`); live desktop Win32 overlay pump tested via unit suite. |
| **Multilingual Voice (`en`/`hi`/`te` detection, noise gate, latency tracker)** | `chief/voice.py` | Shipped & unit-tested | Validation samples + DSP noise gate tested offline; live mic/headset acoustics depend on user hardware. |

---

## 4. Known Unsupported / Refused Operations

- Bypassing CAPTCHAs, anti-bot gates, MFA prompts, or Windows UAC / SmartScreen dialogs.
- Reading, filling, clicking, or storing passwords, OTP codes, payment card fields, or browser credential vaults.
- Silent `background` clicks that steal foreground focus on Windows.
- Pushing Git commits, sending emails, or executing HIGH/CRITICAL actions without an unconsumed, parameter-bound `ApprovalRequest`.
