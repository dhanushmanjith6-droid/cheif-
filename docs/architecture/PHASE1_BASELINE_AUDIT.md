# CHIEF 5.0 — Phase 1 Baseline & Repository Audit

**Audit Date:** 2026-12-29  
**Repository:** `C:\Users\VICTUS\.gemini\antigravity\scratch\Chief` (`https://github.com/dhanushmanjith6-droid/cheif-.git`)  
**Scope:** Complete structural AST scan of all `35` `chief/` modules, `13` `src/freefall/` subpackages (`108` files), `12` test files (`88` unit/integration tests), documentation, packaging manifests, CI workflows, and baseline runtime metrics.

---

## 1. Verified Baseline Environment & Metrics

| Metric | Measured Value |
|---|---|
| Operating System | `Windows-11-10.0.26300-SP0` |
| Python Runtime | `3.12.15 (MSC v.1944 64-bit AMD64)` |
| Installed `.venv` Packages | `72` packages (`pip` module absent in `.venv`; verified via `importlib.metadata`) |
| Cold Import (`chief`, `cli`, `executor`, `desktop`) | `4684.6 ms` |
| Idle Process RSS | `45.5 MB` |
| Compile Check (`compileall -q`) | Exit `0` |
| Baseline Unit & Integration Suite | `88/88` passing (`test_chief_v2.py` + `test_phase1`..`test_phase11`) |
| Static Security Audit (`audit_chief.py`) | `181` files scanned, `BINARIES: []`, `SECRETS: []` |

### Key Module Import Latencies (Baseline)
- `chief.voice`: `608.6 ms`
- `chief.desktop`: `475.5 ms`
- `chief.perception`: `371.1 ms`
- `chief.contracts`: `217.9 ms`
- `chief.session`: `163.2 ms`
- `chief.planner`: `109.4 ms`
- `chief.tools`: `58.5 ms`
- `chief.executor`: `57.4 ms`
- `chief.policy`: `18.0 ms`
- `chief.verifier`: `16.2 ms`
- `chief.overlay`: `11.4 ms`
- `chief.macros`: `10.9 ms`
- `chief.input_broker`: `7.9 ms`

### Baseline Stage Latency Profiler (`chief bench --profile --frames 6`)
| Stage | p50 (ms) | p95 (ms) | Budget p95 (ms) | Status |
|---|---:|---:|---:|---|
| `stop_abort` | `0.312` | `0.333` | `50.0` | PASS |
| `event_bus` | `0.004` | `0.005` | `5.0` | PASS |
| `policy_gate` | `0.041` | `0.054` | `10.0` | PASS |
| `fast_router` | `0.500` | `0.981` | `10.0` | PASS |
| `frame_diff` | `13.374` | `14.732` | `25.0` | PASS |
| `perception_cached` | `1.180` | `1.490` | `15.0` | PASS |
| `verify_postcondition` | `0.027` | `0.029` | `25.0` | PASS |

---

## 2. Feature Reality Matrix (Roadmap Areas A–P)

| Area | Documented | Code Present | Unit-Tested | Real-App E2E Verified | Status | Key Gap / Limitation |
|---|---|---|---|---|---|---|
| A. Live screen perception | Yes | `perception.py`, `live_vision.py`, `uia_adapter.py` | Yes | Partial | **Partial** | Continuous `ContinuousDesktopVideoStream` built; needs multi-DPI/remote-desktop/display-reconnect benchmarks & live multimodal frame-sequence reasoning |
| B. Computer control & interaction | Yes | `input_broker.py`, `verifier.py`, `ai_pointer.py` | Yes | Partial | **Partial** | Legacy `executor.py` / `pc_tools.py` helpers still contain direct OS calls outside `InputBroker`; drag/drop & selection need real-app tests |
| C. Real-time voice & conversation | Yes | `voice.py` (`1773L`) | Yes | Partial | **Partial** | Offline Whisper + anti-echo barge-in present; needs streaming ASR latency benchmark, Telugu/Hindi/English evaluation datasets & AEC |
| D. Visual HUD & live guidance | Yes | `glass_orb.py`, `glass_icons.py`, `glass_menu_html.py`, `hud_html.py`, `overlay.py` | Yes | Manual pending | **Implemented (UI)** | Glass orb, neon menu, deep-violet settings & click-through overlay engine built; live Win32 per-frame pointer overlay pump & WCAG screen-reader pass remain |
| E. Autonomous planning & execution | Yes | `planner.py`, `tools.py`, `macros.py` | Yes | Partial | **Partial** | DAG + 1 retry + checkpoint resume built; needs dynamic environment-change replanning & multi-agent sub-task decomposition |
| F. Browser & web agent | Yes | `browser_pw.py` | Mocked driver | No | **Partial** | Optional `playwright` not installed in `.venv`; needs multi-tab orchestration, downloads/uploads, file chooser, MFA handoff, shadow DOM/iframes |
| G. Windows app & OS workflows | Yes | `executor.py`, `pc_tools.py`, `input_broker.py` | Mocked/unit | Partial | **Partial** | Tested adapter catalogue for Office, VS Code, Terminal & virtual desktops still missing; UIPI blocks elevated windows cleanly |
| H. Files, docs & knowledge work | Yes | `input_broker.py`, `skydive_extensions.py` | Yes (`.txt`/`.csv`/`.tsv`) | No | **Partial** | Needs PDF, DOCX, XLSX, PPTX parsing/generation, atomic backup/versioning, overwrite previews & local semantic search |
| I. Software engineering / coding agent | No | Not present | No | No | **Missing** | Needs repo map, diff-based edits, sandboxed terminal runner, test-driven debug loop & approval-gated Git workflow |
| J. Memory, prefs & history | Yes | `skydive_extensions.py`, `storage.py`, `pc_tools.py` | Yes | Partial | **Partial** | `ApprovedPreferenceStore` (DPAPI) + `MemoryStore` duplicate memory storage; needs semantic provenance, key rotation & export/delete verification |
| K. Tools, MCP & integrations | Yes | `tools.py`, `server.py` | Yes | Partial | **Partial** | Needs signed/allowlisted connector manifests, OAuth connectors (Gmail/Calendar/Drive/GitHub/M365) & per-connector rate limits |
| L. Research & data analysis | Yes | `browser_pw.py` | Mocked driver | No | **Partial** | Needs source ranking, contradiction detection, CSV/XLSX stats/charts & bibliography exports |
| M. Scheduling & background tasks | Yes | `skydive_extensions.py` | Unit | No | **Partial** | `WorkflowScheduler` is in-memory; needs persistence, timezone rules, event triggers, missed-run policy & approval refresh |
| N. Multi-agent & model routing | Yes | `providers.py`, `router.py` | Yes | Partial | **Partial** | DeepSeek default + capability registry + vision guard built; needs supervisor/specialist/critic multi-agent coordination |
| O. Security, privacy & user control | Yes | `policy.py`, `safety_hardening.py`, `secret_vault.py`, `session.py` | Yes | Partial | **Partial** | Needs tamper-evident audit hash chain, least-privilege profiles, command/network sandbox quotas & unified bypass closure |
| P. Reliability, perf & release | Yes | `profiler.py`, `packaging/` | Yes (staging) | No | **Partial** | Clean-machine MSI install/uninstall, Authenticode signing, SBOM & long soak tests not yet run |

---

## 3. Documented Discrepancies & Drift Found

1. **Packaging & Metadata Version Drift:**
   - `chief/__init__.py` reports `CHIEF_VERSION = "4.0.0"` and `packaging/chief.wxs` sets `Version="4.0.0.0"`.
   - `pyproject.toml` still declares `name = "freefall"`, `version = "0.3.0"`, and macOS-first description, with unpinned `pyautogui` / `pyperclip` in `[project.optional-dependencies].chief`.
   - `packaging/AppxManifest.xml`, `packaging/install.ps1`, and `packaging/winget/Chief.Chief.yaml` still reference `0.3.0` and a nonexistent `ChiefShell.exe`.
   - `pyproject.toml` `[tool.coverage.run]` measures `source = ["freefall"]` instead of `chief`.
2. **Stale Contributor & Security Docs:**
   - `CONTRIBUTING.md` still instructs editing `chief_app/providers_catalog.py` (deleted in v2 rewrite) and building `app_win\ChiefShell.csproj` (absent).
   - `SECURITY.md` states default mode is `dry-run` while `chief/desktop.py` defaults GUI mode to `"drive"`.
3. **Installed Dependency Drift:**
   - `.venv` has `pillow==11.3.0` and `websockets==17.4` vs `pyproject.toml` pinning `pillow==13.0.0` and `websockets==15.0.1`, plus `google-genai==3.12.0` installed though `chief/providers.py` uses thin HTTP/SSE.
   - `pip` is missing inside `.venv`, and `playwright` is not installed (optional).
4. **Architectural Bypass Surfaces Identified (to close in Phases 2 & 4):**
   - `chief/executor.py` (`2778L`): legacy helpers (`paste_image_into_paint3d`, `_open_url_in_chrome_or_browser`, `launch_app_detailed`) contain direct `pyautogui` / `subprocess` / `ctypes` calls outside `InputBroker`.
   - `chief/pc_tools.py` (`1075L`): direct `os.startfile`, `subprocess.Popen`, and a legacy plaintext `MemoryStore` alongside `ApprovedPreferenceStore`.
   - `chief/ui.py` (`961L`): legacy Tkinter fallback directly invokes input/storage paths instead of sharing `ChiefDesktopApp` controller contracts.
