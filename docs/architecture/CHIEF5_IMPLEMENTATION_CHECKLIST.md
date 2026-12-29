# CHIEF 5.0 — 20-Phase Implementation Checklist & File Plan

Legend: `[x]` Implemented & covered by automated/live tests · `[~]` Automated/offline verified (external signing or clean-VM step noted)

**Generation:** `CHIEF_GENERATION = "5.0"` (`CHIEF_VERSION = "4.0.0"` preserved for WiX `MajorUpgrade` compatibility)  
**Verified Test Suite:** **`148` total tests** (`144/144` automated across `21` modules + `4/4` live Windows 11 Word/Excel/PowerPoint COM tests in `test_phase18`)

---

## P0 — Reliability & Single-Authority Foundation

- [x] **Phase 1 — Baseline and repository audit**
  - Deliverables: `docs/architecture/PHASE1_BASELINE_AUDIT.md` (with 6-column Section-13 Feature Matrix), `docs/architecture/MODULE_OWNERSHIP_MAP.md` (AST function-level map across `70` `chief/` + `108` `src/freefall/` files), `docs/architecture/CHIEF5_IMPLEMENTATION_CHECKLIST.md`.
- [x] **Phase 2 — Integration contracts & repo alignment**
  - Files: `chief/__init__.py` (`CHIEF_GENERATION = "5.0"`), `chief/contracts.py` (`SandboxQuota`, `CheckpointReview`, `AuditChainEntry`, `SpecialistOutcome`, `ShadowPlanPreview`, `ManagedTask`, `QualityInspectionReport`), `pyproject.toml` (Windows-first description + pinned `browser = ["playwright==1.66.1"]`), `packaging/`, `CONTRIBUTING.md`, `SECURITY.md`.
- [x] **Phase 3 — Live perception**
  - Files: `chief/live_vision.py` (`ContinuousDesktopVideoStream`, `TemporalScreenTracker`, `adapt_backpressure()`, `DisplayTopologyTracker`, `VisualTransition`, `explain_visual_transition()`), `chief/perception.py` (vectorized NumPy `compute_changed_regions`, `custom_mask_regions`, cold-frame UIA cache fix).
  - Tests: `test_phase2`, `test_phase12`, `test_phase17`, `test_phase21`.
- [x] **Phase 4 — Robust computer control**
  - Files: `chief/input_broker.py` (`FocusManager`, `FocusCheckResult`, `ClipboardAdapter`, `WindowLayoutAdapter`, real `pointer_*` events), `chief/ai_pointer.py` (`AIPointerController`, `Win32PointerOverlayWindow`), `chief/multitask.py` (5-lane scheduler + single foreground desktop owner).
  - Tests: `test_phase3`, `test_phase11`, `test_phase12`, `test_phase17`, `test_phase21`.

## P1 — Interactive Experience & Core Workflows

- [x] **Phase 5 — Real-time voice**
  - Files: `chief/voice.py` (`MULTILINGUAL_VALIDATION_SAMPLES`, `detect_spoken_language` `en`/`hi`/`te`, `adaptive_noise_gate`, `VoiceLatencyTracker`, `_playback_lock`, Edge-TTS retry/timeout, gender-matched SAPI fallback, PCM→MCI/SAPI anti-bleed), `chief/live_bridge.py`, `chief/meeting.py`.
  - Tests: `test_chief_v2`, `test_phase5`, `test_phase12`, `test_phase17`, `test_phase20::test_07`, `test_phase21`.
- [x] **Phase 6 — Live HUD & Selen Cosmic Glass shell**
  - Files: `chief/theme.py` (`selen-glass` palette `#0f1d36`/`#65b2e3`/`#79bfed`/`#7c87dc`), `chief/glass_orb.py` (Selen segmented 3D glass orb), `chief/glass_icons.py` (30 custom 3D glass SVG icons), `chief/glass_menu_html.py`, `chief/hud_html.py` (ARIA roles, `prefers-reduced-motion`, Selen chamfered top bar & bottom dock waveform), `chief/overlay.py` (`do_it_for_me` / `teach_me` / `watch_with_me`), `chief/desktop.py` (orb-only default launch, `_QuietThreadingHTTPServer`, `use_last_error=True` single-instance mutex).
  - Tests: `test_phase6`, `test_phase11`, `test_phase12`, `test_phase20`, `test_phase21`.
- [x] **Phase 7 — Long-horizon autonomy & multitasking**
  - Files: `chief/planner.py` (`replan_on_environment_change()`, `preview_shadow_plan()`, `run_independent_readonly_batch()`), `chief/macros.py` (`review_checkpoint()`), `chief/multitask.py` (5 execution lanes, resource lock engine, 8 conflict checks, 9 HUD filters).
  - Tests: `test_phase4`, `test_phase7`, `test_phase12`, `test_phase16`, `test_phase17`, `test_phase21`.
- [x] **Phase 8 — Browser agent**
  - Files: `chief/browser_pw.py` (multi-tab, `detect_auth_or_mfa_wall`, `save_download_safely`, `prepare_file_upload`, `extract_html_tables`, `paginate_and_collect`). `playwright==1.66.1` + Chromium installed and smoke-tested live.
  - Tests: `test_phase7`, `test_phase12`, `test_phase21`.
- [x] **Phase 9 — Windows app adapters & Digital Twin**
  - Files: `chief/adapters/windows_apps.py` (`FileExplorerAdapter`, `BrowserAppAdapter`, `VSCodeAdapter`, `OfficeAppAdapter`, `TerminalAppAdapter`, `WindowsSettingsAppAdapter`, `diagnose_window_accessibility`), `chief/digital_twin.py` (`ComputerDigitalTwin`, `WindowsSystemController`).
  - Tests: `test_phase13`, `test_phase16`, `test_phase21`.
- [x] **Phase 10 — Document workflows & Live Microsoft Office COM**
  - Files: `chief/adapters/documents.py` (pure-Python DOCX/XLSX/PPTX/PDF + PNG charts + atomic backup/restore), `chief/office/` (`com_worker.py`, `office_manager.py`, `powerpoint.py`, `excel.py`, `word.py`, `office_verifier.py` `IndependentQualityInspector`, `export_manager.py`), 0 ms Office routing in `chief/router.py` + `chief/executor.py`.
  - Tests: `test_phase13`, `test_phase18` (**4/4 live Windows 11 Word/Excel/PowerPoint COM PASS**), `test_phase20`, `test_phase21`.
- [x] **Phase 11 — Coding agent**
  - Files: `chief/adapters/coding.py` (`map_repository`, `safe_edit_with_diff` with SHA-256 guard, `SandboxedCommandRunner`, `parse_test_failures`, `GitSafeWorkflow`, `review_code_security`).
  - Tests: `test_phase13`, `test_phase21`.

## P2 — Memory, Integrations & Multi-Agent Intelligence

- [x] **Phase 12 — Scoped DPAPI memory, Search & Undo**
  - Files: `chief/memory_engine.py`, `chief/universal_search.py`, `chief/undo_center.py`, `chief/smart_clipboard.py`, `chief/everyday.py`.
  - Tests: `test_phase13`, `test_phase17`, `test_phase19`.
- [x] **Phase 13 — Signed MCP/connectors & DeepSeek V4 vault**
  - Files: `chief/connectors.py`, `chief/secret_vault.py` (WinCred + legacy cleanup + DPAPI + input sanitization), `chief/providers.py` (DeepSeek V4 `deepseek-flash` / `deepseek-v4-pro` + legacy `deepseek-chat` / `deepseek-reasoner`, 401/402 vendor-skip failover, vision guard).
  - Tests: `test_phase10`, `test_phase11`, `test_phase14`, `test_phase20`.
- [x] **Phase 14 — Research agent**
  - Files: `chief/adapters/research.py` (`ResearchSource`, `ResearchClaim`, `score_source_quality`, `detect_contradictions`, `build_research_brief`, `export_research_bundle` MD/DOCX/PPTX).
  - Tests: `test_phase14`, `B01`.
- [x] **Phase 15 — Persistent scheduler, visual workflows & proactive triggers**
  - Files: `chief/scheduler_v5.py`, `chief/skydive_extensions.py` (boot-wired `WorkflowScheduler.start_loop()`), `chief/workflow_builder.py`, `chief/proactive.py`.
  - Tests: `test_phase14`, `test_phase17`, `test_phase19`, `test_phase21`.
- [x] **Phase 16 — Multi-agent coordination**
  - Files: `chief/agents/supervisor.py` (9 specialists, `CapabilityRouter`, `IndependentCriticVerifier`, `MultiAgentSupervisor`; only `desktop_control` has click/type).
  - Tests: `test_phase14`, `test_phase19`.

## P3 — Hardening, Benchmarks & Release

- [x] **Phase 17 — Security hardening & Companion**
  - Files: `chief/security_v5.py` (`TamperEvidentAuditLog`, `LEAST_PRIVILEGE_PROFILES`, `NetworkAllowlistPolicy`, signed update verifier, `export_security_report`), `chief/companion.py`, `docs/security/THREAT_MODEL.md`.
  - Tests: `test_phase8`, `test_phase15`, `test_phase19`, `test_phase21`.
- [x] **Phase 18 — Performance, OSWorld benchmarks, Observability & Recovery drills**
  - Files: `chief/evaluation/benchmarks.py` (`B01`–`B08`, `run_e2e_latency_benchmark`, `run_soak_and_recovery_drill`, `run_proof_point_demo`), `chief/observability.py`, `chief/cli.py`.
  - Tests: `test_phase9`, `test_phase15`, `test_phase19`, `test_phase21`.
- [~] **Phase 19 — Release readiness & CycloneDX 1.5 SBOM**
  - Files: `chief/evaluation/release_readiness.py`, `docs/benchmarks/chief5_sbom.cdx.json` (`75` components), aligned `packaging/` manifests.
  - Tests: `test_phase15`, `test_phase21`. *(Commercial EV/OV Authenticode certificate signing & clean-VM MSI drill remain external.)*
- [x] **Phase 20 — CHIEF 5.0 release documentation & acceptance gate**
  - Deliverables: `docs/benchmarks/VERIFIED_BENCHMARK_REPORT.md`, `docs/benchmarks/COMPATIBILITY_MATRIX.md`, `docs/user-guides/CHIEF5_UPGRADE_GUIDE.md`, `docs/security/THREAT_MODEL.md`, `README.md`, `tests/test_phase21_roadmap_acceptance_matrix.py`.
