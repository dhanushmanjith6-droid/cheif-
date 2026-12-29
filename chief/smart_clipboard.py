"""CHIEF 5.0 Phase 5 — Smart Context-Aware Clipboard Assistant (Privacy-First)."""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .storage import redact_secrets

_URL_RE = re.compile(r"^https?://\S+$", re.I)


def classify_clipboard_content(text: str) -> str:
    raw = str(text or "").strip()
    if not raw:
        return "empty"
    if _URL_RE.match(raw):
        return "url"
    if (raw.startswith("{") and raw.endswith("}")) or (raw.startswith("[") and raw.endswith("]")):
        try:
            json.loads(raw)
            return "json"
        except Exception:
            pass
    if "\n" not in raw and len(raw) < 260 and re.match(r"^(?:[A-Za-z]:\\|/|\\\\)", raw):
        return "file_path"
    lines = [ln for ln in raw.splitlines() if ln.strip()]
    if len(lines) >= 2 and (all("\t" in ln for ln in lines[:3]) or all("," in ln for ln in lines[:3])):
        return "table"
    return "text"


class SmartClipboardAssistant:
    """Inspects, summarizes, extracts, and converts clipboard content locally without uploading by default."""

    def analyze(self, content: str, *, cloud_upload_permitted: bool = False) -> dict[str, Any]:
        safe_raw = redact_secrets(str(content or ""))
        kind = classify_clipboard_content(safe_raw)
        out: dict[str, Any] = {
            "kind": kind,
            "char_count": len(safe_raw),
            "cloud_upload_permitted": bool(cloud_upload_permitted),
            "preview": safe_raw[:240],
        }
        if kind == "url":
            p = urlparse(safe_raw.strip())
            out["domain"] = (p.hostname or "").lower()
            out["suggested_actions"] = ["open_url", "summarize_page", "save_bookmark"]
        elif kind == "json":
            parsed = json.loads(safe_raw)
            out["formatted"] = json.dumps(parsed, indent=2)[:4000]
            out["keys"] = list(parsed.keys())[:20] if isinstance(parsed, dict) else []
            out["suggested_actions"] = ["format_json", "export_csv", "validate_schema"]
        elif kind == "table":
            delim = "\t" if "\t" in safe_raw.splitlines()[0] else ","
            rows = list(csv.reader(io.StringIO(safe_raw), delimiter=delim))
            out["row_count"] = len(rows)
            out["col_count"] = max((len(r) for r in rows), default=0)
            out["headers"] = rows[0] if rows else []
            out["suggested_actions"] = ["convert_to_excel", "create_chart", "clean_whitespace"]
        elif kind == "file_path":
            fp = Path(safe_raw.strip())
            out["exists"] = fp.exists()
            out["extension"] = fp.suffix.lower()
            out["suggested_actions"] = ["open_file", "summarize_doc", "inspect_info"]
        elif kind == "text":
            words = safe_raw.split()
            out["word_count"] = len(words)
            out["emails"] = re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", safe_raw)[:10]
            out["urls"] = re.findall(r"https?://[^\s<>'\"]+", safe_raw)[:10]
            out["suggested_actions"] = ["summarize", "draft_email", "create_notes", "translate"]
        else:
            out["suggested_actions"] = []
        return out

    def table_to_json(self, content: str) -> list[dict[str, str]]:
        lines = [ln for ln in str(content or "").splitlines() if ln.strip()]
        if not lines:
            return []
        delim = "\t" if "\t" in lines[0] else ","
        rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delim))
        if len(rows) < 2:
            return []
        headers = [h.strip() or f"col_{i}" for i, h in enumerate(rows[0])]
        return [{headers[i]: (r[i] if i < len(r) else "") for i in range(len(headers))} for r in rows[1:]]
