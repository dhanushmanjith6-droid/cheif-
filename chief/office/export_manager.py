"""CHIEF 5.0 Phase 6 — Safe Office Export Manager & Verification Bridge."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .office_verifier import IndependentQualityInspector


class OfficeExportManager:
    """Tracks and independently verifies exported Office/PDF artifacts."""

    def __init__(self) -> None:
        self.inspector = IndependentQualityInspector()

    def verify_artifact(self, path: str | Path, *, required_terms: list[str] | None = None, expected_min_slides: int = 1, expected_min_rows: int = 1) -> dict[str, Any]:
        p = Path(path)
        ext = p.suffix.lower()
        if ext == ".pptx":
            rep = self.inspector.inspect_pptx(p, expected_min_slides=expected_min_slides, required_terms=required_terms)
        elif ext == ".xlsx":
            rep = self.inspector.inspect_xlsx(p, expected_min_rows=expected_min_rows, required_terms=required_terms)
        elif ext == ".docx":
            rep = self.inspector.inspect_docx(p, required_terms=required_terms)
        elif ext == ".pdf":
            rep = self.inspector.inspect_pdf(p)
        else:
            ok = p.is_file() and p.stat().st_size > 0
            return {"ok": ok, "target": str(p), "kind": ext or "file", "summary": "exists" if ok else "missing"}
        return {
            "ok": rep.passed,
            "target": rep.target,
            "kind": rep.kind,
            "checks": rep.checks,
            "metrics": rep.metrics,
            "issues": list(rep.issues),
            "summary": rep.summary,
        }
