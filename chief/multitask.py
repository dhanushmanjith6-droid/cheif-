"""CHIEF 5.0 Phase 3 — Hardcore 5-Lane Multitasking Engine, Resource Lock Manager & Task Decomposition.

Guarantees:
- Lanes 1–4 (`research`, `file_ops`, `doc_gen`, `api_bg`) run independent tasks concurrently.
- Lane 5 (`desktop_control`) strictly permits **at most ONE** task at a time to own the global
  physical mouse, keyboard, and foreground window.
- Atomic multi-resource lock manager prevents file write collisions, concurrent Office document edits,
  clipboard clobbering, and browser/database conflicts.
- All 8 pre-launch conflict checks run before dispatching a task; conflicting tasks are safely queued
  in `waiting_for_resource` rather than colliding or failing blindly.
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from .contracts import (
    ExecutionLane,
    ManagedTask,
    ManagedTaskStatus,
    TaskPriority,
)
from .storage import redact_secrets

VALID_TASK_FILTERS: tuple[str, ...] = (
    "all",
    "running",
    "queued",
    "background",
    "waiting_for_approval",
    "waiting_for_resource",
    "needs_attention",
    "completed",
    "failed",
)

DESKTOP_LOCK_RESOURCES: frozenset[str] = frozenset({"desktop", "mouse", "keyboard", "foreground_window"})


def normalize_resource_key(resource: str) -> str:
    raw = str(resource or "").strip()
    if raw.lower().startswith("file:"):
        p = Path(raw[5:]).resolve(strict=False)
        return "file:" + str(p).lower().replace("\\", "/")
    if raw.lower().startswith("db:"):
        p = Path(raw[3:]).resolve(strict=False)
        return "db:" + str(p).lower().replace("\\", "/")
    return raw.lower()


class ResourceLockManager:
    """Atomic multi-resource lock table preventing concurrent desktop or file conflicts."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._owners: dict[str, str] = {}

    def conflicts_for(self, task_id: str, resources: list[str]) -> list[str]:
        keys = [normalize_resource_key(r) for r in resources if str(r).strip()]
        with self._lock:
            return [k for k in keys if (owner := self._owners.get(k)) is not None and owner != task_id]

    def try_acquire(self, task_id: str, resources: list[str]) -> tuple[bool, list[str]]:
        keys = sorted({normalize_resource_key(r) for r in resources if str(r).strip()})
        with self._lock:
            blocked = [k for k in keys if (owner := self._owners.get(k)) is not None and owner != task_id]
            if blocked:
                return False, blocked
            for k in keys:
                self._owners[k] = task_id
            return True, []

    def release(self, task_id: str) -> int:
        with self._lock:
            to_drop = [k for k, owner in self._owners.items() if owner == task_id]
            for k in to_drop:
                self._owners.pop(k, None)
            return len(to_drop)

    def snapshot(self) -> dict[str, str]:
        with self._lock:
            return dict(self._owners)


def _classify_subtask(segment: str) -> tuple[str, ExecutionLane, list[str], TaskPriority]:
    low = segment.lower()
    if any(w in low for w in ("research", "search web", "compare", "look up", "find info")):
        return "Research", ExecutionLane.RESEARCH, ["network:research"], TaskPriority.NORMAL
    if any(w in low for w in ("organize", "downloads", "duplicate", "rename", "move file", "backup", "zip")):
        return "File Organization", ExecutionLane.FILE_OPS, ["file:downloads"], TaskPriority.NORMAL
    if any(w in low for w in ("csv", "validate data", "parse", "analyze data")):
        return "CSV / Data Validation", ExecutionLane.API_BG, [], TaskPriority.NORMAL
    if any(w in low for w in ("powerpoint", "presentation", "slides", "pptx", "deck")):
        return "PowerPoint Creation", ExecutionLane.DOC_GEN, ["office:powerpoint"], TaskPriority.NORMAL
    if any(w in low for w in ("excel", "spreadsheet", "dashboard", "xlsx", "pivot")):
        return "Excel Dashboard", ExecutionLane.DOC_GEN, ["office:excel"], TaskPriority.NORMAL
    if any(w in low for w in ("word", "report", "leave letter", "resume", "docx", "pdf")):
        return "Word Document", ExecutionLane.DOC_GEN, ["office:word"], TaskPriority.NORMAL
    if any(w in low for w in ("click", "type", "open ", "paint", "chrome", "edge", "switch to", "draw")):
        return "Desktop Control", ExecutionLane.DESKTOP_CONTROL, ["desktop", "mouse", "keyboard", "foreground_window"], TaskPriority.HIGH
    return "Background Task", ExecutionLane.API_BG, [], TaskPriority.NORMAL


def decompose_multitask_request(request_text: str) -> list[dict[str, Any]]:
    """Split a compound instruction into parallelizable and dependency-linked task specifications."""
    raw = str(request_text or "").strip()
    if not raw:
        return []
    parts = [p.strip(" .;") for p in re.split(r"\s*(?:,\s*(?:and\s+)?|\band\s+(?:also\s+)?|\bthen\s+|\bwhile(?:\s+you)?\s+)\s*", raw, flags=re.I) if p.strip(" .;")]
    if not parts:
        parts = [raw]

    specs: list[dict[str, Any]] = []
    research_id = ""
    csv_id = ""
    for idx, seg in enumerate(parts, start=1):
        label, lane, res, prio = _classify_subtask(seg)
        tid = f"t{idx}_{uuid.uuid4().hex[:6]}"
        deps: list[str] = []
        low = seg.lower()
        if ("powerpoint" in low or "presentation" in low or "report" in low or "word" in low) and research_id:
            deps.append(research_id)
        if ("excel" in low or "dashboard" in low) and csv_id:
            deps.append(csv_id)
        if lane == ExecutionLane.RESEARCH and not research_id:
            research_id = tid
        if ("csv" in low or "validate" in low) and not csv_id:
            csv_id = tid
        specs.append(
            {
                "task_id": tid,
                "name": f"{label}: {seg[:44]}",
                "description": seg,
                "lane": lane,
                "priority": prio,
                "required_resources": res,
                "dependencies": deps,
            }
        )
    return specs


class MultiTaskManager:
    """5-lane priority scheduler with atomic resource locks, persistence, duplicate detection & live human controls."""

    def __init__(self, *, max_background_workers: int = 4, state_path: str | Path | None = None) -> None:
        self._lock = threading.Lock()
        self._max_bg = max(1, min(8, int(max_background_workers)))
        self._bg_pool = ThreadPoolExecutor(max_workers=self._max_bg, thread_name_prefix="chief-bg")
        self._desk_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="chief-desktop")
        self._locks = ResourceLockManager()
        self._tasks: dict[str, ManagedTask] = {}
        self._runners: dict[str, Callable[[ManagedTask], dict[str, Any]]] = {}
        self._futures: dict[str, Future[Any]] = {}
        self._paused_ids: set[str] = set()
        self._order_hint: dict[str, int] = {}
        self._seq_counter = 0
        self._max_capacity = self._max_bg + 1
        self._state_path = Path(state_path) if state_path is not None else None
        self._recovered_records: list[dict[str, Any]] = []
        if self._state_path is not None:
            self._load_persisted()

    def _persist_locked(self) -> None:
        if self._state_path is None:
            return
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            snap = {
                "saved_at": time.time(),
                "tasks": [t.to_public_dict() for t in self._tasks.values()],
            }
            tmp = self._state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(snap, indent=2), encoding="utf-8")
            tmp.replace(self._state_path)
        except Exception:
            pass

    def _load_persisted(self) -> None:
        if self._state_path is None or not self._state_path.is_file():
            return
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
            self._recovered_records = list(raw.get("tasks") or [])
        except Exception:
            self._recovered_records = []

    def recovered_checkpoints(self) -> list[dict[str, Any]]:
        """Return tasks persisted from a prior session (for safe crash recovery inspection)."""
        return list(self._recovered_records)

    def find_duplicate_active(self, description: str, required_resources: list[str] | None = None) -> ManagedTask | None:
        """Detect an already-active identical task so duplicate work isn't accidentally spawned."""
        norm_desc = " ".join(str(description or "").lower().split())
        norm_res = sorted({normalize_resource_key(r) for r in (required_resources or []) if str(r).strip()})
        with self._lock:
            for t in self._tasks.values():
                if t.status in (ManagedTaskStatus.COMPLETED, ManagedTaskStatus.FAILED, ManagedTaskStatus.CANCELLED):
                    continue
                if " ".join(t.description.lower().split()) == norm_desc and sorted(t.required_resources) == norm_res:
                    return t
        return None

    def submit(
        self,
        *,
        name: str,
        description: str,
        runner_fn: Callable[[ManagedTask], dict[str, Any]],
        lane: ExecutionLane = ExecutionLane.API_BG,
        priority: TaskPriority = TaskPriority.NORMAL,
        dependencies: list[str] | None = None,
        required_resources: list[str] | None = None,
        requires_approval: bool = False,
        task_id: str = "",
    ) -> ManagedTask:
        tid = task_id or f"tsk_{uuid.uuid4().hex[:8]}"
        res = list(required_resources or [])
        if lane == ExecutionLane.DESKTOP_CONTROL:
            for d in DESKTOP_LOCK_RESOURCES:
                if d not in res:
                    res.append(d)
        task = ManagedTask(
            task_id=tid,
            name=redact_secrets(str(name))[:100],
            description=redact_secrets(str(description))[:300],
            lane=lane,
            priority=priority,
            status=(ManagedTaskStatus.WAITING_FOR_APPROVAL if requires_approval else ManagedTaskStatus.QUEUED),
            dependencies=list(dependencies or []),
            required_resources=[normalize_resource_key(r) for r in res if str(r).strip()],
            requires_approval=bool(requires_approval),
        )
        with self._lock:
            self._seq_counter += 1
            self._order_hint[tid] = self._seq_counter
            self._tasks[tid] = task
            self._runners[tid] = runner_fn
            self._persist_locked()
        self.dispatch_ready()
        return task

    def _check_can_launch_locked(self, task: ManagedTask) -> tuple[bool, ManagedTaskStatus, str]:
        """Execute all 8 pre-launch conflict checks."""
        # 1 & 2: Desktop ownership enforced via locks
        # 6: Approval gate
        if task.requires_approval and not task.approval_granted:
            return False, ManagedTaskStatus.WAITING_FOR_APPROVAL, "awaiting_user_approval"
        # Pause check
        if task.task_id in self._paused_ids or task.status == ManagedTaskStatus.PAUSED:
            return False, ManagedTaskStatus.PAUSED, "paused_by_user"
        # 5: Dependency check
        for dep_id in task.dependencies:
            dep = self._tasks.get(dep_id)
            if dep is None or dep.status != ManagedTaskStatus.COMPLETED:
                if dep is not None and dep.status in (ManagedTaskStatus.FAILED, ManagedTaskStatus.CANCELLED, ManagedTaskStatus.BLOCKED):
                    return False, ManagedTaskStatus.BLOCKED, f"dependency_failed:{dep_id}"
                return False, ManagedTaskStatus.QUEUED, f"waiting_dependency:{dep_id}"
        # 8: Resource capacity check
        running_total = sum(1 for t in self._tasks.values() if t.status == ManagedTaskStatus.RUNNING)
        if running_total >= self._max_capacity:
            return False, ManagedTaskStatus.WAITING_FOR_RESOURCE, "lane_capacity_full"
        if task.lane == ExecutionLane.DESKTOP_CONTROL:
            desk_busy = any(t.lane == ExecutionLane.DESKTOP_CONTROL and t.status == ManagedTaskStatus.RUNNING and t.task_id != task.task_id for t in self._tasks.values())
            if desk_busy:
                return False, ManagedTaskStatus.WAITING_FOR_RESOURCE, "desktop_in_use"
        else:
            bg_busy = sum(1 for t in self._tasks.values() if t.lane != ExecutionLane.DESKTOP_CONTROL and t.status == ManagedTaskStatus.RUNNING)
            if bg_busy >= self._max_bg:
                return False, ManagedTaskStatus.WAITING_FOR_RESOURCE, "background_pool_full"
        # 3, 4, 7: File, output path, Office instance & app resource locks
        conflicts = self._locks.conflicts_for(task.task_id, task.required_resources)
        if conflicts:
            return False, ManagedTaskStatus.WAITING_FOR_RESOURCE, f"resource_locked:{','.join(conflicts)}"
        return True, ManagedTaskStatus.RUNNING, ""

    def dispatch_ready(self) -> list[str]:
        launched: list[str] = []
        with self._lock:
            candidates = [
                t
                for t in self._tasks.values()
                if t.status in (ManagedTaskStatus.QUEUED, ManagedTaskStatus.WAITING_FOR_RESOURCE, ManagedTaskStatus.WAITING_FOR_APPROVAL)
            ]
            candidates.sort(key=lambda t: (t.priority.value, self._order_hint.get(t.task_id, 999999), t.task_id))
            for task in candidates:
                ok, next_status, reason = self._check_can_launch_locked(task)
                if not ok:
                    task.status = next_status
                    if reason and (not task.logs or task.logs[-1] != reason):
                        if reason.startswith("resource_locked:"):
                            task.logs.append(f"Resource conflict warning ({reason}) — safely queued.")
                        else:
                            task.logs.append(reason)
                    continue
                got, blocked = self._locks.try_acquire(task.task_id, task.required_resources)
                if not got:
                    task.status = ManagedTaskStatus.WAITING_FOR_RESOURCE
                    task.logs.append(f"Resource conflict warning (resource_locked:{','.join(blocked)}) — safely queued.")
                    continue
                task.status = ManagedTaskStatus.RUNNING
                task.start_time = time.time()
                runner = self._runners[task.task_id]
                pool = self._desk_pool if task.lane == ExecutionLane.DESKTOP_CONTROL else self._bg_pool
                fut = pool.submit(self._run_one, task, runner)
                self._futures[task.task_id] = fut
                launched.append(task.task_id)
            if launched:
                self._persist_locked()
        return launched

    def _run_one(self, task: ManagedTask, runner: Callable[[ManagedTask], dict[str, Any]]) -> None:
        try:
            if task.cancel_token.is_cancelled:
                task.status = ManagedTaskStatus.CANCELLED
                return
            out = runner(task) or {}
            if task.cancel_token.is_cancelled:
                task.status = ManagedTaskStatus.CANCELLED
            elif out.get("ok", True):
                task.progress = 1.0
                task.status = ManagedTaskStatus.COMPLETED
                for f in out.get("output_files") or []:
                    if str(f) not in task.output_files:
                        task.output_files.append(str(f))
                if out.get("summary"):
                    task.logs.append(redact_secrets(str(out["summary"]))[:200])
            else:
                task.status = ManagedTaskStatus.FAILED
                task.error_details = redact_secrets(str(out.get("error") or out.get("summary") or "Task failed"))[:300]
        except Exception as exc:
            if task.cancel_token.is_cancelled:
                task.status = ManagedTaskStatus.CANCELLED
            else:
                task.status = ManagedTaskStatus.FAILED
                task.error_details = redact_secrets(str(exc))[:300]
        finally:
            task.end_time = time.time()
            self._locks.release(task.task_id)
            with self._lock:
                self._persist_locked()
            self.dispatch_ready()

    def pause(self, task_id: str) -> bool:
        with self._lock:
            t = self._tasks.get(task_id)
            if t is None or t.status in (ManagedTaskStatus.COMPLETED, ManagedTaskStatus.FAILED, ManagedTaskStatus.CANCELLED):
                return False
            self._paused_ids.add(task_id)
            if t.status in (ManagedTaskStatus.QUEUED, ManagedTaskStatus.WAITING_FOR_RESOURCE):
                t.status = ManagedTaskStatus.PAUSED
            t.logs.append("paused_by_user")
            return True

    def resume(self, task_id: str) -> bool:
        with self._lock:
            t = self._tasks.get(task_id)
            if t is None:
                return False
            self._paused_ids.discard(task_id)
            if t.status == ManagedTaskStatus.PAUSED:
                t.status = ManagedTaskStatus.QUEUED
            t.logs.append("resumed_by_user")
        self.dispatch_ready()
        return True

    def approve(self, task_id: str) -> bool:
        with self._lock:
            t = self._tasks.get(task_id)
            if t is None:
                return False
            t.approval_granted = True
            if t.status == ManagedTaskStatus.WAITING_FOR_APPROVAL:
                t.status = ManagedTaskStatus.QUEUED
            t.logs.append("approved_by_user")
        self.dispatch_ready()
        return True

    def cancel(self, task_id: str, reason: str = "cancelled_by_user") -> bool:
        with self._lock:
            t = self._tasks.get(task_id)
            if t is None:
                return False
            t.cancel_token.cancel(reason)
            if t.status not in (ManagedTaskStatus.COMPLETED, ManagedTaskStatus.FAILED):
                t.status = ManagedTaskStatus.CANCELLED
                t.end_time = time.time()
            self._locks.release(task_id)
            t.logs.append(reason)
        self.dispatch_ready()
        return True

    def prioritize(self, task_id: str, priority: TaskPriority) -> bool:
        with self._lock:
            t = self._tasks.get(task_id)
            if t is None:
                return False
            t.priority = priority
            t.logs.append(f"priority:{priority.name.lower()}")
            self._persist_locked()
        self.dispatch_ready()
        return True

    def reorder(self, task_id: str, position: int) -> bool:
        """Change relative queue position of a queued/paused task."""
        with self._lock:
            t = self._tasks.get(task_id)
            if t is None:
                return False
            self._order_hint[task_id] = int(position)
            t.logs.append(f"reordered:{int(position)}")
            self._persist_locked()
        self.dispatch_ready()
        return True

    def find_task_by_keyword(self, keyword: str) -> str:
        """Find the best matching active/queued/paused task_id by ID or keyword (e.g. 'research', 'excel')."""
        q = str(keyword or "").strip().lower()
        q = re.sub(r"^(?:the|my)\s+", "", q)
        q = re.sub(r"\s+task$", "", q).strip()
        if not q:
            return ""
        with self._lock:
            if q in self._tasks:
                return q
            for tid, t in self._tasks.items():
                if t.status in (ManagedTaskStatus.COMPLETED, ManagedTaskStatus.FAILED, ManagedTaskStatus.CANCELLED):
                    continue
                if q in tid.lower() or q in t.name.lower() or q in t.description.lower() or q in t.lane.value.lower():
                    return tid
        return ""

    def handle_control_command(self, text: str) -> list[str]:
        """Execute natural-language queue controls ('Pause research, prioritize the Excel task and then resume research')."""
        raw = str(text or "").strip()
        if not raw:
            return []
        clauses = [c.strip(" .;") for c in re.split(r"\s*(?:,\s*(?:and\s+(?:then\s+)?)?|\band\s+(?:then\s+)?|\bthen\s+)\s*", raw, flags=re.I) if c.strip(" .;")]
        outcomes: list[str] = []
        for cl in clauses:
            low = cl.lower()
            if "stop all" in low:
                n = self.stop_all()
                outcomes.append(f"Stopped {n} active/queued task(s).")
            elif "stop current" in low or "stop the current" in low:
                tid = self.stop_current()
                outcomes.append(f"Stopped current task {tid}." if tid else "No running task to stop.")
            elif "what are you doing" in low or "show running" in low or "show my running" in low:
                outcomes.append(self.what_are_you_doing())
            elif "continue with the next task" in low or "continue next task" in low:
                launched = self.dispatch_ready()
                outcomes.append(
                    f"Dispatched next queued task(s): {', '.join(launched)}."
                    if launched
                    else self.what_are_you_doing()
                )
            elif low.startswith("pause "):
                kw = cl[6:].strip()
                tid = self.find_task_by_keyword(kw)
                outcomes.append(f"Paused '{kw}' ({tid})." if (tid and self.pause(tid)) else f"No active task matching '{kw}'.")
            elif low.startswith("resume "):
                kw = cl[7:].strip()
                tid = self.find_task_by_keyword(kw)
                outcomes.append(f"Resumed '{kw}' ({tid})." if (tid and self.resume(tid)) else f"No paused task matching '{kw}'.")
            elif low.startswith("prioritize "):
                kw = cl[11:].strip()
                tid = self.find_task_by_keyword(kw)
                outcomes.append(f"Prioritized '{kw}' ({tid}) to HIGH." if (tid and self.prioritize(tid, TaskPriority.HIGH)) else f"No task matching '{kw}'.")
            elif low.startswith("cancel "):
                kw = cl[7:].strip()
                tid = self.find_task_by_keyword(kw)
                outcomes.append(f"Cancelled '{kw}' ({tid})." if (tid and self.cancel(tid)) else f"No task matching '{kw}'.")
        return outcomes

    def stop_all(self, reason: str = "stop_all") -> int:
        with self._lock:
            ids = [tid for tid, t in self._tasks.items() if t.status not in (ManagedTaskStatus.COMPLETED, ManagedTaskStatus.FAILED, ManagedTaskStatus.CANCELLED)]
        for tid in ids:
            self.cancel(tid, reason=reason)
        return len(ids)

    def stop_current(self) -> str:
        with self._lock:
            active = [t for t in self._tasks.values() if t.status == ManagedTaskStatus.RUNNING]
            active.sort(key=lambda t: (0 if t.lane == ExecutionLane.DESKTOP_CONTROL else 1, -t.start_time))
            target = active[0].task_id if active else ""
        if target:
            self.cancel(target, reason="stop_current")
        return target

    def list_tasks(self, filter_name: str = "all") -> list[dict[str, Any]]:
        f = str(filter_name or "all").strip().lower()
        with self._lock:
            items = list(self._tasks.values())
        items.sort(key=lambda t: (t.priority.value, -(t.start_time or 0.0), t.task_id))

        def _match(t: ManagedTask) -> bool:
            if f == "all":
                return True
            if f == "running":
                return t.status == ManagedTaskStatus.RUNNING
            if f == "queued":
                return t.status == ManagedTaskStatus.QUEUED
            if f == "background":
                return t.lane != ExecutionLane.DESKTOP_CONTROL and t.status in (ManagedTaskStatus.RUNNING, ManagedTaskStatus.QUEUED, ManagedTaskStatus.WAITING_FOR_RESOURCE)
            if f == "waiting_for_approval":
                return t.status == ManagedTaskStatus.WAITING_FOR_APPROVAL
            if f == "waiting_for_resource":
                return t.status == ManagedTaskStatus.WAITING_FOR_RESOURCE
            if f == "needs_attention":
                return t.status in (ManagedTaskStatus.WAITING_FOR_APPROVAL, ManagedTaskStatus.BLOCKED, ManagedTaskStatus.FAILED, ManagedTaskStatus.PAUSED)
            if f == "completed":
                return t.status == ManagedTaskStatus.COMPLETED
            if f == "failed":
                return t.status in (ManagedTaskStatus.FAILED, ManagedTaskStatus.BLOCKED, ManagedTaskStatus.CANCELLED)
            return True

        return [t.to_public_dict() for t in items if _match(t)]

    def what_are_you_doing(self) -> str:
        running = self.list_tasks("running")
        waiting = self.list_tasks("waiting_for_approval")
        if not running and not waiting:
            return "All clear — no active tasks running right now."
        parts = []
        if running:
            parts.append("Running: " + ", ".join(f"{t['name']} ({t['lane']})" for t in running[:4]))
        if waiting:
            parts.append("Waiting for approval: " + ", ".join(t["name"] for t in waiting[:3]))
        return " | ".join(parts)

    def wait_all(self, timeout_s: float = 10.0) -> bool:
        deadline = time.monotonic() + max(0.2, float(timeout_s))
        while time.monotonic() < deadline:
            self.dispatch_ready()
            with self._lock:
                pending = [
                    t for t in self._tasks.values()
                    if t.status in (ManagedTaskStatus.QUEUED, ManagedTaskStatus.RUNNING, ManagedTaskStatus.WAITING_FOR_RESOURCE)
                ]
            if not pending:
                return True
            time.sleep(0.03)
        return False

    def shutdown(self, *, wait: bool = False) -> None:
        self._bg_pool.shutdown(wait=wait, cancel_futures=True)
        self._desk_pool.shutdown(wait=wait, cancel_futures=True)
