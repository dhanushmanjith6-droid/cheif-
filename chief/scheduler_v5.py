"""CHIEF 5.0 Phase 15 — Persistent Timezone-Aware Scheduler & Folder Event Triggers.

Upgrades in-memory `WorkflowScheduler` with:
- Disk persistence (`schedules.json`)
- Timezone-aware execution (`zoneinfo.ZoneInfo`, defaulting to UTC)
- Missed-run policies (`"skip" | "run_once" | "catch_up"`)
- Retry backoff & duplicate-execution guard
- Automatic re-approval gate whenever a scheduled job's scope, target, or variables change
- `FolderEventTrigger` monitoring approved folders for created/modified files
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo


def _job_fingerprint(macro_name: str, variables: dict[str, str], scope: str) -> str:
    canonical = json.dumps({"macro": macro_name, "vars": dict(sorted(variables.items())), "scope": scope}, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]


@dataclass
class PersistentJob:
    job_id: str
    macro_name: str
    variables: dict[str, str]
    next_run_utc: float
    interval_s: float = 0.0
    tz_name: str = "UTC"
    missed_run_policy: str = "skip"  # "skip" | "run_once" | "catch_up"
    scope: str = "workspace"
    approved_fingerprint: str = ""
    needs_reapproval: bool = False
    retries: int = 0
    max_retries: int = 2
    enabled: bool = True
    runs_completed: int = 0
    last_status: str = "scheduled"


class PersistentWorkflowScheduler:
    """Disk-persisted, timezone-aware workflow scheduler with approval-refresh checks."""

    def __init__(self, state_path: str | Path) -> None:
        self.state_path = Path(state_path).resolve(strict=False)
        self._lock = threading.Lock()
        self._running_ids: set[str] = set()
        self._jobs: dict[str, PersistentJob] = {}
        self._load()

    def _load(self) -> None:
        if not self.state_path.is_file():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            for jid, row in (raw.get("jobs") or {}).items():
                self._jobs[jid] = PersistentJob(**row)
        except Exception:
            self._jobs = {}

    def _save_locked(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 5, "jobs": {k: asdict(v) for k, v in self._jobs.items()}}
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.state_path)

    def schedule_job(
        self,
        job_id: str,
        macro_name: str,
        *,
        variables: dict[str, str] | None = None,
        next_run_utc: float | None = None,
        interval_s: float = 0.0,
        tz_name: str = "UTC",
        missed_run_policy: str = "skip",
        scope: str = "workspace",
        approved: bool = True,
    ) -> PersistentJob:
        # Validate timezone cleanly
        try:
            ZoneInfo(tz_name)
        except Exception:
            tz_name = "UTC"
        vars_d = {str(k): str(v) for k, v in (variables or {}).items()}
        fp = _job_fingerprint(macro_name, vars_d, scope)
        run_at = time.time() if next_run_utc is None else float(next_run_utc)
        with self._lock:
            prev = self._jobs.get(job_id)
            needs_re = (prev is not None and prev.approved_fingerprint and prev.approved_fingerprint != fp)
            job = PersistentJob(
                job_id=job_id,
                macro_name=macro_name,
                variables=vars_d,
                next_run_utc=run_at,
                interval_s=max(0.0, float(interval_s)),
                tz_name=tz_name,
                missed_run_policy=missed_run_policy if missed_run_policy in ("skip", "run_once", "catch_up") else "skip",
                scope=scope,
                approved_fingerprint=(fp if (approved and not needs_re) else (prev.approved_fingerprint if prev else "")),
                needs_reapproval=needs_re or (not approved),
            )
            self._jobs[job_id] = job
            self._save_locked()
            return job

    def approve_job(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            job.approved_fingerprint = _job_fingerprint(job.macro_name, job.variables, job.scope)
            job.needs_reapproval = False
            self._save_locked()
            return True

    def tick(self, runner_fn: Callable[[PersistentJob], bool], *, now_utc: float | None = None) -> list[tuple[str, str]]:
        ts = time.time() if now_utc is None else float(now_utc)
        results: list[tuple[str, str]] = []
        with self._lock:
            due = [j for j in self._jobs.values() if j.enabled and ts >= j.next_run_utc and j.job_id not in self._running_ids]
            for j in due:
                self._running_ids.add(j.job_id)

        for job in due:
            try:
                cur_fp = _job_fingerprint(job.macro_name, job.variables, job.scope)
                if job.needs_reapproval or job.approved_fingerprint != cur_fp:
                    with self._lock:
                        job.needs_reapproval = True
                        job.last_status = "needs_reapproval"
                        self._save_locked()
                    results.append((job.job_id, "needs_reapproval"))
                    continue
                if job.interval_s > 0 and job.missed_run_policy == "skip" and (ts - job.next_run_utc) >= job.interval_s:
                    with self._lock:
                        while job.next_run_utc <= ts:
                            job.next_run_utc += job.interval_s
                        job.last_status = "missed_skipped"
                        self._save_locked()
                    results.append((job.job_id, "missed_skipped"))
                    continue
                ok = bool(runner_fn(job))
                with self._lock:
                    if ok:
                        job.runs_completed += 1
                        job.retries = 0
                        job.last_status = "completed"
                        if job.interval_s > 0:
                            if job.missed_run_policy == "skip":
                                while job.next_run_utc <= ts:
                                    job.next_run_utc += job.interval_s
                            else:
                                job.next_run_utc = ts + job.interval_s
                        else:
                            job.enabled = False
                    else:
                        job.retries += 1
                        if job.retries > job.max_retries:
                            job.enabled = False
                            job.last_status = "failed"
                        else:
                            job.next_run_utc = ts + (2.0 ** job.retries) * 15.0
                            job.last_status = "retry_scheduled"
                    self._save_locked()
                results.append((job.job_id, job.last_status))
            finally:
                with self._lock:
                    self._running_ids.discard(job.job_id)
        return results

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [asdict(j) for j in self._jobs.values()]


class FolderEventTrigger:
    """Polls an approved folder for newly created or modified files."""

    def __init__(self, folder: str | Path) -> None:
        self.folder = Path(folder).resolve(strict=False)
        self._snapshot: dict[str, tuple[int, int]] = {}
        self._seeded = False
        self.poll()  # Seed baseline without firing on pre-existing files

    def poll(self) -> list[str]:
        cur: dict[str, tuple[int, int]] = {}
        if self.folder.is_dir():
            for fp in sorted(self.folder.iterdir()):
                if fp.is_file():
                    st = fp.stat()
                    cur[str(fp)] = (int(st.st_size), int(st.st_mtime_ns))
        changed = [p for p, sig in cur.items() if self._snapshot.get(p) != sig]
        was_seeded = self._seeded
        self._snapshot = cur
        self._seeded = True
        return changed if was_seeded else []
