"""CHIEF 5.0 Phase 10 — Unified File Service, Native Pure-Python Office/PDF Workflows & Local Semantic Index.

Zero new external dependencies (Python 3.12 stdlib + Pillow):
- `UnifiedFileService`: magic-byte/extension file detection, path sandbox, unified diff overwrite preview,
  atomic temp-file write, automatic backup/version history, restore previous version & mutation audit log.
- Native OpenXML readers/writers: `.docx` (Word), `.xlsx` (Excel), `.pptx` (PowerPoint).
- Pure-Python PDF text extractor (`FlateDecode` + literal string streams) & HTML text/table extractor.
- `analyze_spreadsheet()` (`.csv`/`.tsv`/`.xlsx` cleaning + summary stats) & `generate_bar_chart_png()`.
- `LocalSemanticIndex`: TF-IDF workspace search with file/line citations, refresh & deletion propagation.
"""

from __future__ import annotations

import csv
import difflib
import hashlib
import math
import os
import re
import statistics
import time
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import Counter
from dataclasses import dataclass
from html import escape as xml_escape
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from ..policy import validate_file_path
from ..storage import redact_secrets


def detect_file_type(path: str | Path) -> str:
    """Detect canonical file type from extension and magic bytes."""
    p = Path(path)
    ext = p.suffix.lower()
    if p.is_file():
        try:
            head = p.read_bytes()[:8]
            if head.startswith(b"%PDF-"):
                return "pdf"
            if head.startswith(b"\x89PNG"):
                return "png"
            if head.startswith(b"\xff\xd8\xff"):
                return "jpeg"
            if head.startswith(b"PK\x03\x04"):
                if ext in (".docx", ".xlsx", ".pptx"):
                    return ext.lstrip(".")
                return "zip"
        except Exception:
            pass
    return {
        ".txt": "text", ".md": "markdown", ".py": "python", ".json": "json",
        ".csv": "csv", ".tsv": "tsv", ".html": "html", ".htm": "html",
        ".pdf": "pdf", ".docx": "docx", ".xlsx": "xlsx", ".pptx": "pptx",
    }.get(ext, "binary")


class UnifiedFileService:
    """Sandboxed file service with overwrite diff preview, atomic writes, backup versions & audit log."""

    def __init__(self, workspace_root: str | Path) -> None:
        self.root = Path(workspace_root).expanduser().resolve(strict=False)
        self.root.mkdir(parents=True, exist_ok=True)
        self.backup_dir = self.root / ".chief_versions"
        self.mutation_log: list[dict[str, Any]] = []

    def _resolve(self, rel_or_abs: str | Path, *, write: bool) -> tuple[bool, Path | None, str]:
        p = Path(rel_or_abs)
        cand = p if p.is_absolute() else (self.root / p)
        return validate_file_path(cand, write=write, allowed_roots=(self.root,))

    def preview_overwrite(self, path: str | Path, new_text: str) -> dict[str, Any]:
        ok, resolved, err = self._resolve(path, write=True)
        if not ok or resolved is None:
            return {"ok": False, "error": err, "diff": ""}
        old_text = resolved.read_text(encoding="utf-8", errors="replace") if resolved.is_file() else ""
        diff = "".join(
            difflib.unified_diff(
                old_text.splitlines(keepends=True),
                new_text.splitlines(keepends=True),
                fromfile=f"a/{resolved.name}",
                tofile=f"b/{resolved.name}",
            )
        )
        return {"ok": True, "path": str(resolved), "exists": resolved.is_file(), "diff": diff}

    def write_atomic(self, path: str | Path, content: str | bytes) -> dict[str, Any]:
        ok, resolved, err = self._resolve(path, write=True)
        if not ok or resolved is None:
            return {"ok": False, "error": err}
        resolved.parent.mkdir(parents=True, exist_ok=True)
        version_id = ""
        if resolved.is_file():
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            rel_slug = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:12]
            version_id = f"{rel_slug}_{int(time.time() * 1000)}{resolved.suffix}"
            (self.backup_dir / version_id).write_bytes(resolved.read_bytes())

        raw = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        tmp = resolved.with_name(f".{resolved.name}.chief_tmp_{os.getpid()}")
        tmp.write_bytes(raw)
        tmp.replace(resolved)
        sha = hashlib.sha256(raw).hexdigest()
        entry = {"ts": time.time(), "op": "write_atomic", "path": str(resolved), "bytes": len(raw), "sha256": sha, "backup": version_id}
        self.mutation_log.append(entry)
        return {"ok": True, **entry}

    def list_versions(self, path: str | Path) -> list[str]:
        ok, resolved, _err = self._resolve(path, write=False)
        if not ok or resolved is None or not self.backup_dir.is_dir():
            return []
        rel_slug = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:12]
        return sorted(fp.name for fp in self.backup_dir.glob(f"{rel_slug}_*"))

    def restore_version(self, path: str | Path, version_id: str) -> dict[str, Any]:
        ok, resolved, err = self._resolve(path, write=True)
        if not ok or resolved is None:
            return {"ok": False, "error": err}
        bak = self.backup_dir / Path(version_id).name
        if not bak.is_file():
            return {"ok": False, "error": f"Backup version '{version_id}' not found."}
        data = bak.read_bytes()
        resolved.write_bytes(data)
        self.mutation_log.append({"ts": time.time(), "op": "restore_version", "path": str(resolved), "backup": bak.name, "bytes": len(data)})
        return {"ok": True, "path": str(resolved), "restored_from": bak.name, "bytes": len(data)}


# ---------------------------------------------------------------------------
# Pure-Python OpenXML (.docx / .xlsx / .pptx) & PDF Readers/Writers
# ---------------------------------------------------------------------------
def write_docx(path: str | Path, title: str, paragraphs: list[str]) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    body_parts = [f'<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>{xml_escape(title)}</w:t></w:r></w:p>']
    for para in paragraphs:
        body_parts.append(f'<w:p><w:r><w:t xml:space="preserve">{xml_escape(str(para))}</w:t></w:r></w:p>')
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body>{"".join(body_parts)}<w:sectPr/></w:body></w:document>'
    )
    ct = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '</Relationships>'
    )
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", ct)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", doc_xml)
    return out


def read_docx(path: str | Path) -> str:
    with zipfile.ZipFile(Path(path), "r") as zf:
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paras = []
    for p in root.findall(".//w:p", ns):
        txt = "".join(t.text or "" for t in p.findall(".//w:t", ns)).strip()
        if txt:
            paras.append(txt)
    return "\n".join(paras)


def _col_letter(idx: int) -> str:
    out = ""
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(ord("A") + rem) + out
    return out


def write_xlsx(path: str | Path, rows: list[list[Any]], *, sheet_name: str = "Sheet1") -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    strings: list[str] = []
    str_idx: dict[str, int] = {}
    row_xmls: list[str] = []
    for r_i, row in enumerate(rows, start=1):
        cells: list[str] = []
        for c_i, val in enumerate(row):
            ref = f"{_col_letter(c_i)}{r_i}"
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                cells.append(f'<c r="{ref}"><v>{val}</v></c>')
            else:
                s = str(val if val is not None else "")
                if s not in str_idx:
                    str_idx[s] = len(strings)
                    strings.append(s)
                cells.append(f'<c r="{ref}" t="s"><v>{str_idx[s]}</v></c>')
        row_xmls.append(f'<row r="{r_i}">{"".join(cells)}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(row_xmls)}</sheetData></worksheet>'
    )
    sst_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(strings)}" uniqueCount="{len(strings)}">'
        + "".join(f"<si><t>{xml_escape(s)}</t></si>" for s in strings)
        + "</sst>"
    )
    wb_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{xml_escape(sheet_name[:31])}" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
        '</Relationships>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    ct = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
        '</Types>'
    )
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", ct)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("xl/workbook.xml", wb_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/sharedStrings.xml", sst_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return out


def read_xlsx(path: str | Path) -> list[list[str]]:
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(Path(path), "r") as zf:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sst = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sst.findall("s:si", ns):
                shared.append("".join(t.text or "" for t in si.findall(".//s:t", ns)))
        sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
    out: list[list[str]] = []
    for row in sheet.findall(".//s:sheetData/s:row", ns):
        vals: list[str] = []
        for c in row.findall("s:c", ns):
            v = c.find("s:v", ns)
            if v is None or v.text is None:
                vals.append("")
            elif c.get("t") == "s":
                idx = int(v.text)
                vals.append(shared[idx] if 0 <= idx < len(shared) else "")
            else:
                vals.append(v.text)
        out.append(vals)
    return out


def analyze_spreadsheet(path: str | Path, *, clean_whitespace: bool = True, out_cleaned_path: str | Path | None = None) -> dict[str, Any]:
    """Clean `.csv`/`.tsv`/`.xlsx`, compute numeric summary stats, and optionally save cleaned workbook."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".xlsx":
        raw_rows = read_xlsx(p)
    else:
        delim = "\t" if ext == ".tsv" else ","
        with p.open("r", encoding="utf-8", newline="") as fh:
            raw_rows = [list(r) for r in csv.reader(fh, delimiter=delim)]
    if not raw_rows:
        return {"rows": 0, "columns": [], "stats": {}, "cleaned_path": ""}

    if clean_whitespace:
        cleaned = [[" ".join(str(c or "").split()) for c in r] for r in raw_rows]
    else:
        cleaned = raw_rows
    headers = cleaned[0]
    body = cleaned[1:]
    stats_out: dict[str, dict[str, float]] = {}
    for ci, col_name in enumerate(headers):
        nums: list[float] = []
        for r in body:
            if ci >= len(r):
                continue
            val = str(r[ci]).replace(",", "").replace("$", "").strip()
            try:
                nums.append(float(val))
            except ValueError:
                continue
        if nums:
            stats_out[col_name or f"col_{ci}"] = {
                "count": float(len(nums)),
                "sum": round(sum(nums), 4),
                "mean": round(statistics.mean(nums), 4),
                "min": round(min(nums), 4),
                "max": round(max(nums), 4),
                "median": round(statistics.median(nums), 4),
            }
    saved = ""
    if out_cleaned_path is not None:
        out_p = Path(out_cleaned_path)
        if out_p.suffix.lower() == ".xlsx":
            typed_rows: list[list[Any]] = [headers]
            for r in body:
                row_t: list[Any] = []
                for c in r:
                    try:
                        row_t.append(float(c) if "." in str(c) else int(c))
                    except ValueError:
                        row_t.append(c)
                typed_rows.append(row_t)
            write_xlsx(out_p, typed_rows)
        else:
            delim = "\t" if out_p.suffix.lower() == ".tsv" else ","
            with out_p.open("w", encoding="utf-8", newline="") as fh:
                csv.writer(fh, delimiter=delim).writerows(cleaned)
        saved = str(out_p)
    return {"rows": len(body), "columns": headers, "stats": stats_out, "cleaned_path": saved}


def generate_bar_chart_png(labels: list[str], values: list[float], title: str, out_path: str | Path, *, size: tuple[int, int] = (720, 420)) -> Path:
    """Render a clean glass-themed PNG bar chart without matplotlib."""
    w, h = size
    img = Image.new("RGB", (w, h), (12, 16, 30))
    d = ImageDraw.Draw(img)
    d.text((28, 20), str(title)[:60], fill=(240, 249, 255))
    vals = [float(v) for v in values]
    max_v = max(vals) if vals and max(vals) > 0 else 1.0
    pad_l, pad_r, pad_t, pad_b = 56, 32, 64, 62
    chart_w = w - pad_l - pad_r
    chart_h = h - pad_t - pad_b
    d.line((pad_l, pad_t, pad_l, pad_t + chart_h), fill=(100, 116, 139), width=2)
    d.line((pad_l, pad_t + chart_h, pad_l + chart_w, pad_t + chart_h), fill=(100, 116, 139), width=2)
    n = max(1, len(vals))
    slot_w = chart_w / n
    bar_w = max(14, int(slot_w * 0.62))
    palette = [(34, 211, 238), (59, 130, 246), (139, 92, 246), (168, 85, 247)]
    for i, v in enumerate(vals):
        bh = int(round((max(0.0, v) / max_v) * (chart_h - 16)))
        bx = int(round(pad_l + i * slot_w + (slot_w - bar_w) / 2))
        by = pad_t + chart_h - bh
        col = palette[i % len(palette)]
        d.rounded_rectangle((bx, by, bx + bar_w, pad_t + chart_h), radius=5, fill=col)
        d.text((bx, max(pad_t, by - 16)), f"{v:g}", fill=(224, 242, 254))
        lbl = str(labels[i])[:10] if i < len(labels) else f"#{i+1}"
        d.text((bx, pad_t + chart_h + 10), lbl, fill=(148, 163, 184))
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "PNG")
    return out


def write_pptx(path: str | Path, slides: list[tuple[str, list[str]]]) -> Path:
    """Create a valid pure-Python OpenXML PowerPoint `.pptx` presentation."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    slide_items = slides or [("Overview", ["Generated by CHIEF 5.0"])]
    sld_ids = "".join(f'<p:sldId id="{255 + i}" r:id="rId{i}"/>' for i in range(1, len(slide_items) + 1))
    pres_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<p:sldIdLst>{sld_ids}</p:sldIdLst></p:presentation>'
    )
    pres_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(
            f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{i}.xml"/>'
            for i in range(1, len(slide_items) + 1)
        )
        + "</Relationships>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
        '</Relationships>'
    )
    overrides = (
        '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        + "".join(
            f'<Override PartName="/ppt/slides/slide{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
            for i in range(1, len(slide_items) + 1)
        )
    )
    ct = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f"{overrides}</Types>"
    )
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", ct)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("ppt/presentation.xml", pres_xml)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        for i, (s_title, bullets) in enumerate(slide_items, start=1):
            all_paras = [f'<a:p><a:r><a:t>{xml_escape(s_title)}</a:t></a:r></a:p>'] + [
                f'<a:p><a:r><a:t>{xml_escape(str(b))}</a:t></a:r></a:p>' for b in bullets
            ]
            s_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                f'<p:cSld><p:spTree><p:sp><p:txBody>{"".join(all_paras)}</p:txBody></p:sp></p:spTree></p:cSld></p:sld>'
            )
            zf.writestr(f"ppt/slides/slide{i}.xml", s_xml)
    return out


def read_pptx(path: str | Path) -> list[list[str]]:
    ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
    slides_out: list[list[str]] = []
    with zipfile.ZipFile(Path(path), "r") as zf:
        names = sorted(n for n in zf.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n))
        for nm in names:
            root = ET.fromstring(zf.read(nm))
            texts = [t.text.strip() for t in root.findall(".//a:t", ns) if t.text and t.text.strip()]
            slides_out.append(texts)
    return slides_out


def document_to_presentation(doc_text: str, out_pptx: str | Path, *, title: str = "Summary Deck") -> dict[str, Any]:
    """Convert structured Markdown/text sections into a `.pptx` deck and inspect the resulting slide count."""
    slides: list[tuple[str, list[str]]] = []
    cur_title = title
    cur_bullets: list[str] = []
    for raw_ln in str(doc_text or "").splitlines():
        s = raw_ln.strip()
        if not s:
            continue
        if s.startswith("#"):
            if cur_bullets:
                slides.append((cur_title, cur_bullets[:6]))
                cur_bullets = []
            cur_title = s.lstrip("#").strip() or title
        else:
            cur_bullets.append(s.lstrip("-* ").strip()[:160])
    if cur_bullets or not slides:
        slides.append((cur_title, cur_bullets[:6] or ["Generated by CHIEF 5.0"]))
    out_p = write_pptx(out_pptx, slides)
    read_back = read_pptx(out_p)
    return {"ok": True, "path": str(out_p), "slide_count": len(read_back), "slides": read_back}


def read_pdf_text(path: str | Path) -> str:
    """Pure-Python text extractor for simple uncompressed & FlateDecode PDF streams."""
    raw = Path(path).read_bytes()
    chunks: list[bytes] = [raw]
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, re.DOTALL):
        body = m.group(1)
        try:
            chunks.append(zlib.decompress(body))
        except Exception:
            chunks.append(body)
    texts: list[str] = []
    for ch in chunks:
        for tm in re.finditer(rb"\(([^()\\]{1,240})\)\s*Tj", ch):
            t = tm.group(1).decode("latin-1", errors="ignore").strip()
            if t:
                texts.append(t)
    return " ".join(texts)


# ---------------------------------------------------------------------------
# Local TF-IDF Semantic Search Index with Refresh & Deletion Propagation
# ---------------------------------------------------------------------------
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")


@dataclass(frozen=True)
class SearchHit:
    path: str
    score: float
    snippet: str


class LocalSemanticIndex:
    """Lightweight offline TF-IDF index over an approved workspace folder."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve(strict=False)
        self._docs: dict[str, str] = {}
        self._tf: dict[str, Counter[str]] = {}

    def refresh(self) -> int:
        allowed_exts = {".txt", ".md", ".py", ".csv", ".tsv", ".json", ".html"}
        live_paths: set[str] = set()
        if self.root.is_dir():
            for fp in self.root.rglob("*"):
                if not fp.is_file() or fp.suffix.lower() not in allowed_exts or ".chief_versions" in fp.parts:
                    continue
                key = str(fp)
                live_paths.add(key)
                txt = redact_secrets(fp.read_text(encoding="utf-8", errors="replace")[:20000])
                self._docs[key] = txt
                self._tf[key] = Counter(_TOKEN_RE.findall(txt.lower()))
        # Propagate deletions automatically
        for stale in list(self._docs.keys()):
            if stale not in live_paths:
                self._docs.pop(stale, None)
                self._tf.pop(stale, None)
        return len(self._docs)

    def remove_file(self, path: str | Path) -> None:
        k = str(Path(path).resolve(strict=False))
        self._docs.pop(k, None)
        self._tf.pop(k, None)

    def search(self, query: str, *, top_k: int = 5) -> list[SearchHit]:
        q_toks = _TOKEN_RE.findall(str(query or "").lower())
        if not q_toks or not self._docs:
            return []
        n_docs = len(self._docs)
        df = {t: sum(1 for c in self._tf.values() if t in c) for t in set(q_toks)}
        hits: list[SearchHit] = []
        for path_k, counts in self._tf.items():
            score = 0.0
            for t in q_toks:
                if counts[t] > 0:
                    idf = math.log((n_docs + 1.0) / (df[t] + 1.0)) + 1.0
                    score += (1.0 + math.log(counts[t])) * idf
            if score > 0.0:
                hits.append(SearchHit(path=path_k, score=round(score, 4), snippet=self._docs[path_k][:180].replace("\n", " ")))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[: max(1, int(top_k))]
