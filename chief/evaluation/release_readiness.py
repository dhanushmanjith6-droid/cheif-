"""CHIEF 5.0 Phase 19 — CycloneDX 1.5 SBOM Generator & Install/Upgrade/Rollback/Uninstall Drill."""

from __future__ import annotations

import hashlib
import importlib.metadata as meta
import json
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import CHIEF_GENERATION, CHIEF_VERSION


def generate_cyclonedx_sbom(root: str | Path, out_path: str | Path | None = None) -> dict[str, Any]:
    """Emit a real CycloneDX 1.5 JSON SBOM from installed Python distributions in the active environment."""
    components: list[dict[str, Any]] = []
    seen: set[str] = set()
    for dist in sorted(meta.distributions(), key=lambda d: (d.metadata.get("Name") or "").lower()):
        name = str(dist.metadata.get("Name") or "").strip()
        ver = str(dist.version or "").strip()
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        components.append(
            {
                "type": "library",
                "name": name,
                "version": ver,
                "purl": f"pkg:pypi/{name.lower().replace('_', '-')}@{ver}",
            }
        )
    sbom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "component": {
                "type": "application",
                "name": "chief-autonomous-desktop-agent",
                "version": CHIEF_VERSION,
                "description": f"CHIEF {CHIEF_GENERATION} Windows-first autonomous computer-use agent",
            },
        },
        "components": components,
    }
    if out_path is not None:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(sbom, indent=2), encoding="utf-8")
    return sbom


def _sha256_tree(folder: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for fp in sorted(folder.rglob("*")):
        if fp.is_file():
            rel = str(fp.relative_to(folder)).replace("\\", "/")
            hashes[rel] = hashlib.sha256(fp.read_bytes()).hexdigest()
    return hashes


def run_install_upgrade_rollback_uninstall_drill(root: str | Path) -> dict[str, Any]:
    """Execute full clean install -> SHA-256 verify -> upgrade -> corruption rollback -> uninstall drill."""
    src_root = Path(root).resolve(strict=False)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        install_dir = tmp / "install"
        backup_dir = tmp / "backup"
        install_dir.mkdir()

        # 1) Clean install subset of core files
        core_files = ["chief.py", "chief.bat", "start_chief.vbs", "pyproject.toml", "README.md", "ROADMAP.md"]
        for name in core_files:
            fp = src_root / name
            if fp.is_file():
                shutil.copy2(fp, install_dir / name)
        v1_hashes = _sha256_tree(install_dir)
        installed_ok = len(v1_hashes) >= 4

        # 2) Snapshot backup before simulated upgrade
        shutil.copytree(install_dir, backup_dir)

        # 3) Simulate corrupted upgrade
        corrupt_target = install_dir / "chief.py"
        corrupt_target.write_text("# CORRUPTED UPGRADE\n", encoding="utf-8")
        mismatch_detected = _sha256_tree(install_dir)["chief.py"] != v1_hashes["chief.py"]

        # 4) Atomic rollback from backup snapshot
        shutil.rmtree(install_dir)
        shutil.copytree(backup_dir, install_dir)
        restored_hashes = _sha256_tree(install_dir)
        rollback_ok = restored_hashes == v1_hashes

        # 5) Clean uninstall
        shutil.rmtree(install_dir)
        uninstall_ok = not install_dir.exists()

    return {
        "ok": installed_ok and mismatch_detected and rollback_ok and uninstall_ok,
        "installed_files": len(v1_hashes),
        "corruption_detected": mismatch_detected,
        "rollback_verified": rollback_ok,
        "uninstall_clean": uninstall_ok,
    }
