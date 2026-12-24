"""Task history with 6-clock timing, typed-text redaction on disk, grouping,
search, Dry-run replay gating, and copyable log formatting.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from freefall import typed_text
from freefall.redact import redact

_TYPED_TITLE_RE = re.compile(r"^\s*(type|write)(?:\s*#\s*\d+)?(?:\s*:\s*|\s+)(.+)$", re.I | re.S)


def _scrub_text(value: str) -> str:
    if not value:
        return value
    return typed_text.scrub(redact(str(value)))


def _redact_title(title: str) -> tuple[str, bool]:
    """Redact direct `type <payload>` / `write <payload>` task titles on disk."""
    raw = str(title or "")
    m = _TYPED_TITLE_RE.match(raw)
    if not m:
        return redact(raw), False
    verb = m.group(1)
    payload = m.group(2).strip()
    if len(payload) >= 2 and payload[0] == payload[-1] and payload[0] in "\"'":
        payload = payload[1:-1]
    typed_text.remember(payload)
    return f"{verb} {typed_text.placeholder(payload, 'text')}", True


def _redact_action_summary(action_or_summary) -> str:
    if isinstance(action_or_summary, dict):
        do = str(action_or_summary.get("do", "action"))
        if do == "type":
            text = str(action_or_summary.get("text", ""))
            kind = str(action_or_summary.get("kind", "text"))
            if text:
                typed_text.remember(text, kind)
            return f"type {typed_text.placeholder(text, kind)}"
        if do == "key":
            return f"key {'+'.join(str(k) for k in (action_or_summary.get('keys') or []))}"
        if do in ("click", "double_click", "right_click"):
            return f"{do} ({action_or_summary.get('x', '?')}, {action_or_summary.get('y', '?')})"
        if do == "scroll":
            return f"scroll {action_or_summary.get('amount', 0)}"
        if do == "open":
            return f"open {redact(str(action_or_summary.get('name', '')))}"
        if do == "drag":
            pts = action_or_summary.get("points") or []
            return f"drag ({len(pts)} pts)"
        if do == "draw":
            shapes = action_or_summary.get("shapes") or []
            return f"draw ({len(shapes)} shapes)"
        if do == "image":
            return f"image {typed_text.scrub(redact(str(action_or_summary.get('prompt', ''))[:80]))}"
        return _scrub_text(json.dumps(action_or_summary, ensure_ascii=False)[:120])
    return _scrub_text(str(action_or_summary))


@dataclass
class StepTiming:
    see_ms: float = 0.0
    send_ms: float = 0.0
    think_ms: float = 0.0
    act_ms: float = 0.0
    app_ms: float = 0.0
    check_ms: float = 0.0
    waited_ms: float = 0.0

    @property
    def total_ms(self) -> float:
        return (
            self.see_ms
            + self.send_ms
            + self.think_ms
            + self.act_ms
            + self.app_ms
            + self.check_ms
        )

    @classmethod
    def from_dict(cls, d: dict | None) -> StepTiming:
        d = d or {}
        return cls(
            see_ms=float(d.get("see_ms", 0.0)),
            send_ms=float(d.get("send_ms", 0.0)),
            think_ms=float(d.get("think_ms", 0.0)),
            act_ms=float(d.get("act_ms", 0.0)),
            app_ms=float(d.get("app_ms", 0.0)),
            check_ms=float(d.get("check_ms", 0.0)),
            waited_ms=float(d.get("waited_ms", 0.0)),
        )


@dataclass
class StepRecord:
    action_summary: str
    status: str = "ok"
    timing: StepTiming = field(default_factory=StepTiming)
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "action_summary": self.action_summary,
            "status": self.status,
            "timing": asdict(self.timing),
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, d: dict) -> StepRecord:
        return cls(
            action_summary=str(d.get("action_summary", "")),
            status=str(d.get("status", "ok")),
            timing=StepTiming.from_dict(d.get("timing")),
            note=str(d.get("note", "")),
        )


@dataclass
class TaskRecord:
    id: str
    created_at: str
    title: str
    title_is_redacted: bool = False
    mode: str = "dry-run"
    status: str = "done"
    answer: str = ""
    error: str = ""
    steps: list[StepRecord] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "created_at": self.created_at,
            "title": self.title,
            "title_is_redacted": self.title_is_redacted,
            "mode": self.mode,
            "status": self.status,
            "answer": self.answer,
            "error": self.error,
            "steps": [s.to_dict() for s in self.steps],
        }

    @classmethod
    def from_dict(cls, d: dict) -> TaskRecord:
        return cls(
            id=str(d.get("id", uuid.uuid4().hex[:12])),
            created_at=str(d.get("created_at", datetime.now(timezone.utc).isoformat())),
            title=str(d.get("title", "")),
            title_is_redacted=bool(d.get("title_is_redacted", False)),
            mode=str(d.get("mode", "dry-run")),
            status=str(d.get("status", "done")),
            answer=str(d.get("answer", "")),
            error=str(d.get("error", "")),
            steps=[StepRecord.from_dict(s) for s in (d.get("steps") or [])],
        )


class HistoryStore:
    """Atomic JSON history store capped at `max_tasks` with redaction on write."""

    def __init__(self, path: str | Path, max_tasks: int = 200) -> None:
        self.path = Path(path).expanduser()
        self.max_tasks = max(1, int(max_tasks))

    def _read_raw(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            return []
        if isinstance(data, dict) and isinstance(data.get("tasks"), list):
            return data["tasks"]
        return []

    def _write_raw(self, tasks: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"version": 1, "tasks": tasks[: self.max_tasks]}, fh, indent=2, ensure_ascii=False)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def sanitize_record(self, record: TaskRecord) -> TaskRecord:
        safe_title, redacted_flag = _redact_title(record.title)
        safe_steps: list[StepRecord] = []
        for s in record.steps:
            safe_steps.append(
                StepRecord(
                    action_summary=_redact_action_summary(s.action_summary),
                    status=str(s.status),
                    timing=s.timing,
                    note=_scrub_text(s.note),
                )
            )
        return TaskRecord(
            id=record.id or uuid.uuid4().hex[:12],
            created_at=record.created_at or datetime.now(timezone.utc).isoformat(),
            title=safe_title,
            title_is_redacted=bool(record.title_is_redacted or redacted_flag),
            mode=record.mode,
            status=record.status,
            answer=_scrub_text(record.answer),
            error=_scrub_text(record.error),
            steps=safe_steps,
        )

    def make_step(
        self,
        action_or_summary,
        status: str = "ok",
        timing: StepTiming | None = None,
        note: str = "",
    ) -> StepRecord:
        """Create a sanitized StepRecord from an action dict or string summary."""
        return StepRecord(
            action_summary=_redact_action_summary(action_or_summary),
            status=status,
            timing=timing or StepTiming(),
            note=_scrub_text(note),
        )

    def append(self, record: TaskRecord) -> TaskRecord:
        clean = self.sanitize_record(record)
        existing = self._read_raw()
        updated = [clean.to_dict(), *existing][: self.max_tasks]
        self._write_raw(updated)
        return clean

    def list_tasks(self, query: str = "") -> list[TaskRecord]:
        q = (query or "").strip().lower()
        out: list[TaskRecord] = []
        for raw in self._read_raw():
            try:
                rec = TaskRecord.from_dict(raw)
            except Exception:
                continue
            if q:
                hay = " ".join(
                    [rec.title, rec.answer, rec.error, rec.mode, *(s.action_summary for s in rec.steps)]
                ).lower()
                if q not in hay:
                    continue
            out.append(rec)
        return out

    def latest(self) -> TaskRecord | None:
        items = self.list_tasks()
        return items[0] if items else None

    @staticmethod
    def can_replay(record: TaskRecord) -> bool:
        return not record.title_is_redacted and bool(record.title.strip())

    def grouped(self, query: str = "", now: datetime | None = None) -> dict[str, list[TaskRecord]]:
        ref = now or datetime.now(timezone.utc)
        if ref.tzinfo is None:
            ref = ref.replace(tzinfo=timezone.utc)
        today = ref.date()
        yesterday = (ref - timedelta(days=1)).date()
        buckets: dict[str, list[TaskRecord]] = {"Today": [], "Yesterday": [], "Earlier": []}
        for rec in self.list_tasks(query=query):
            try:
                ts = datetime.fromisoformat(rec.created_at.replace("Z", "+00:00"))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                d = ts.astimezone(ref.tzinfo).date()
            except ValueError:
                d = None
            if d == today:
                buckets["Today"].append(rec)
            elif d == yesterday:
                buckets["Yesterday"].append(rec)
            else:
                buckets["Earlier"].append(rec)
        return buckets

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass

    @staticmethod
    def format_log(record: TaskRecord) -> str:
        lines = [
            f"Task: {record.title}",
            f"ID: {record.id} | Mode: {record.mode} | Status: {record.status} | Created: {record.created_at}",
        ]
        if record.title_is_redacted:
            lines.append("Note: Task title was redacted because it contained typed text (Replay disabled).")
        if record.steps:
            lines.append("Steps:")
            for idx, s in enumerate(record.steps, start=1):
                t = s.timing
                timing_str = (
                    f"See {t.see_ms:.0f}ms / Send {t.send_ms:.0f}ms / Think {t.think_ms:.0f}ms / "
                    f"Act {t.act_ms:.0f}ms / App {t.app_ms:.0f}ms / Check {t.check_ms:.0f}ms "
                    f"(Total {t.total_ms:.0f}ms, Wait {t.waited_ms:.0f}ms)"
                )
                note = f" — {s.note}" if s.note else ""
                lines.append(f"  {idx}. [{s.status}] {s.action_summary}{note} | {timing_str}")
        if record.answer:
            lines.append(f"Answer: {record.answer}")
        if record.error:
            lines.append(f"Error: {record.error}")
        return "\n".join(lines)
