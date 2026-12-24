# Chief 2-Minute Demo Walkthrough (`docs/DEMO_GUIDE.md`)

Use these reproducible commands for live demos or recording demo videos.

## 1. Zero-Key Offline Smoke Demo (`fake:demo`)
```powershell
.\chief.bat doctor --provider fake:demo
.\chief.bat run --dry-run --provider fake:demo --decider local --text "scroll down"
.\chief.bat replay
```

## 2. Native Windows Companion Shell (`ChiefShell.exe`)
1. Double-click `start_chief.vbs` (or run `.\chief.bat gui`).
2. Press **`Ctrl + Shift + Space`** from any app to summon/hide the top-left native WPF HUD.
3. Press **`Ctrl + Alt + Space`** for Push-to-Talk, or say **"Hey Chief, play music"** hands-free.
4. Notice the glowing amber target ring drawn by the click-through overlay in `dry-run` / `guide` mode.
5. Click **Readiness** to open the Permissions & Key Vault Wizard, or **6-Clock Replay** to view step timings.

## 3. Connect Claude Code / Cursor / Antigravity over MCP
Add Chief to your MCP config:
```json
{
  "mcpServers": {
    "chief": {
      "command": "C:\\Users\\VICTUS\\.gemini\\antigravity\\scratch\\Chief\\chief.bat",
      "args": ["mcp", "--mode", "dry-run"]
    }
  }
}
```

## 4. Benchmark Capture & FrameGate Speed
```powershell
.\chief.bat bench --frames 15
```
