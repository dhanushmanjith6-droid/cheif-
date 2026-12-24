# Upstream Freefall Sync Strategy (`docs/UPSTREAM_SYNC.md`)

Chief layers its Windows-first desktop shell (`app_win/`), 4-pillar execution engine (`chief_app/`), and vector dev console (`chief.py`) cleanly **on top of** `src/freefall/` (`walidboulanouar/freefall`) without modifying `src/freefall/` internals.

## Why This Matters
Copying `src/freefall/` and editing it ad-hoc causes silent upstream drift. Instead:
1. **Zero local patches in `src/freefall/`:** All Chief extensions live inside `chief_app/`, `app_win/`, and `chief.py`.
2. **Tracked upstream manifest (`scripts/sync_upstream_freefall.py`):** Computes a deterministic SHA-256 tree manifest of `src/freefall/` so CI can detect unintended edits (`--check`) or sync cleanly from an upstream Freefall checkout/archive (`--from-dir <path>`).
3. **Package-ready layout:** `pyproject.toml` exposes both `freefall = "freefall.cli:main"` and `chief = "chief_app.cli:main"`.

## Commands

Verify `src/freefall/` integrity and list file count / tree digest:
```powershell
python scripts/sync_upstream_freefall.py --check
```

Sync `src/freefall/` from a clean upstream `walidboulanouar/freefall` clone:
```powershell
python scripts/sync_upstream_freefall.py --from-dir C:\path\to\upstream-freefall\src\freefall
```
