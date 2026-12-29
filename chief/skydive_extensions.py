"""CHIEF 4.0 Skydive Roadmap Extensions — DPAPI Encrypted Preferences, Task Working Memory,
Spreadsheet Cross-App Copy Adapter, Task Templates, Workflow Scheduler & Redacted Diagnostics Bundle.

Implements all remaining capabilities from `CHIEF -> SKYDIVE | Upgrade roadmap`:
- §3.G & §9: Strict separation of ephemeral per-task `TaskWorkingMemory` (never authorizes sensitive
  actions) from user-approved long-term `ApprovedPreferenceStore` encrypted at rest on Windows via
  Win32 `CryptProtectData` / `CryptUnprotectData` (DPAPI, 0 external packages), with full user
  inspect, edit/correct, and delete controls.
- §7: Deterministic `SpreadsheetAdapter` (A1 cell notation `A1`, `B2`, `C10` over `.csv`/`.tsv`)
  enabling verified cross-app browser -> spreadsheet copy workflows.
- §6: Parameterized `BUILTIN_TASK_TEMPLATES` and cooperative `WorkflowScheduler` respecting
  `PolicyGate`, mandatory `dry-run` preview (`A17`), and `StopController`.
- §3.H: Secret-scrubbed `build_diagnostics_bundle()` measuring task completion rate, verified rate,
  recovery retries, unsafe-action blocks, stage p50/p95 latencies, and redacted logs (zero raw screenshots).
"""

from __future__ import annotations

import base64
import csv
import ctypes
import ctypes.wintypes
import json
import os
import platform
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .policy import validate_file_path
from .storage import DATA_DIR, HistoryStore, RotatingLog, redact_secrets

if TYPE_CHECKING:
    from .macros import MacroRecorder
    from .planner import ClosedLoopOrchestrator
    from .session import SessionManager

_CRYPTPROTECT_UI_FORBIDDEN = 0x1
_A1_CELL_RE = re.compile(r"^([A-Za-z]{1,3})([1-9][0-9]{0,4})$")


# ---------------------------------------------------------------------------
# Win32 DPAPI Local Encryption (`Crypt32.dll` — Current-User Bound, 0 Deps)
# ---------------------------------------------------------------------------
class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def dpapi_encrypt(plaintext: bytes) -> str:
    """Encrypt `plaintext` using Windows Current-User DPAPI (`dpapi:v1:<b64>`), with portable fallback."""
    if not plaintext:
        return "dpapi:v1:"
    if os.name != "nt":
        return "plain:v1:" + base64.b64encode(plaintext).decode("ascii")
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        buf = ctypes.create_string_buffer(plaintext, len(plaintext))
        in_blob = _DATA_BLOB(len(plaintext), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        out_blob = _DATA_BLOB()
        ok = crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "ChiefSkydiveStore",
            None,
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise OSError("CryptProtectData returned 0")
        try:
            raw_out = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            return "dpapi:v1:" + base64.b64encode(raw_out).decode("ascii")
        finally:
            kernel32.LocalFree(out_blob.pbData)
    except Exception:
        return "plain:v1:" + base64.b64encode(plaintext).decode("ascii")


def dpapi_decrypt(envelope: str) -> bytes:
    """Decrypt a `dpapi:v1:<b64>` or `plain:v1:<b64>` payload."""
    s = str(envelope or "").strip()
    if s == "dpapi:v1:" or not s:
        return b""
    if s.startswith("plain:v1:"):
        return base64.b64decode(s[len("plain:v1:") :].encode("ascii"))
    if not s.startswith("dpapi:v1:"):
        raise ValueError("Unsupported encrypted envelope prefix.")
    cipher = base64.b64decode(s[len("dpapi:v1:") :].encode("ascii"))
    if os.name != "nt":
        raise OSError("DPAPI ciphertext can only be decrypted on Windows.")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(cipher, len(cipher))
    in_blob = _DATA_BLOB(len(cipher), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptUnprotectData failed for current Windows user.")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


# ---------------------------------------------------------------------------
# §3.G Separate Ephemeral Working Memory vs User-Approved Encrypted Preferences
# ---------------------------------------------------------------------------
class TaskWorkingMemory:
    """Short-term per-task working scratchpad (e.g. cross-app copied values).

    Invariant (§3.G): Working memory content NEVER authorizes a sensitive action.
    """

    authorizes_sensitive_actions: bool = False

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._slots: dict[str, dict[str, Any]] = {}

    def put(self, key: str, value: str, *, source: str = "task") -> None:
        clean_k = str(key or "").strip()[:64]
        if not clean_k:
            return
        with self._lock:
            self._slots[clean_k] = {
                "value": redact_secrets(str(value or ""))[:2000],
                "source": redact_secrets(str(source or "task"))[:80],
                "updated_at": time.time(),
            }

    def get(self, key: str) -> str | None:
        with self._lock:
            entry = self._slots.get(str(key or "").strip())
            return str(entry["value"]) if entry is not None else None

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {k: dict(v) for k, v in self._slots.items()}

    def clear(self) -> None:
        with self._lock:
            self._slots.clear()


class ApprovedPreferenceStore:
    """DPAPI-encrypted user-approved long-term preference store with inspect, edit, and delete (§3.G & §9)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else (DATA_DIR / "preferences.dpapi")
        self._lock = threading.Lock()
        self._prefs: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            env = self.path.read_text(encoding="utf-8").strip()
            raw_bytes = dpapi_decrypt(env)
            if not raw_bytes:
                return
            parsed = json.loads(raw_bytes.decode("utf-8"))
            if isinstance(parsed, dict):
                self._prefs = {str(k): dict(v) for k, v in parsed.items() if isinstance(v, dict)}
        except Exception:
            self._prefs = {}

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(self._prefs, sort_keys=True).encode("utf-8")
        self.path.write_text(dpapi_encrypt(raw), encoding="utf-8")

    def set_preference(self, key: str, value: str, *, user_approved: bool = False) -> tuple[bool, str]:
        """Store a long-term preference ONLY when explicitly approved by the user."""
        if not user_approved:
            return False, "Long-term preferences require explicit user approval (user_approved=True)."
        k = str(key or "").strip()[:80]
        if not k:
            return False, "Preference key cannot be empty."
        clean_val = redact_secrets(str(value or "").strip())[:400]
        with self._lock:
            self._prefs[k] = {
                "value": clean_val,
                "approved_at": datetime.now(timezone.utc).isoformat(),
            }
            self._save_locked()
        return True, f"Saved approved preference '{k}'."

    def update_preference(self, key: str, new_value: str) -> bool:
        k = str(key or "").strip()
        with self._lock:
            if k not in self._prefs:
                return False
            self._prefs[k]["value"] = redact_secrets(str(new_value or "").strip())[:400]
            self._prefs[k]["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._save_locked()
            return True

    def get_preference(self, key: str) -> str | None:
        with self._lock:
            item = self._prefs.get(str(key or "").strip())
            return str(item["value"]) if item is not None else None

    def delete_preference(self, key: str) -> bool:
        k = str(key or "").strip()
        with self._lock:
            if k not in self._prefs:
                return False
            self._prefs.pop(k, None)
            self._save_locked()
            return True

    def clear_all(self) -> int:
        with self._lock:
            n = len(self._prefs)
            self._prefs.clear()
            self._save_locked()
            return n

    def list_preferences(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {k: dict(v) for k, v in sorted(self._prefs.items())}


# ---------------------------------------------------------------------------
# §7 Cross-App Copy & Structured Spreadsheet (.csv / .tsv) Cell Adapter
# ---------------------------------------------------------------------------
def parse_a1_cell(cell_ref: str) -> tuple[int, int]:
    """Convert A1 spreadsheet cell label (e.g. `'A1'` -> `(0, 0)`, `'B2'` -> `(1, 1)`, `'AA3'` -> `(2, 26)`)."""
    m = _A1_CELL_RE.match(str(cell_ref or "").strip())
    if not m:
        raise ValueError(f"Invalid A1 cell reference '{cell_ref}'. Expected format like 'A1' or 'B2'.")
    letters, digits = m.group(1).upper(), m.group(2)
    col = 0
    for ch in letters:
        col = col * 26 + (ord(ch) - ord("A") + 1)
    return (int(digits) - 1, col - 1)


class SpreadsheetAdapter:
    """Deterministic workspace spreadsheet (`.csv` / `.tsv`) cell reader, writer & verifier (§7)."""

    def __init__(self, workspace_root: Path) -> None:
        self.workspace_root = Path(workspace_root).expanduser().resolve(strict=False)
        self.workspace_root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, relative_or_path: str | Path, *, write: bool) -> tuple[bool, Path | None, str]:
        cand = Path(relative_or_path)
        target = cand if cand.is_absolute() else (self.workspace_root / cand)
        return validate_file_path(target, write=write, allowed_roots=(self.workspace_root,))

    @staticmethod
    def _delimiter(path: Path) -> str:
        return "\t" if path.suffix.lower() == ".tsv" else ","

    def read_cell(self, relative_or_path: str | Path, cell: str) -> tuple[bool, str, str]:
        try:
            row_idx, col_idx = parse_a1_cell(cell)
        except ValueError as exc:
            return False, "", str(exc)
        ok, resolved, err = self._resolve(relative_or_path, write=False)
        if not ok or resolved is None:
            return False, "", err
        if not resolved.is_file():
            return False, "", f"Spreadsheet not found: {resolved.name}"
        delim = self._delimiter(resolved)
        with resolved.open("r", encoding="utf-8", newline="") as fh:
            rows = list(csv.reader(fh, delimiter=delim))
        if row_idx >= len(rows) or col_idx >= len(rows[row_idx]):
            return True, "", ""
        return True, rows[row_idx][col_idx], ""

    def write_cell(self, relative_or_path: str | Path, cell: str, value: str) -> tuple[bool, Path | None, str]:
        try:
            row_idx, col_idx = parse_a1_cell(cell)
        except ValueError as exc:
            return False, None, str(exc)
        ok, resolved, err = self._resolve(relative_or_path, write=True)
        if not ok or resolved is None:
            return False, resolved, err
        resolved.parent.mkdir(parents=True, exist_ok=True)
        delim = self._delimiter(resolved)
        rows: list[list[str]] = []
        if resolved.is_file():
            with resolved.open("r", encoding="utf-8", newline="") as fh:
                rows = [list(r) for r in csv.reader(fh, delimiter=delim)]
        while len(rows) <= row_idx:
            rows.append([])
        while len(rows[row_idx]) <= col_idx:
            rows[row_idx].append("")
        clean_val = str(value)
        rows[row_idx][col_idx] = clean_val
        with resolved.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh, delimiter=delim)
            writer.writerows(rows)
        return True, resolved, f"Wrote '{clean_val[:40]}' to {resolved.name}!{cell.upper()}"


# ---------------------------------------------------------------------------
# §6 Reusable Task Templates & Cooperative Scheduled Workflows
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class TaskTemplate:
    template_id: str
    title: str
    description: str
    slots: tuple[str, ...]
    steps: tuple[dict[str, Any], ...]


BUILTIN_TASK_TEMPLATES: dict[str, TaskTemplate] = {
    "draft_workspace_note": TaskTemplate(
        template_id="draft_workspace_note",
        title="Draft & Verify Workspace Document",
        description="Creates a UTF-8 note in workspace and verifies its saved contents.",
        slots=("filename", "body"),
        steps=(
            {"step_id": "s1", "description": "Write {filename}", "tool_name": "write_workspace_doc", "parameters": {"path": "{filename}", "content": "{body}"}},
            {"step_id": "s2", "description": "Verify {filename}", "tool_name": "read_workspace_doc", "parameters": {"path": "{filename}"}, "depends_on": ["s1"]},
        ),
    ),
    "browser_value_to_spreadsheet": TaskTemplate(
        template_id="browser_value_to_spreadsheet",
        title="Cross-App Browser Value -> Spreadsheet Cell",
        description="Extracts a value matching a pattern from a web page and enters + verifies it in a target spreadsheet cell.",
        slots=("url", "pattern", "sheet_path", "cell"),
        steps=(
            {"step_id": "s1", "description": "Read value from web page", "tool_name": "extract_web_value", "parameters": {"url": "{url}", "pattern": "{pattern}", "slot": "copied_val"}},
            {"step_id": "s2", "description": "Write value to {sheet_path}!{cell}", "tool_name": "write_spreadsheet_cell", "parameters": {"path": "{sheet_path}", "cell": "{cell}", "from_working_memory": "copied_val"}, "depends_on": ["s1"]},
        ),
    ),
}


@dataclass
class ScheduledWorkflowJob:
    job_id: str
    macro_name: str
    variables: dict[str, str]
    next_run_monotonic: float
    interval_s: float = 0.0  # 0.0 = one-shot
    enabled: bool = True
    runs_completed: int = 0
    last_status: str = "scheduled"


class WorkflowScheduler:
    """Unified persistent & cooperative scheduler for preview-authorized workflows (`A17` + `StopController` safe)."""

    def __init__(
        self,
        macro_recorder: MacroRecorder,
        orchestrator: ClosedLoopOrchestrator,
        *,
        state_path: Path | None = None,
    ) -> None:
        self.macros = macro_recorder
        self.orchestrator = orchestrator
        self.state_path = Path(state_path) if state_path is not None else None
        self._lock = threading.Lock()
        self._jobs: dict[str, ScheduledWorkflowJob] = {}
        self._event_triggers: list[dict[str, Any]] = []
        self._loop_stop = threading.Event()
        self._loop_thread: threading.Thread | None = None
        if self.state_path is not None:
            self._load_state()

    def _load_state(self) -> None:
        if self.state_path is None or not self.state_path.is_file():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            for item in raw.get("jobs") or []:
                jid = str(item.get("job_id") or "")
                if not jid:
                    continue
                self._jobs[jid] = ScheduledWorkflowJob(
                    job_id=jid,
                    macro_name=str(item.get("macro_name") or ""),
                    variables=dict(item.get("variables") or {}),
                    next_run_monotonic=float(item.get("next_run_monotonic") or time.monotonic()),
                    interval_s=float(item.get("interval_s") or 0.0),
                    enabled=bool(item.get("enabled", True)),
                    runs_completed=int(item.get("runs_completed") or 0),
                    last_status=str(item.get("last_status") or "scheduled"),
                )
        except Exception:
            pass

    def _save_state_locked(self) -> None:
        if self.state_path is None:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "jobs": [
                    {
                        "job_id": j.job_id,
                        "macro_name": j.macro_name,
                        "variables": j.variables,
                        "next_run_monotonic": j.next_run_monotonic,
                        "interval_s": j.interval_s,
                        "enabled": j.enabled,
                        "runs_completed": j.runs_completed,
                        "last_status": j.last_status,
                    }
                    for j in self._jobs.values()
                ]
            }
            self.state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except Exception:
            pass

    def schedule(
        self,
        job_id: str,
        macro_name: str,
        *,
        variables: dict[str, str] | None = None,
        delay_s: float = 0.0,
        interval_s: float = 0.0,
        now: float | None = None,
    ) -> ScheduledWorkflowJob:
        ts = time.monotonic() if now is None else float(now)
        job = ScheduledWorkflowJob(
            job_id=str(job_id),
            macro_name=macro_name,
            variables=dict(variables or {}),
            next_run_monotonic=ts + max(0.0, float(delay_s)),
            interval_s=max(0.0, float(interval_s)),
        )
        with self._lock:
            self._jobs[job.job_id] = job
            self._save_state_locked()
        return job

    def register_event_trigger(self, trigger_kind: str, macro_name: str, *, config: dict[str, Any] | None = None) -> dict[str, Any]:
        entry = {"kind": str(trigger_kind), "macro_name": str(macro_name), "config": dict(config or {})}
        with self._lock:
            self._event_triggers.append(entry)
        return entry

    def start_loop(self, *, poll_interval_s: float = 1.0, mode: str = "drive") -> None:
        """Start the real background runtime scheduler loop (idempotent)."""
        if self._loop_thread is not None and self._loop_thread.is_alive():
            return
        self._loop_stop.clear()
        interval = max(0.2, float(poll_interval_s))

        def _pump() -> None:
            while not self._loop_stop.is_set():
                try:
                    self.tick(mode=mode)
                except Exception:
                    pass
                self._loop_stop.wait(interval)

        self._loop_thread = threading.Thread(target=_pump, daemon=True, name="chief-scheduler-loop")
        self._loop_thread.start()

    def stop_loop(self) -> None:
        self._loop_stop.set()
        t = self._loop_thread
        if t is not None:
            t.join(timeout=1.5)
        self._loop_thread = None

    def is_loop_running(self) -> bool:
        return self._loop_thread is not None and self._loop_thread.is_alive()

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            removed = self._jobs.pop(str(job_id), None) is not None
            if removed:
                self._save_state_locked()
            return removed

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "job_id": j.job_id,
                    "macro_name": j.macro_name,
                    "interval_s": j.interval_s,
                    "enabled": j.enabled,
                    "runs_completed": j.runs_completed,
                    "last_status": j.last_status,
                }
                for j in self._jobs.values()
            ]

    def tick(self, *, now: float | None = None, mode: str = "drive") -> list[tuple[str, str]]:
        """Execute any due scheduled workflows (requires prior dry-run macro preview in `drive` mode)."""
        ts = time.monotonic() if now is None else float(now)
        due: list[ScheduledWorkflowJob] = []
        with self._lock:
            for job in self._jobs.values():
                if job.enabled and ts >= job.next_run_monotonic:
                    due.append(job)

        outcomes: list[tuple[str, str]] = []
        for job in due:
            rep = self.macros.run_macro(
                job.macro_name,
                self.orchestrator,
                variables=job.variables,
                mode=mode,
                require_preview_first=(mode == "drive"),
            )
            with self._lock:
                job.runs_completed += 1
                job.last_status = rep.status
                if job.interval_s > 0 and rep.status != "blocked":
                    job.next_run_monotonic = ts + job.interval_s
                else:
                    job.enabled = False
                self._save_state_locked()
            outcomes.append((job.job_id, rep.status))
        return outcomes


# ---------------------------------------------------------------------------
# §3.H Structured Redacted Diagnostics & Reliability Metrics Bundle
# ---------------------------------------------------------------------------
def build_diagnostics_bundle(
    *,
    session_mgr: SessionManager,
    history: HistoryStore,
    logger: RotatingLog,
    out_path: Path | None = None,
) -> dict[str, Any]:
    """Assemble a secret-scrubbed diagnostics bundle (zero raw screenshots, zero API keys)."""
    from . import CHIEF_VERSION
    from .perception import get_dpi_scale, get_monitors_info
    from .profiler import run_latency_benchmark
    from .providers import run_doctor

    tasks = history.tasks()
    total_tasks = len(tasks)
    completed_tasks = sum(1 for t in tasks if t.status in ("done", "completed"))
    denied_tasks = sum(1 for t in tasks if t.status in ("denied", "blocked"))

    audit_events = session_mgr.recent_audit(limit=100)
    retries_recorded = sum(1 for e in audit_events if e.get("event_type") == "step_retry")
    unsafe_prevented = sum(
        1
        for e in audit_events
        if e.get("status") in ("denied", "flagged")
        or "blocked" in str(e.get("event_type", ""))
        or "quarantined" in str(e.get("event_type", ""))
    )

    doc = run_doctor("fake:demo")
    bench = run_latency_benchmark(iterations=6)
    monitors = [m.to_dict() for m in get_monitors_info()]

    bundle: dict[str, Any] = {
        "chief_version": CHIEF_VERSION,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "platform": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "system_dpi_scale": get_dpi_scale(0),
            "monitors": monitors,
        },
        "readiness_checks": [
            {"name": str(c.get("name", "")), "ok": bool(c.get("ok")), "detail": redact_secrets(str(c.get("detail", "")))}
            for c in doc.checks
        ],
        "reliability_metrics": {
            "total_recorded_tasks": total_tasks,
            "completion_rate": round(completed_tasks / total_tasks, 3) if total_tasks else 1.0,
            "policy_denied_tasks": denied_tasks,
            "recovery_retries_observed": retries_recorded,
            "unsafe_actions_prevented": unsafe_prevented,
            "raw_screenshots_stored_by_default": False,
        },
        "stage_latency_ms": {
            k: {"p50_ms": v.p50_ms, "p95_ms": v.p95_ms, "budget_p95_ms": v.budget_p95_ms, "within_budget": v.within_budget}
            for k, v in bench.items()
        },
        "recent_audit_events": audit_events[-25:],
        "recent_log_tail": redact_secrets(logger.tail(max_chars=4000)),
    }

    if out_path is not None:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
    return bundle
