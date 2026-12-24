# Chief Public Roadmap

## v0.3.x (Current — Freefall Product Parity)
- [x] Native Windows WPF companion shell (`ChiefShell.exe`, `PerMonitorV2` DPI, System Tray, click-through action overlay, Permissions Wizard, zero console window)
- [x] Tkinter 800×500 vector drawing & animation dev console (`chief gui --dev-console`)
- [x] All 10+ Freefall provider families via thin HTTP adapters (OpenAI, Anthropic, Gemini REST, OpenRouter, DeepSeek, Ollama, LM Studio, vLLM, OpenAI-compatible, ChatGPT Codex, `fake:demo`) + Windows Credential Manager support
- [x] Four speed & accuracy pillars: Dual-Brain `FastRouter`/`FastDecider`, line-by-line streaming execution, 20 Hz settled-wait + 45s vision cache, and per-step `verify_state` with 1 adjusted retry
- [x] Hands-free `"Hey Chief"` VAD wake word + global Push-to-Talk (`Ctrl+Alt+Space`) + on-device STT model manager + multilingual `stt_language` + strict loopback Local-Only Voice lock
- [x] MCP `stdio` / bearer-HTTP server (`chief mcp`), WebSocket brain (`chief serve`), headless client (`chief client`), 6-clock `chief replay` & `chief bench`, and `@chief_tool` plugin API
- [x] WiX MSI, MSIX manifest, Authenticode signing script, `SHA256SUMS`, PowerShell one-line installer, and WinGet manifest

## v0.4.0 (Planned)
- [ ] Full Windows UI Automation (`IUIAutomation`) element-ID `#N` table fusion in Background mode without moving cursor
- [ ] Native ONNX Runtime GPU/DirectML acceleration for `parakeet:v3` and `whisper:turbo` on Windows
- [ ] Built-in macro recorder ("Save repeated verified workflow as parameterized macro")
- [ ] Signed WinGet community repository submission & automated delta updates

## v0.5.0 (Planned)
- [ ] Cross-platform native companion shells on Linux (Wayland/GTK4) and macOS sharing `chief_app` + `src/freefall`
- [ ] Sandboxed multi-agent workflow recipes (`@chief_tool` marketplace packs)
