"""CHIEF 5.0 Phase 6 — Independent Office Quality Inspector (Reopens & Validates Independently)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..adapters.documents import read_docx, read_pptx, read_xlsx
from ..contracts import QualityInspectionReport


class IndependentQualityInspector:
    """Validates generated Office/PDF/download outputs independently of the executor's self-report."""

    def inspect_pptx(
        self,
        path: str | Path,
        *,
        expected_min_slides: int = 1,
        required_terms: list[str] | None = None,
    ) -> QualityInspectionReport:
        p = Path(path)
        if not p.is_file() or p.stat().st_size == 0:
            return QualityInspectionReport(str(p), "pptx", False, {"exists": False}, {}, ("Missing or empty PPTX",), "PPTX missing")
        slides = read_pptx(p)
        joined = "\n".join(" ".join(s) for s in slides).lower()
        checks: dict[str, bool] = {
            "exists": True,
            "slide_count_ok": len(slides) >= expected_min_slides,
        }
        issues: list[str] = []
        if not checks["slide_count_ok"]:
            issues.append(f"Expected >= {expected_min_slides} slides, got {len(slides)}.")
        for term in required_terms or []:
            ok_t = term.lower() in joined
            checks[f"contains:{term}"] = ok_t
            if not ok_t:
                issues.append(f"Missing required term '{term}' in presentation.")
        passed = all(checks.values())
        return QualityInspectionReport(
            str(p),
            "pptx",
            passed,
            checks,
            {"slide_count": len(slides), "size_bytes": p.stat().st_size},
            tuple(issues),
            f"PPTX {'PASS' if passed else 'FAIL'} ({len(slides)} slides).",
        )

    def inspect_xlsx(
        self,
        path: str | Path,
        *,
        expected_min_rows: int = 1,
        required_terms: list[str] | None = None,
    ) -> QualityInspectionReport:
        p = Path(path)
        if not p.is_file() or p.stat().st_size == 0:
            return QualityInspectionReport(str(p), "xlsx", False, {"exists": False}, {}, ("Missing or empty XLSX",), "XLSX missing")
        rows = read_xlsx(p)
        joined = "\n".join(" ".join(r) for r in rows).lower()
        checks: dict[str, bool] = {"exists": True, "row_count_ok": len(rows) >= expected_min_rows}
        issues: list[str] = []
        if not checks["row_count_ok"]:
            issues.append(f"Expected >= {expected_min_rows} rows, got {len(rows)}.")
        for term in required_terms or []:
            ok_t = term.lower() in joined
            checks[f"contains:{term}"] = ok_t
            if not ok_t:
                issues.append(f"Missing required term '{term}' in workbook.")
        passed = all(checks.values())
        return QualityInspectionReport(
            str(p),
            "xlsx",
            passed,
            checks,
            {"row_count": len(rows), "size_bytes": p.stat().st_size},
            tuple(issues),
            f"XLSX {'PASS' if passed else 'FAIL'} ({len(rows)} rows).",
        )

    def inspect_docx(
        self,
        path: str | Path,
        *,
        required_terms: list[str] | None = None,
    ) -> QualityInspectionReport:
        p = Path(path)
        if not p.is_file() or p.stat().st_size == 0:
            return QualityInspectionReport(str(p), "docx", False, {"exists": False}, {}, ("Missing or empty DOCX",), "DOCX missing")
        text = read_docx(p)
        low = text.lower()
        checks: dict[str, bool] = {"exists": True, "non_empty_text": bool(text.strip())}
        issues: list[str] = []
        if not checks["non_empty_text"]:
            issues.append("DOCX text body appears empty.")
        for term in required_terms or []:
            ok_t = term.lower() in low
            checks[f"contains:{term}"] = ok_t
            if not ok_t:
                issues.append(f"Missing required term '{term}' in document.")
        passed = all(checks.values())
        return QualityInspectionReport(
            str(p),
            "docx",
            passed,
            checks,
            {"char_count": len(text), "size_bytes": p.stat().st_size},
            tuple(issues),
            f"DOCX {'PASS' if passed else 'FAIL'} ({len(text)} chars).",
        )

    def inspect_pdf(self, path: str | Path) -> QualityInspectionReport:
        p = Path(path)
        if not p.is_file() or p.stat().st_size < 16:
            return QualityInspectionReport(str(p), "pdf", False, {"exists": False}, {}, ("Missing or empty PDF",), "PDF missing")
        head = p.read_bytes()[:8]
        ok_hdr = head.startswith(b"%PDF-")
        issues = () if ok_hdr else ("Invalid PDF header signature.",)
        return QualityInspectionReport(
            str(p),
            "pdf",
            ok_hdr,
            {"exists": True, "pdf_header": ok_hdr},
            {"size_bytes": p.stat().st_size},
            issues,
            f"PDF {'PASS' if ok_hdr else 'FAIL'} ({p.stat().st_size} bytes).",
        )
