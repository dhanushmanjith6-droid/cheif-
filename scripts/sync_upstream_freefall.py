"""Check or sync `src/freefall/` against an upstream `walidboulanouar/freefall` tree."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEST = ROOT / "src" / "freefall"
MANIFEST = ROOT / "scripts" / "upstream_freefall_manifest.json"


def compute_tree_hashes(folder: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for f in sorted(folder.rglob("*")):
        if f.is_dir() or "__pycache__" in f.parts or f.suffix == ".pyc":
            continue
        rel = f.relative_to(folder).as_posix()
        hashes[rel] = hashlib.sha256(f.read_bytes()).hexdigest()
    return hashes


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify or sync src/freefall from upstream.")
    ap.add_argument("--check", action="store_true", help="Verify src/freefall against recorded manifest (or print digest)")
    ap.add_argument("--write-manifest", action="store_true", help="Record current src/freefall SHA-256 manifest")
    ap.add_argument("--from-dir", default="", help="Path to upstream src/freefall directory to sync from")
    args = ap.parse_args()

    if args.from_dir:
        src = Path(args.from_dir).resolve()
        if not (src / "__init__.py").exists():
            raise SystemExit(f"Invalid upstream freefall package dir: {src}")
        if DEST.exists():
            shutil.rmtree(DEST)
        shutil.copytree(src, DEST, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        hashes = compute_tree_hashes(DEST)
        MANIFEST.write_text(json.dumps({"files": len(hashes), "sha256": hashes}, indent=2), encoding="utf-8")
        print(f"Synced {len(hashes)} files into {DEST} and updated {MANIFEST.name}.")
        return 0

    hashes = compute_tree_hashes(DEST)
    tree_digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode("utf-8")).hexdigest()[:16]

    if args.write_manifest or not MANIFEST.exists():
        MANIFEST.write_text(
            json.dumps({"files": len(hashes), "tree_digest": tree_digest, "sha256": hashes}, indent=2),
            encoding="utf-8",
        )
        print(f"Wrote manifest ({len(hashes)} files, digest={tree_digest}) -> {MANIFEST}")
        return 0

    saved = json.loads(MANIFEST.read_text(encoding="utf-8")).get("sha256") or {}
    if saved != hashes:
        added = sorted(set(hashes) - set(saved))
        removed = sorted(set(saved) - set(hashes))
        changed = sorted(k for k in (set(hashes) & set(saved)) if hashes[k] != saved[k])
        print(f"DRIFT DETECTED in src/freefall: +{len(added)} -{len(removed)} ~{len(changed)}")
        return 1

    print(f"OK: src/freefall matches upstream manifest ({len(hashes)} files, digest={tree_digest}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
