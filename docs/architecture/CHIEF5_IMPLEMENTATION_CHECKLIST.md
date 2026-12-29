# CHIEF 5.0 — 20-Phase Implementation Checklist & File Plan

Legend: `[x]` Implemented & covered by automated tests · `[~]` Automated/offline verified (optional live hardware/cert step noted)

**Generation:** `CHIEF_GENERATION = "5.0"` (`CHIEF_VERSION = "4.0.0"` preserved for WiX `MajorUpgrade` compatibility)  
**Test Suite:** `120` tests across `tests/test_chief_v2.py` + `tests/test_phase1_*.py` .. `tests/test_phase15_*.py`

---

## P0 — Reliability & Single-Authority Foundation

- [x] **Phase 1 — Baseline and repository audit**
  - Deliverables: `docs/architecture/PHASE1_BASELINE_AUDIT.md`, `docs/architecture/MODULE_OWNERSHIP_MAP.md`, `docs/architecture/CHIEF5_IMPLEMENTATION_CHECKLIST.md`.
- [x] **Phase 2 — Integration contracts & repo alignment**
  - Files: `chief/__init__.py` (`CHIEF_GENERATION = "5.0"`), `chief/contracts.py` (`SandboxQuota`, `CheckpointReview`, `AuditChainEntry`, `SpecialistOutcome`), `pyproject.toml`, `packaging/AppxManifest.xml`, `packaging/install.ps1`, `packaging/winget/Chief.Chief.yaml`, `CONTRIBUTING.md`, `SECURITY.md`.
- [x] **Phase 3 — Live perception**
  - Files: `chief/live_vision.py` (`ContinuousDesktopVideoStream`, `adapt_backpressure()`, `DisplayTopologyTracker`, `VisualTransition`, `explain_visual_transition()`), `chief/perception.py` (vectorized NumPy `compute_changed_regions`, `custom_mask_regions`, cold-frame UIA cache fix).
  - Tests: `test_phase2`, `test_phase12::test_01`. *(Physical monitor unplug/replug requires live user check.)*
- [x] **Phase 4 — Robust computer control**
  - Files: `chief/input_broker.py` (`FocusManager`, `FocusCheckResult`, `ClipboardAdapter`, `WindowLayoutAdapter.compute_snap_rect/snap_window`, real `pointer_*` events), `chief/ai_pointer.py` (`AIPointerController`, `Win32PointerOverlayWindow`).
  - Tests: `test_phase3`, `test_phase11`, `test_phase12::test_02`.

## P1 — Interactive Experience & Core Workflows

- [x] **Phase 5 — Real-time voice**
  - Files: `chief/voice.py` (`MULTILINGUAL_VALIDATION_SAMPLES`, `detect_spoken_language`, `adaptive_noise_gate`, `VoiceLatencyTracker`).
  - Tests: `test_phase5`, `test_phase12::test_03`. *(Room acoustics & Bluetooth mic checks remain live hardware tests.)*
- [x] **Phase 6 — Live HUD & glass shell**
  - Files: `chief/glass_orb.py` (sculpted 3D iridescent ribbon orb), `chief/glass_icons.py` (24 custom 3D glass SVG icons), `chief/glass_menu_html.py` (ARIA roles, `ArrowDown`/`ArrowUp` nav, `CAP`/`MIC`/`CLOUD`/`LOCAL` badges, Text Scale `100%/115%/130%`, `.high-contrast`), `chief/hud_html.py`, `chief/overlay.py` (`"highlight"` primitive + `explain_control_before_acting()`).
  - Tests: `test_phase6`, `test_phase11`, `test_phase12::test_04`.
- [x] **Phase 7 — Long-horizon autonomy**
  - Files: `chief/planner.py` (`replan_on_environment_change()`, `run_independent_readonly_batch()`), `chief/macros.py` (`review_checkpoint()`, strips stale `approval_id` on pending HIGH/CRITICAL/submit steps).
  - Tests: `test_phase4`, `test_phase7`, `test_phase12::test_05`, `test_phase12::test_06`.
- [x] **Phase 8 — Browser agent**
  - Files: `chief/browser_pw.py` (multi-tab `open_tab`/`switch_tab`/`close_tab`/`list_tabs`, `detect_auth_or_mfa_wall`, `save_download_safely`, `prepare_file_upload`, `extract_html_tables`, `paginate_and_collect`).
  - Tests: `test_phase7`, `test_phase12::test_07`, `test_phase12::test_08`. *(Live DOM requires optional `playwright` install.)*
- [x] **Phase 9 — Windows app adapters**
  - Files: `chief/adapters/__init__.py`, `chief/adapters/windows_apps.py` (`FileExplorerAdapter`, `BrowserAppAdapter`, `VSCodeAdapter`, `OfficeAppAdapter`, `TerminalAppAdapter`, `WindowsSettingsAppAdapter`, `diagnose_window_accessibility`).
  - Tests: `test_phase13::test_01`, `test_phase13::test_02`.
- [x] **Phase 10 — Document workflows**
  - Files: `chief/adapters/documents.py` (`detect_file_type`, `UnifiedFileService`, pure-Python DOCX/XLSX/PPTX/PDF read & write, `analyze_spreadsheet`, `generate_bar_chart_png`, `document_to_presentation`, `LocalSemanticIndex`).
  - Tests: `test_phase13::test_03`, `test_phase13::test_04`, `test_phase13::test_05`.
- [x] **Phase 11 — Coding agent**
  - Files: `chief/adapters/coding.py` (`map_repository`, `safe_edit_with_diff` with SHA-256 guard, `SandboxedCommandRunner`, `parse_test_failures`, `GitSafeWorkflow` approval-gated push, `review_code_security`).
  - Tests: `test_phase13::test_06`, `test_phase13::test_07`.

## P2 — Memory, Integrations & Multi-Agent Intelligence

- [x] **Phase 12 — Scoped DPAPI memory**
  - Files: `chief/memory_engine.py` (`MemoryRecord`, `ScopedMemoryEngine` — opt-in, DPAPI at rest, `profile`/`project`/`task` isolation, semantic search, `detect_conflicts`, `purge_expired`, `rotate_encryption`, `export_json`, `delete_and_verify`).
  - Tests: `test_phase13::test_08`.
- [x] **Phase 13 — Signed MCP/connectors & DeepSeek vault**
  - Files: `chief/connectors.py` (`ConnectorManifest`, HMAC sign/verify, `ConnectorRegistry`, `GmailConnector` draft-first, `SQLiteDatabaseConnector` RO mode, GitHub/Drive/Calendar/M365 connectors), `chief/secret_vault.py`, `chief/providers.py`, `chief/vision.py`.
  - Tests: `test_phase10`, `test_phase11`, `test_phase14::test_01`, `test_phase14::test_02`.
- [x] **Phase 14 — Research agent**
  - Files: `chief/adapters/research.py` (`ResearchSource`, `ResearchClaim`, `score_source_quality`, `detect_contradictions`, `build_research_brief`, `export_research_bundle` MD/DOCX/PPTX).
  - Tests: `test_phase14::test_03`.
- [x] **Phase 15 — Persistent scheduler & triggers**
  - Files: `chief/scheduler_v5.py` (`PersistentJob`, `PersistentWorkflowScheduler`, `FolderEventTrigger`).
  - Tests: `test_phase14::test_04`, `test_phase14::test_05`, `test_phase14::test_06`.
- [x] **Phase 16 — Multi-agent coordination**
  - Files: `chief/agents/__init__.py`, `chief/agents/supervisor.py` (`CapabilityRouter`, `SpecialistProfile`, `DEFAULT_SPECIALISTS`, `IndependentCriticVerifier`, `MultiAgentSupervisor`).
  - Tests: `test_phase14::test_07`, `test_phase14::test_08`.

## P3 — Hardening, Benchmarks & Release

- [x] **Phase 17 — Security hardening**
  - Files: `chief/security_v5.py` (`TamperEvidentAuditLog`, `LEAST_PRIVILEGE_PROFILES`, `NetworkAllowlistPolicy`, `sign_update_manifest`, `verify_signed_update_manifest`, `export_security_report`), `docs/security/THREAT_MODEL.md`.
  - Tests: `test_phase8`, `test_phase15::test_01`, `test_phase15::test_02`.
- [x] **Phase 18 — Performance, OSWorld benchmarks & recovery drills**
  - Files: `chief/evaluation/__init__.py`, `chief/evaluation/benchmarks.py` (`B01`–`B08`, `run_e2e_latency_benchmark`, `run_soak_and_recovery_drill`, `run_proof_point_demo`), `chief/cli.py` (`bench --osworld/--e2e/--soak`, `demo`).
  - Tests: `test_phase9`, `test_phase15::test_03`–`test_06`.
- [~] **Phase 19 — Release readiness & SBOM**
  - Files: `chief/evaluation/release_readiness.py` (`generate_cyclonedx_sbom`, `run_install_upgrade_rollback_uninstall_drill`), aligned `packaging/` manifests.
  - Tests: `test_phase15::test_07`. *(Production EV/OV Authenticode certificate signing remains external.)*
- [x] **Phase 20 — CHIEF 5.0 release documentation & acceptance gate**
  - Deliverables: `docs/benchmarks/COMPATIBILITY_MATRIX.md`, `docs/user-guides/CHIEF5_UPGRADE_GUIDE.md`, `docs/security/THREAT_MODEL.md`, updated `README.md`, `ROADMAP.md`, `docs/ARCHITECTURE_CHIEF4.md`, and `tests/test_phase15_security_benchmarks_release_v5.py`.
