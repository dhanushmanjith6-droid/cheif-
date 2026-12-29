"""CHIEF 5.0 Phase 7 — Everyday Life Assistant (Planner, Study, Batch Files, Safe ZIP, PDF & Budgets)."""

from __future__ import annotations

import difflib
import json
import re
import shutil
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

from .storage import DATA_DIR, redact_secrets


class EverydayAssistant:
    """Real filesystem/JSON-backed personal organization, study, archive, PDF & budget helpers."""

    def __init__(self, *, data_dir: Path | None = None) -> None:
        self.data_dir = Path(data_dir) if data_dir is not None else (DATA_DIR / "everyday")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._planner_path = self.data_dir / "planner.json"

    def _load(self) -> dict[str, Any]:
        if not self._planner_path.is_file():
            return {"tasks": [], "notes": [], "subscriptions": []}
        try:
            return json.loads(self._planner_path.read_text(encoding="utf-8"))
        except Exception:
            return {"tasks": [], "notes": [], "subscriptions": []}

    def _save(self, data: dict[str, Any]) -> None:
        self._planner_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    # -- Personal Organization --
    def add_todo(self, title: str, *, priority: str = "normal", due: str = "", category: str = "general") -> dict[str, Any]:
        data = self._load()
        item = {
            "id": uuid.uuid4().hex[:8],
            "title": redact_secrets(str(title))[:160],
            "priority": str(priority).lower(),
            "due": str(due)[:40],
            "category": str(category)[:40],
            "done": False,
            "created_at": time.time(),
        }
        data.setdefault("tasks", []).append(item)
        self._save(data)
        return item

    def list_todos(self, *, include_done: bool = False) -> list[dict[str, Any]]:
        tasks = list(self._load().get("tasks") or [])
        return tasks if include_done else [t for t in tasks if not t.get("done")]

    def complete_todo(self, todo_id: str) -> bool:
        data = self._load()
        for t in data.get("tasks") or []:
            if t.get("id") == todo_id:
                t["done"] = True
                self._save(data)
                return True
        return False

    def daily_agenda(self) -> dict[str, Any]:
        todos = self.list_todos()
        subs = list(self._load().get("subscriptions") or [])
        return {"open_tasks": len(todos), "tasks": todos[:15], "subscriptions": subs[:10]}

    def add_note(self, title: str, body: str, *, tag: str = "general") -> dict[str, Any]:
        data = self._load()
        note = {"id": uuid.uuid4().hex[:8], "title": redact_secrets(title)[:120], "body": redact_secrets(body)[:4000], "tag": tag, "created_at": time.time()}
        data.setdefault("notes", []).append(note)
        self._save(data)
        return note

    def list_notes(self, query: str = "") -> list[dict[str, Any]]:
        q = query.strip().lower()
        notes = list(self._load().get("notes") or [])
        return [n for n in notes if not q or q in n.get("title", "").lower() or q in n.get("body", "").lower()]

    def add_subscription(self, name: str, monthly_cost: float, renewal_date: str) -> dict[str, Any]:
        data = self._load()
        sub = {"id": uuid.uuid4().hex[:8], "name": str(name)[:80], "monthly_cost": round(float(monthly_cost), 2), "renewal_date": str(renewal_date)[:32]}
        data.setdefault("subscriptions", []).append(sub)
        self._save(data)
        return sub

    # -- Study & Productivity --
    def generate_flashcards(self, topic: str, notes_text: str) -> list[dict[str, str]]:
        lines = [ln.strip(" -*\t") for ln in str(notes_text or "").splitlines() if ln.strip(" -*\t")]
        cards: list[dict[str, str]] = []
        for ln in lines[:12]:
            if ":" in ln:
                q, a = ln.split(":", 1)
                cards.append({"front": f"What is {q.strip()}?", "back": a.strip()})
            else:
                cards.append({"front": f"Explain key point ({topic}): {ln[:45]}...", "back": ln})
        return cards

    def generate_quiz(self, topic: str, notes_text: str) -> list[dict[str, Any]]:
        cards = self.generate_flashcards(topic, notes_text)
        return [{"question": c["front"], "answer": c["back"], "kind": "short_answer"} for c in cards[:8]]

    def build_study_schedule(self, subjects: list[str], *, hours_per_day: float = 3.0) -> list[dict[str, Any]]:
        clean = [str(s).strip() for s in subjects if str(s).strip()]
        if not clean:
            return []
        per_block = round(max(0.5, float(hours_per_day) / len(clean)), 2)
        return [{"slot": i + 1, "subject": subj, "duration_hours": per_block} for i, subj in enumerate(clean)]

    # -- Budget & Comparison Helpers --
    def build_budget_rows(self, items: list[tuple[str, float, str]]) -> list[list[Any]]:
        rows: list[list[Any]] = [["Category", "Amount", "Type"]]
        total = 0.0
        for cat, amt, kind in items:
            val = round(float(amt), 2)
            rows.append([str(cat), val, str(kind)])
            total += val if str(kind).lower() == "income" else -val
        rows.append(["Net Balance", round(total, 2), "summary"])
        return rows

    # -- Files, Batch Rename, Safe ZIP (Zip-Slip Blocked), Backup & Diff --
    def batch_rename_preview(self, folder: str | Path, prefix: str) -> list[dict[str, str]]:
        root = Path(folder).resolve(strict=False)
        plan: list[dict[str, str]] = []
        if not root.is_dir():
            return plan
        for idx, fp in enumerate(sorted(x for x in root.iterdir() if x.is_file()), start=1):
            plan.append({"src": str(fp), "dst": str(root / f"{prefix}_{idx:03d}{fp.suffix}")})
        return plan

    def batch_rename_apply(self, plan: list[dict[str, str]]) -> int:
        done = 0
        for item in plan:
            src, dst = Path(item["src"]), Path(item["dst"])
            if src.is_file() and not dst.exists():
                src.rename(dst)
                done += 1
        return done

    def create_zip(self, src_dir: str | Path, out_zip: str | Path) -> dict[str, Any]:
        src = Path(src_dir).resolve(strict=False)
        out = Path(out_zip).resolve(strict=False)
        out.parent.mkdir(parents=True, exist_ok=True)
        count = 0
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fp in sorted(src.rglob("*")):
                if fp.is_file():
                    zf.write(fp, arcname=str(fp.relative_to(src)))
                    count += 1
        return {"ok": True, "zip_path": str(out), "files_archived": count}

    def safe_extract_zip(self, zip_path: str | Path, dest_dir: str | Path) -> dict[str, Any]:
        zp = Path(zip_path).resolve(strict=False)
        dest = Path(dest_dir).resolve(strict=False)
        dest.mkdir(parents=True, exist_ok=True)
        extracted: list[str] = []
        with zipfile.ZipFile(zp, "r") as zf:
            for member in zf.namelist():
                target = (dest / member).resolve(strict=False)
                if not str(target).startswith(str(dest)):
                    return {"ok": False, "error": f"Blocked Zip-Slip path traversal: '{member}'"}
            zf.extractall(dest)
            extracted = zf.namelist()
        return {"ok": True, "extracted": extracted, "dest": str(dest)}

    def compare_documents(self, text_a: str, text_b: str, *, label_a: str = "before", label_b: str = "after") -> str:
        return "".join(difflib.unified_diff(text_a.splitlines(True), text_b.splitlines(True), fromfile=label_a, tofile=label_b))

    def create_backup_folder(self, src_dir: str | Path, backup_root: str | Path) -> dict[str, Any]:
        src = Path(src_dir).resolve(strict=False)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        dst = Path(backup_root).resolve(strict=False) / f"{src.name}_backup_{stamp}"
        shutil.copytree(src, dst, dirs_exist_ok=False)
        return {"ok": True, "backup_path": str(dst)}

    def search_pdf_text(self, pdf_path: str | Path, query: str) -> list[str]:
        from .adapters.documents import read_pdf_text

        txt = read_pdf_text(pdf_path)
        q = query.strip().lower()
        return [ln.strip() for ln in txt.splitlines() if q in ln.lower()][:25]
