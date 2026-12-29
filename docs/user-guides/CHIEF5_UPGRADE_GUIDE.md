# CHIEF 4.0 -> CHIEF 5.0 Upgrade & Operator Guide

This guide covers upgrading an existing CHIEF 4.0 installation to the CHIEF 5.0 feature generation (`CHIEF_VERSION = "4.0.0"`, `CHIEF_GENERATION = "5.0"`), configuring DeepSeek securely, and running verification commands.

> **Compatibility Guarantee:** Package/manifest versions remain `4.0.0` (`Version="4.0.0.0"` in `packaging/chief.wxs`) to preserve clean WiX upgrade compatibility with existing CHIEF 4.0 installs. Existing `HUD_HTML`, CLI flags, and hotkeys remain supported.

---

## 1. What's New in CHIEF 5.0

- **Futuristic Glass UI Shell:** Sculpted 3D iridescent twisted liquid-ribbon glass orb (`iridescent-glass` default), 24 custom 3D glass SVG icons, Neon Glass Context Menu with `type a command or search` bar, ARIA/keyboard arrow navigation, Privacy State badges (`CAP`/`MIC`/`CLOUD`/`LOCAL`), and Deep-Violet Frosted Settings Card with Dark/Light Mode, Text Scale (`100%`/`115%`/`130%`), and High-Contrast mode.
- **Synchronized AI Arrow Pointer:** Driven by real `InputBroker` `pointer_*` events with motion trail, target highlight box, click ripple, typing/dragging/approval badges, Win32 overlay pump (`Win32PointerOverlayWindow`), and `restore_normal_cursor()`.
- **DeepSeek-First Provider Layer & `SecretVault`:** Windows Credential Manager (`CredWriteW`) + DPAPI fallback (`secrets.dpapi`), masked UI API key management, live `/models` discovery, `test_provider_connection()`, `replace_key_verified()`, and strict capability gating preventing images from reaching text-only models.
- **Full 20-Phase Agent Stack:**
  - Vectorized NumPy `compute_changed_regions`, `DisplayTopologyTracker`, `adapt_backpressure()`, `explain_visual_transition()`.
  - `FocusManager`, `ClipboardAdapter`, window snapping, `detect_spoken_language()` (`en`/`hi`/`te`), `adaptive_noise_gate()`, `VoiceLatencyTracker`.
  - Dynamic replanning (`replan_on_environment_change`), read-only parallel batches, checkpoint review with stale `approval_id` stripping.
  - Multi-tab browser control, MFA wall pause, safe downloads/uploads, HTML table extraction, pagination.
  - Native adapters (`FileExplorerAdapter`, `UnifiedFileService`, pure-Python DOCX/XLSX/PPTX/PDF + PNG charts, `LocalSemanticIndex`, `map_repository`, `safe_edit_with_diff`, `SandboxedCommandRunner`, `GitSafeWorkflow`).
  - `ScopedMemoryEngine`, HMAC-signed `ConnectorRegistry`, `research` brief/bundle exporter, `PersistentWorkflowScheduler` + `FolderEventTrigger`, `MultiAgentSupervisor` + `IndependentCriticVerifier`.
  - `TamperEvidentAuditLog`, `LEAST_PRIVILEGE_PROFILES`, `NetworkAllowlistPolicy`, signed update verifier, OSWorld-style 8-task benchmarks (`B01`–`B08`), E2E latency profiler, soak/recovery drill, CycloneDX 1.5 SBOM, and install/upgrade/rollback/uninstall drill.

---

## 2. Upgrading From CHIEF 4.0

1. **Close any running CHIEF instance** (Tray -> Exit or `2×Esc`).
2. **Pull or copy the updated repository** into your CHIEF folder. No new mandatory external Python packages are required.
3. **Configure your API key securely** (never put real keys in `.env.example` or Git):
   - Launch CHIEF, open **Settings -> API Settings**, select **DeepSeek**, paste a freshly generated API key, click **Save API Key**, then click **Test Connection**.
   - Alternatively, set the environment variable before launch:
     ```powershell
     $env:DEEPSEEK_API_KEY = "<your_deepseek_api_key>"
     ```
   - *(If an old key was ever pasted into chat or logs, revoke it in the provider console and generate a new one.)*
4. **Optional `.env.example` check:** Confirm `.env.example` contains only placeholder text (`DEEPSEEK_API_KEY=your_deepseek_api_key_here`).

---

## 3. Verification & Benchmark Commands

Run these from the project root in PowerShell:

```powershell
# Launch the floating Glass Orb + HUD
.\.venv\Scripts\python.exe chief.py

# Run full automated unit & integration tests (120 tests)
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v

# Run OSWorld-style 8-task benchmark suite (B01-B08)
.\.venv\Scripts\python.exe chief.py bench --osworld

# Run E2E latency + emergency-stop under CPU load benchmark
.\.venv\Scripts\python.exe chief.py bench --e2e

# Run crash-recovery soak drill (0 duplicate non-idempotent executions)
.\.venv\Scripts\python.exe chief.py bench --soak

# Run repeatable proof-point demo (observe -> act -> verify -> change -> stop)
.\.venv\Scripts\python.exe chief.py demo

# Run stage latency profiler & diagnostics bundle
.\.venv\Scripts\python.exe chief.py bench --profile
.\.venv\Scripts\python.exe chief.py doctor --bundle diag.json
```

---

## 4. Rollback Guidance

- Portable distributions ship a SHA-256 `manifest.json`; `run_install_upgrade_rollback_uninstall_drill()` verifies backup restoration and hash parity.
- For MSI/WiX installs, uninstalling or rolling back uses standard Windows transactional `MajorUpgrade` without deleting user-approved `SecretVault` credentials or DPAPI memory unless explicitly removed.
- To reset only UI layout/theme settings without touching secrets, delete the UI preference JSON inside `%USERPROFILE%\.chief\` (never share DPAPI files or credential entries).
