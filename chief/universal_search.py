"""CHIEF 5.0 Extension #7 — Universal Search Across Files, Office Docs, PDFs, Memory, Tasks & Notes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .adapters.documents import read_docx, read_pdf_text, read_pptx, read_xlsx
from .memory_engine import ScopedMemoryEngine
from .storage import HistoryStore, redact_secrets


class UniversalSearchEngine:
    """Unified ranked search over local workspace files, Office docs, PDFs, memory, history & notes."""

    def __init__(
        self,
        *,
        roots: list[Path] | None = None,
        memory: ScopedMemoryEngine | None = None,
        history: HistoryStore | None = None,
        notes_provider: Any = None,
    ) -> None:
        self.roots = [Path(r).resolve(strict=False) for r in (roots or [])]
        self.memory = memory
        self.history = history
        self.notes_provider = notes_provider

    def _read_snippet(self, fp: Path) -> str:
        ext = fp.suffix.lower()
        try:
            if ext in (".txt", ".md", ".py", ".json", ".csv", ".tsv", ".log", ".yaml", ".yml"):
                return fp.read_text(encoding="utf-8", errors="replace")[:12000]
            if ext == ".docx":
                return read_docx(fp)[:12000]
            if ext == ".xlsx":
                return "\n".join(" ".join(r) for r in read_xlsx(fp))[:12000]
            if ext == ".pptx":
                return "\n".join(" ".join(s) for s in read_pptx(fp))[:12000]
            if ext == ".pdf":
                return read_pdf_text(fp)[:12000]
        except Exception:
            return ""
        return ""

    def search(self, query: str, *, max_results: int = 20) -> list[dict[str, Any]]:
        q = str(query or "").strip().lower()
        if not q:
            return []
        toks = [t for t in q.split() if len(t) >= 2] or [q]
        hits: list[dict[str, Any]] = []

        # 1) Local files + Office + PDFs
        for root in self.roots:
            if not root.is_dir():
                continue
            for fp in sorted(root.rglob("*")):
                if not fp.is_file() or any(x in fp.parts for x in (".git", ".venv", "__pycache__")):
                    continue
                txt = self._read_snippet(fp)
                hay = (fp.name + "\n" + txt).lower()
                score = sum(hay.count(t) for t in toks)
                if score > 0:
                    hits.append(
                        {
                            "source": "file",
                            "kind": fp.suffix.lower().lstrip(".") or "file",
                            "location": str(fp),
                            "title": fp.name,
                            "score": float(score),
                            "snippet": redact_secrets(txt[:180].replace("\n", " ")),
                        }
                    )

        # 2) Scoped approved memory
        if self.memory is not None:
            for rec in self.memory.search(q, top_k=5):
                hits.append(
                    {
                        "source": "memory",
                        "kind": rec.get("scope", "profile"),
                        "location": f"memory:{rec.get('scope')}:{rec.get('key')}",
                        "title": str(rec.get("key", "")),
                        "score": float(rec.get("score", 1.0)) * 2.0,
                        "snippet": redact_secrets(str(rec.get("value", "")))[:180],
                    }
                )

        # 3) Previous tasks / history
        if self.history is not None:
            for t in self.history.tasks(q)[:5]:
                hits.append(
                    {
                        "source": "task_history",
                        "kind": t.status,
                        "location": f"task:{t.id}",
                        "title": t.title[:80],
                        "score": 1.5,
                        "snippet": redact_secrets((t.answer or t.title)[:180]),
                    }
                )

        # 4) Personal notes
        if self.notes_provider is not None:
            try:
                for n in self.notes_provider(q)[:5]:
                    hits.append(
                        {
                            "source": "note",
                            "kind": n.get("tag", "note"),
                            "location": f"note:{n.get('id', '')}",
                            "title": str(n.get("title", "")),
                            "score": 1.8,
                            "snippet": redact_secrets(str(n.get("body", ""))[:180]),
                        }
                    )
            except Exception:
                pass

        hits.sort(key=lambda h: h["score"], reverse=True)
        return hits[:max_results]
