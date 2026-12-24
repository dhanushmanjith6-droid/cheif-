# Contributing to Chief

Thank you for helping make Chief faster, safer, and easier to audit!

## Development Setup (Windows 10/11 x64)

1. **Prerequisites:** Python 3.11+ (3.12 recommended) and `.NET SDK 8.0+` / `10.0` (for the native WPF shell `app_win/ChiefShell.csproj`).
2. **Virtual environment:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install pillow pyautogui pyperclip websockets google-genai
   ```
3. **Build the native Windows WPF shell:**
   ```powershell
   dotnet build app_win\ChiefShell.csproj -c Release --configfile app_win\NuGet.Config
   ```

## Running the Offline Verification Suite

All unit, safety/privacy matrix, and `FixtureApp` E2E tests **must** run 100% offline with zero network calls, zero API keys, and zero real OS input injection:

```powershell
$env:PYTHONPATH = "src;."
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
```

## Code Rules

- **Safety gate invariant:** Every action path (GUI, CLI, voice instant commands, MCP tools, WebSocket brain, and custom `@chief_tool` plugins) **must** pass through Chief's safety gate and active mode.
- **No secrets on disk:** Never write API keys or raw typed text to files or logs. Always pass log/report strings through `freefall.redact.redact` and `freefall.typed_text.scrub`.
- **Thin HTTP over vendor SDKs:** Add or update provider integrations in `chief_app/providers_catalog.py` using stdlib HTTP / SSE rather than adding heavy vendor SDK dependencies.
- **Upstream Freefall sync:** Keep `src/freefall/` aligned with upstream tags using `python scripts/sync_upstream_freefall.py --check` (see `docs/UPSTREAM_SYNC.md`).
