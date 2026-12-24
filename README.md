# Chief — Native Windows Voice & Screen Computer-Use Agent

Chief is a model-agnostic, privacy-first desktop voice and screen agent for Windows 10 22H2 / Windows 11 x64 (with a portable Python brain shared across platforms). It combines a compiled **native Windows WPF companion shell (`ChiefShell.exe`)** with **all Freefall v0.3.x capabilities**, a **4-pillar speed & accuracy engine**, **local voice**, **MCP + WebSocket brain interoperability**, and an optional **Tkinter 800×500 vector drawing/animation dev console**.

---

## Architecture Overview

```text
┌───────────────────────────────────────────────────────────────────────────┐
│ Native Windows WPF Shell (app_win/ -> ChiefShell.exe, PerMonitorV2, Tray) │
│  • Global Hotkeys: Ctrl+Shift+Space (Summon), Ctrl+Alt+Space (PTT), 2×Esc │
│  • Click-Through Planned-Action Overlay (WS_EX_TRANSPARENT + WDA_EXCLUDE) │
│  • Permissions & Key Vault Wizard  • Optional Tkinter Vector Dev Console  │
└───────────────────────────────┬───────────────────────────────────────────┘
                                │ CLI / Stdio / WebSocket (ws://127.0.0.1:8765)
┌───────────────────────────────▼───────────────────────────────────────────┐
│ Portable Python Brain (chief_app/ + src/freefall/)                        │
│  Pillar 1: Dual-Brain FastRouter (0-LLM) + FastDecider (yes/no)           │
│  Pillar 2: Streaming Line-by-Line Execution (NDJSON / incremental JSON)   │
│  Pillar 3: 20 Hz SettledScreenMonitor + 256×160 FrameGate + 45s Cache     │
│  Pillar 4: Per-Step verify_state() + 1 Adjusted Retry + Touch-to-Pause    │
│  Voice:    "Hey Chief" VAD Wake + PTT + Multilingual + Local-Only Lock    │
│  Interop:  MCP Server (stdio + Bearer HTTP), Headless Client, @chief_tool │
└───────────────────────────────────────────────────────────────────────────┘
```

---

## Installation & Quick Start

### Option A: PowerShell One-Line Installer (Windows 10/11 x64)
```powershell
irm https://raw.githubusercontent.com/dhanushmanjith6-droid/cheif-/main/packaging/install.ps1 | iex
```
*(Verifies `SHA256SUMS` before extracting; MSI and WinGet manifests live in `packaging/`.)*

### Option B: Run From Source
```powershell
# 1. Build native Windows WPF companion shell (requires .NET SDK 8/10)
dotnet build app_win\ChiefShell.csproj -c Release --configfile app_win\NuGet.Config

# 2. Launch native tray + companion HUD with zero terminal window
wscript.exe start_chief.vbs

# Or launch the Tkinter 800×500 vector drawing/animation dev console
.\chief.bat gui --dev-console
```

---

## Global Hotkeys & Operational Modes

| Shortcut | Action |
|---|---|
| `Ctrl + Shift + Space` | Summon / hide top-left native Companion HUD from any app |
| `Ctrl + Alt + Space` | Global Push-to-Talk voice command |
| `"Hey Chief"` / `"Chief"` | Hands-free VAD wake word (with live Floating Listening Preview HUD) |
| `Esc` twice (within 1s) | Emergency stop: aborts plan, interrupts TTS, and releases held inputs |
| Mouse slam to corner | Failsafe abort (`pyautogui.FAILSAFE`) |

| Mode | Behavior |
|---|---|
| **`dry-run`** *(default)* | Plans and draws glowing target annotations; injects **zero** OS input |
| **`guide`** | Explains steps and highlights controls without taking control |
| **`background`** | Executes approved actions while respecting safety gates |
| **`drive`** | Controls mouse & keyboard; pauses immediately if you move the physical pointer (`TouchInterruptGuard`) |

---

## Supported Providers & Decision Backends (Thin HTTP — Zero SDK Drift)

Keys are read at call time from **environment variables** or **Windows Credential Manager** (`CredReadW`, e.g. `Chief/OPENAI_API_KEY`) — **never** written to disk or logs.

| Provider Spec (`--provider`) | Credentials Source | Endpoint |
|---|---|---|
| `gemini:gemini-4-hydrogen`, `gemini:gemini-3.8-flash`, `gemini:gemini-3.6-flash` | `GEMINI_API_KEY` or Credential Manager | Google Gemini REST SSE |
| `openai:gpt-4.1-mini`, `openai:gpt-4o`, `openai:gpt-4.1` | `OPENAI_API_KEY` or Credential Manager | OpenAI `/v1/chat/completions` |
| `anthropic:claude-sonnet-4-5`, `anthropic:claude-haiku-4-5` | `ANTHROPIC_API_KEY` or Credential Manager | Anthropic `/v1/messages` |
| `openrouter:google/gemini-2.5-flash` | `OPENROUTER_API_KEY` or Credential Manager | OpenRouter `/api/v1` |
| `deepseek:deepseek-chat` | `DEEPSEEK_API_KEY` or Credential Manager | DeepSeek `/v1` |
| `ollama:qwen2.5vl` | None (local loopback) | `http://127.0.0.1:11434/v1` |
| `lmstudio:local-model` | None (local loopback) | `http://127.0.0.1:1234/v1` |
| `vllm:local-model` | None (local loopback) | `http://127.0.0.1:8000/v1` |
| `openai-compatible:<model>` | `CHIEF_COMPAT_API_KEY` (optional) | `CHIEF_COMPAT_URL` / `OPENAI_BASE_URL` |
| `chatgpt:codex` | Local `codex` CLI login | Local Codex CLI |
| `fake:demo` | None (offline deterministic) | Built-in CI / demo fixture |

**Decision backends (`--decider`):** `local` (default offline heuristics), `openai-decisions`, `gemini-decisions`, `structured:<vendor:model>`, `typesafe`, `nemotron`, `fake`.

---

## CLI, MCP Server, WebSocket Brain & Benchmarks

```powershell
# Check permissions, mic, capture, key vault, and optional live provider ping
.\chief.bat doctor --ping

# Offline smoke run (plans only, writes 6-clock run log)
.\chief.bat run --dry-run --provider fake:demo --decider local --text "scroll down"

# Print 6-clock timing table (See / Send / Think / Act / App / Check / Total)
.\chief.bat replay

# Measure screen capture FPS ceiling, 256×160 FrameGate diff speed & best model pick
.\chief.bat bench --frames 15

# Manage on-device local STT models (parakeet:v3, canary:180m-flash, whisper:small, whisper:turbo)
.\chief.bat speech-model list

# Start MCP server over stdio (for Claude Code, Cursor, Codex, Antigravity)
.\chief.bat mcp --mode dry-run

# Start WebSocket brain server & connect headless client
.\chief.bat serve --provider fake:demo --mode dry-run
.\chief.bat client --text "scroll down" --mode dry-run
```

---

## Security & Privacy Summary

See [SECURITY.md](SECURITY.md) for the full threat model:
- **Consent before Frame 1:** Explicit disclosure per recipient provider; re-asks if provider changes.
- **Password managers & `--exclude-app` masked black** before any model sees a frame.
- **Private One-App Mode (`--target-app`):** Blacks out everything outside one app and blocks out-of-bounds clicks.
- **Typed-text & secret redaction:** Typed characters never hit disk (`[typed N chars: ...]`), and logs/reports/opt-in telemetry (`enabled=False` by default) scrub secrets via `freefall.redact`.
- **Local-Only Voice Lock (`--local-voice`):** Restricts STT strictly to `127.0.0.1` / `::1` (no proxy, no redirects) or on-device speech.

---

## Custom Plugin API (`~/.chief/plugins/*.py`)

```python
from chief_app import chief_tool

@chief_tool("word_count", "Count words in text", risk="low")
def word_count(text: str = "") -> str:
    return f"{len(text.split())} words"
```
Every plugin tool is automatically exposed to `chief plugins` and `chief mcp`, and runs through Chief's mode & confirmation gate.

---

## Verification & Troubleshooting

- **Run the complete offline test matrix (unit + safety/privacy audit + FixtureApp E2E):**
  ```powershell
  $env:PYTHONPATH = "src;."
  .\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
  ```
- **Upstream Freefall sync check:** `python scripts/sync_upstream_freefall.py --check` (see [docs/UPSTREAM_SYNC.md](docs/UPSTREAM_SYNC.md)).
- **Troubleshooting:**
  - *503 / 429 from cloud model:* Chief retries and automatically fails over across configured providers/models; run `.\chief.bat doctor --ping` to verify reachability.
  - *No speech heard:* Check `.\chief.bat doctor` for detected `winmm` input devices and watch the top-left **Listening Preview HUD** bars move when speaking.
  - *Share diagnostic report safely:* Click **Copy Report** (all keys and typed values are automatically scrubbed).

## License
MIT — see [LICENSE](LICENSE).
