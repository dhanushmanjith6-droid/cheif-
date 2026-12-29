# Contributing to CHIEF

Thank you for helping make CHIEF faster, safer, and easier to audit.

## Development Setup (Windows 10/11 x64)

1. **Prerequisites:** Python 3.11+ (3.12 verified on Windows 11).
2. **Virtual environment & pinned extras:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -e ".[chief,dev]"
   ```
3. **Verify environment & security baseline:**
   ```powershell
   .\.venv\Scripts\python.exe chief.py doctor --provider fake:demo
   .\.venv\Scripts\python.exe chief.py bench --profile
   ```

## Running the Offline Verification Suite

All unit, integration, adversarial, and benchmark tests **must** run offline with zero real API keys and zero unintended OS input injection:

```powershell
$env:PYTHONPATH = ".;src"
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
```

## Architecture & Code Rules

- **Single authoritative action path:** Every action path (Glass Orb/Menu/HUD, Voice, CLI, MCP, WebSocket, and specialist agents) must pass through `SessionManager`, `PolicyGate` (`chief/policy.py`), and `InputBroker` (`chief/input_broker.py`).
- **No secrets on disk or in frontend JS:** API keys belong strictly in `SecretVault` (`chief/secret_vault.py`, Windows Credential Manager / DPAPI) or environment variables (`DEEPSEEK_API_KEY`, etc.). All logs and diagnostics pass through `redact_secrets()` and `freefall.typed_text`.
- **Provider integrations:** Add or update model adapters inside `chief/providers.py` using thin HTTP/SSE (`httpx` / `urllib`) with accurate `ModelCapabilities` declarations (`vision=False` on text-only models).
- **Zero unreviewed dependencies:** Prefer Python 3.12 stdlib and existing `.venv` packages.
- **Upstream Freefall sync:** Keep `src/freefall/` aligned via `python scripts/sync_upstream_freefall.py --check` (see `docs/UPSTREAM_SYNC.md`).
