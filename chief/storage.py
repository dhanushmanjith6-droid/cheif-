"""Chief v2.0 Storage, Secret Redaction, 6-Clock History/Replay, Consent, Notes & Diagnostics.

Zero secrets or raw typed passwords are ever written to disk.
Telemetry defaults strictly to OFF (`enabled=False`).
"""

from __future__ import annotations

import json
import os
import platform
import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from freefall import typed_text
from freefall.redact import redact as _ff_redact

DATA_DIR = Path(os.getenv("CHIEF_DATA_DIR", str(Path.home() / ".chief")))


def get_data_dir() -> Path:
    """Resolve data directory dynamically so `CHIEF_DATA_DIR` overrides work at runtime & in tests."""
    return Path(os.getenv("CHIEF_DATA_DIR", str(DATA_DIR)))

_EXTRA_SECRET_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{12,}|AIza[A-Za-z0-9_-]{20,}|AQ\.[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,})"
)


def redact_secrets(text: str, extra: Iterable[str] = ()) -> str:
    """Scrub API keys, bearer tokens, and raw typed secrets from any text before logging/saving."""
    s = _ff_redact(str(text or ""), extra=tuple(extra))
    s = _EXTRA_SECRET_RE.sub("[REDACTED]", s)
    return s


@dataclass
class StepTiming:
    see_ms: float = 0.0
    send_ms: float = 0.0
    think_ms: float = 0.0
    act_ms: float = 0.0
    app_ms: float = 0.0
    check_ms: float = 0.0

    @property
    def total_ms(self) -> float:
        return self.see_ms + self.send_ms + self.think_ms + self.act_ms + self.app_ms + self.check_ms


@dataclass
class StepRecord:
    action_summary: str
    status: str = "ok"  # ok | dry-run | guide | denied | error
    timing: StepTiming = field(default_factory=StepTiming)
    note: str = ""


@dataclass
class TaskRecord:
    id: str
    created_at: str
    title: str
    mode: str
    status: str
    answer: str = ""
    error: str = ""
    steps: list[StepRecord] = field(default_factory=list)
    title_is_redacted: bool = False


class ShareConsentStore:
    """Tracks per-recipient data-sharing consent before sending any screenshot to a cloud model."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (get_data_dir() / "consent.json")
        self._accepted: set[str] = set()
        self._load()

    def _load(self) -> None:
        try:
            if not self.path.exists():
                return
            data = json.loads(self.path.read_text(encoding="utf-8"))
            raw_acc = data.get("accepted")
            if isinstance(raw_acc, list):
                self._accepted = {str(x).strip() for x in raw_acc if str(x).strip()}
            elif raw_acc is True:
                recs = {str(x).strip() for x in (data.get("recipients") or []) if str(x).strip()}
                if any(r.startswith("gemini") for r in recs):
                    recs.update(
                        {
                            "gemini:gemini-3.5-flash-lite",
                            "gemini:gemini-3-flash-preview",
                            "gemini:gemini-flash-lite-latest",
                        }
                    )
                self._accepted = recs
            else:
                self._accepted = set()
        except Exception:
            self._accepted = set()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"accepted": sorted(self._accepted)}, indent=2), encoding="utf-8")

    def is_accepted(self, recipients: Iterable[str]) -> bool:
        reqs = {str(r).strip() for r in recipients if str(r).strip()}
        return bool(reqs) and reqs.issubset(self._accepted)

    def accept(self, recipients: Iterable[str]) -> None:
        for r in recipients:
            clean = str(r).strip()
            if clean:
                self._accepted.add(clean)
        self._save()


class RotatingLog:
    """Size-capped secret-scrubbed log file (`chief.log`)."""

    def __init__(self, log_dir: Path | None = None, max_bytes: int = 128 * 1024) -> None:
        self.log_dir = log_dir or (get_data_dir() / "logs")
        self.path = self.log_dir / "chief.log"
        self.max_bytes = max(8 * 1024, int(max_bytes))

    def write(self, message: str, level: str = "INFO") -> None:
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            if self.path.exists() and self.path.stat().st_size >= self.max_bytes:
                bak = self.log_dir / "chief.log.1"
                if bak.exists():
                    bak.unlink()
                self.path.rename(bak)
            ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            line = f"[{ts}] [{level}] {redact_secrets(message)}\n"
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line)
        except Exception:
            pass

    def tail(self, max_chars: int = 16000) -> str:
        if not self.path.exists():
            return ""
        try:
            txt = self.path.read_text(encoding="utf-8", errors="replace")
            return redact_secrets(txt[-max_chars:])
        except Exception:
            return ""


class HistoryStore:
    """Persistent, redacted task history + 6-clock JSONL run logs for `chief replay`."""

    def __init__(self, base_dir: Path | None = None, max_tasks: int = 200) -> None:
        self.base_dir = base_dir or get_data_dir()
        self.path = self.base_dir / "history.json"
        self.runs_dir = self.base_dir / "runs"
        self.max_tasks = max_tasks
        self.telemetry_enabled = False  # Strictly opt-in, defaults OFF.
        self._tasks: list[TaskRecord] = []
        self._load()

    def _load(self) -> None:
        try:
            if not self.path.exists():
                return
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            loaded: list[TaskRecord] = []
            for item in raw.get("tasks") or []:
                steps = [
                    StepRecord(
                        action_summary=str(s.get("action_summary", "")),
                        status=str(s.get("status", "ok")),
                        timing=StepTiming(**(s.get("timing") or {})),
                        note=str(s.get("note", "")),
                    )
                    for s in (item.get("steps") or [])
                ]
                loaded.append(
                    TaskRecord(
                        id=str(item.get("id", "")),
                        created_at=str(item.get("created_at", "")),
                        title=str(item.get("title", "")),
                        mode=str(item.get("mode", "drive")),
                        status=str(item.get("status", "done")),
                        answer=str(item.get("answer", "")),
                        error=str(item.get("error", "")),
                        steps=steps,
                        title_is_redacted=bool(item.get("title_is_redacted", False)),
                    )
                )
            self._tasks = loaded[: self.max_tasks]
        except Exception:
            self._tasks = []

    def _save(self) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        payload = {"version": 2, "tasks": [asdict(t) for t in self._tasks[: self.max_tasks]]}
        self.path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    @staticmethod
    def summarize_action(action: dict[str, Any]) -> str:
        do = str(action.get("do", "act"))
        if do == "type":
            return f"type {typed_text.placeholder(str(action.get('text', '')))}"
        if do == "open":
            return f"open {redact_secrets(str(action.get('name', '')))}"
        if do == "key":
            return f"key {'+'.join(str(k) for k in (action.get('keys') or []))}"
        if do in ("click", "double_click", "right_click"):
            tgt = redact_secrets(str(action.get("_resolved_name") or action.get("target") or "").strip())
            src = str(action.get("_resolved_source") or "").strip()
            if "_resolved_px" in action and "_resolved_py" in action:
                coords = f"({action['_resolved_px']}, {action['_resolved_py']}px)"
            else:
                coords = f"({action.get('x', 0)}, {action.get('y', 0)})"
            if tgt and src:
                return f"{do} '{tgt}' {coords} [{src}]"
            if tgt:
                return f"{do} '{tgt}' {coords}"
            return f"{do} {coords}"
        if do == "scroll":
            return f"scroll {action.get('amount', 0)}"
        return redact_secrets(json.dumps(action, ensure_ascii=False))[:160]

    def make_step(self, action: dict[str, Any], *, status: str = "ok", timing: StepTiming | None = None, note: str = "") -> StepRecord:
        return StepRecord(
            action_summary=self.summarize_action(action),
            status=status,
            timing=timing or StepTiming(),
            note=redact_secrets(note),
        )

    def append(self, record: TaskRecord, *, provider: str = "") -> TaskRecord:
        clean_title = redact_secrets(record.title)
        title_redacted = clean_title != record.title or "[REDACTED]" in clean_title
        rec = TaskRecord(
            id=record.id or uuid.uuid4().hex[:10],
            created_at=record.created_at or datetime.now(timezone.utc).isoformat(),
            title=clean_title,
            mode=record.mode,
            status=record.status,
            answer=redact_secrets(record.answer),
            error=redact_secrets(record.error),
            steps=record.steps,
            title_is_redacted=title_redacted,
        )
        self._tasks.insert(0, rec)
        self._tasks = self._tasks[: self.max_tasks]
        self._save()
        self._write_run_jsonl(rec, provider=provider)
        return rec

    def _write_run_jsonl(self, rec: TaskRecord, provider: str = "") -> None:
        try:
            self.runs_dir.mkdir(parents=True, exist_ok=True)
            out = self.runs_dir / f"{rec.id}.jsonl"
            lines = []
            for st in rec.steps:
                row = {
                    "run_id": rec.id,
                    "ts": rec.created_at,
                    "command": st.action_summary,
                    "mode": rec.mode,
                    "status": st.status,
                    "provider": provider,
                    "see_ms": round(st.timing.see_ms, 1),
                    "send_ms": round(st.timing.send_ms, 1),
                    "think_ms": round(st.timing.think_ms, 1),
                    "act_ms": round(st.timing.act_ms, 1),
                    "app_ms": round(st.timing.app_ms, 1),
                    "check_ms": round(st.timing.check_ms, 1),
                    "total_ms": round(st.timing.total_ms, 1),
                }
                lines.append(json.dumps(row))
            if lines:
                out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception:
            pass

    def tasks(self, query: str = "") -> list[TaskRecord]:
        q = query.strip().lower()
        if not q:
            return list(self._tasks)
        return [t for t in self._tasks if q in t.title.lower() or q in t.answer.lower()]

    def delete_task(self, task_id: str) -> bool:
        """Allow the user to delete an individual task record and its JSONL run trace (§3.G)."""
        tid = str(task_id or "").strip()
        if not tid:
            return False
        before = len(self._tasks)
        self._tasks = [t for t in self._tasks if t.id != tid]
        if len(self._tasks) == before:
            return False
        self._save()
        run_fp = self.runs_dir / f"{tid}.jsonl"
        try:
            run_fp.unlink(missing_ok=True)
        except Exception:
            pass
        return True

    def update_task_note(self, task_id: str, corrected_answer: str) -> bool:
        """Allow the user to inspect and correct a saved task summary (§3.G)."""
        tid = str(task_id or "").strip()
        for idx, t in enumerate(self._tasks):
            if t.id == tid:
                self._tasks[idx].answer = redact_secrets(str(corrected_answer or ""))
                self._save()
                return True
        return False

    def clear(self) -> int:
        """Delete all saved task history and JSONL traces (§3.G)."""
        n = len(self._tasks)
        self._tasks.clear()
        self._save()
        if self.runs_dir.is_dir():
            for fp in self.runs_dir.glob("*.jsonl"):
                try:
                    fp.unlink(missing_ok=True)
                except Exception:
                    pass
        return n

    def purge_older_than(self, max_age_days: float) -> int:
        """Enforce task-history retention window by purging records older than `max_age_days` (§3.E/G)."""
        cutoff_ts = datetime.now(timezone.utc).timestamp() - max(0.0, float(max_age_days)) * 86400.0
        kept: list[TaskRecord] = []
        removed = 0
        for t in self._tasks:
            try:
                created_ts = datetime.fromisoformat(t.created_at).timestamp()
            except Exception:
                created_ts = cutoff_ts + 1.0
            if created_ts < cutoff_ts:
                removed += 1
                try:
                    (self.runs_dir / f"{t.id}.jsonl").unlink(missing_ok=True)
                except Exception:
                    pass
            else:
                kept.append(t)
        if removed:
            self._tasks = kept
            self._save()
        return removed

    def format_replay_table(self, run_id: str | None = None) -> str:
        if not self.runs_dir.exists():
            return "No recorded runs yet."
        files = sorted(self.runs_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
        target = (self.runs_dir / f"{run_id}.jsonl") if run_id else (files[0] if files else None)
        if not target or not target.exists():
            return "No recorded runs found."
        rows = [json.loads(ln) for ln in target.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if not rows:
            return f"Run {target.stem}: no action steps."
        out = [
            f"Run ID: {target.stem} | Actions: {len(rows)}",
            f"{'Command':<28} {'Mode':<9} {'See':>6} {'Send':>6} {'Think':>6} {'Act':>6} {'App':>6} {'Check':>6} {'Total':>7}  Status",
            "-" * 102,
        ]
        for r in rows:
            out.append(
                f"{str(r.get('command', ''))[:28]:<28} {str(r.get('mode', '')):<9} "
                f"{r.get('see_ms', 0):>6.1f} {r.get('send_ms', 0):>6.1f} {r.get('think_ms', 0):>6.1f} "
                f"{r.get('act_ms', 0):>6.1f} {r.get('app_ms', 0):>6.1f} {r.get('check_ms', 0):>6.1f} "
                f"{r.get('total_ms', 0):>7.1f}  {r.get('status', 'ok')}"
            )
        return "\n".join(out)

    @staticmethod
    def format_task_log(rec: TaskRecord) -> str:
        lines = [
            f"Task:   {rec.title}",
            f"ID:     {rec.id} | Mode: {rec.mode} | Status: {rec.status}",
            f"Time:   {rec.created_at}",
        ]
        if rec.answer:
            lines.append(f"\nAnswer:\n{rec.answer}")
        if rec.error:
            lines.append(f"\nError:\n{rec.error}")
        if rec.steps:
            lines.append("\nSteps (6-clock timing ms):")
            for i, s in enumerate(rec.steps, start=1):
                t = s.timing
                lines.append(
                    f"  {i}. [{s.status}] {s.action_summary} "
                    f"(see={t.see_ms:.0f} think={t.think_ms:.0f} act={t.act_ms:.0f} app={t.app_ms:.0f} total={t.total_ms:.0f}ms)"
                )
        return "\n".join(lines)


class AppNotesStore:
    """Per-app rules (max 10 apps, 5 notes each) injected ONLY when that app is active."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (get_data_dir() / "app_notes.json")
        self._notes: dict[str, list[str]] = {}
        self._load()

    def _load(self) -> None:
        try:
            if not self.path.exists():
                return
            self._notes = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            self._notes = {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._notes, indent=2), encoding="utf-8")

    def all_notes(self) -> dict[str, list[str]]:
        return {k: list(v) for k, v in self._notes.items()}

    def add_note(self, app_name: str, note: str) -> None:
        app = app_name.strip().lower()
        clean = redact_secrets(note.strip())
        if not app or not clean:
            raise ValueError("Provide both an app name and a note.")
        if app not in self._notes and len(self._notes) >= 10:
            raise ValueError("Maximum 10 apps reached; remove one first.")
        bucket = self._notes.setdefault(app, [])
        if len(bucket) >= 5:
            raise ValueError(f"Maximum 5 notes reached for {app}.")
        bucket.append(clean)
        self._save()

    def remove_app(self, app_name: str) -> None:
        if self._notes.pop(app_name.strip().lower(), None) is not None:
            self._save()

    def prompt_block(self, active_window: str) -> str:
        low = (active_window or "").lower()
        if not low:
            return ""
        matched: list[str] = []
        for app, lines in self._notes.items():
            if app in low:
                matched.extend(lines)
        if not matched:
            return ""
        return "Per-app rules:\n" + "\n".join(f"- {ln}" for ln in matched)


def build_diagnostic_report(*, version: str, mode: str, model: str, last_error: str = "", log_tail: str = "") -> str:
    keys_present = [k for k in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY") if os.getenv(k)]
    return redact_secrets(
        "\n".join(
            [
                f"=== Chief v{version} Diagnostic Report ===",
                f"OS:       {platform.platform()}",
                f"Python:   {platform.python_version()}",
                f"Mode:     {mode}",
                f"Model:    {model}",
                f"Env Keys: {', '.join(keys_present) or 'none'}",
                f"Error:    {last_error or '(none)'}",
                "--- Log Tail ---",
                log_tail[-4000:] or "(empty)",
            ]
        )
    )
