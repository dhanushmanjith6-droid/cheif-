"""CHIEF 4.0 Phase 7 — Crash-Resumable Task Checkpoints & Semantic Macro Recorder.

Implements §08.7, §11.4, A16 & A17:
- `TaskCheckpointStore` (A16): Persists secret-scrubbed step-by-step `TaskGraph` progress to disk
  so interrupted or crashed multi-step tasks resume from the first unfinished step WITHOUT repeating
  already-completed steps (and never auto-re-running an in-flight non-idempotent step unless
  explicitly confirmed by the user).
- `MacroRecorder` (A17): Records reusable **semantic** workflows (`tool_name`, `automation_id` /
  `role` / `target` / `path`, `{variable}` parameter slots, and `expected_postcondition` — stripping
  brittle raw pixel coordinates and secrets). Enforces a **mandatory dry-run preview gate** so a
  macro cannot run in live `drive` mode until its exact expanded parameter fingerprint has been
  previewed in `dry-run`!
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .contracts import ActionRequest, ActionResult, CheckpointReview, ErrorCode, ResultTruth, RiskLevel
from .policy import classify_action
from .safety_hardening import is_submit_like_action
from .planner import OrchestrationReport, TaskGraph, TaskNode
from .storage import DATA_DIR, redact_secrets

if TYPE_CHECKING:
    from .planner import ClosedLoopOrchestrator

_EPHEMERAL_COORD_KEYS: frozenset[str] = frozenset(
    {"_resolved_px", "_resolved_py", "_resolved_source", "_resolved_name", "_approval_id", "target_ref"}
)
_SLOT_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def _sanitize_params_for_disk(params: dict[str, Any], *, strip_raw_xy_when_semantic: bool = False) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    has_semantic = bool(params.get("automation_id") or params.get("target") or params.get("name") or params.get("path"))
    for k, v in (params or {}).items():
        ks = str(k)
        if ks in _EPHEMERAL_COORD_KEYS:
            continue
        if strip_raw_xy_when_semantic and has_semantic and ks in ("x", "y"):
            continue
        if ks.lower() in ("password", "secret", "api_key", "token"):
            continue
        if isinstance(v, str):
            clean[ks] = redact_secrets(v)
        elif isinstance(v, (int, float, bool)) or v is None:
            clean[ks] = v
        elif isinstance(v, (list, tuple)):
            clean[ks] = [redact_secrets(x) if isinstance(x, str) else x for x in v]
        elif isinstance(v, dict):
            clean[ks] = _sanitize_params_for_disk(v, strip_raw_xy_when_semantic=strip_raw_xy_when_semantic)
    return clean


# ---------------------------------------------------------------------------
# Crash-Resumable Task Checkpoints (A16)
# ---------------------------------------------------------------------------
class TaskCheckpointStore:
    """Persists secret-redacted `TaskGraph` execution state for safe crash/interruption resume (A16)."""

    def __init__(self, base_dir: Path | None = None, *, max_age_s: float = 86400.0) -> None:
        self.dir = Path(base_dir) if base_dir is not None else (DATA_DIR / "checkpoints")
        self.dir.mkdir(parents=True, exist_ok=True)
        self.max_age_s = max(5.0, float(max_age_s))

    def path_for(self, task_id: str) -> Path:
        safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", str(task_id or "task"))[:64]
        return self.dir / f"{safe_id}.json"

    def save(self, task_id: str, graph: TaskGraph, *, mode: str = "drive", status: str = "in_progress") -> Path:
        fp = self.path_for(task_id)
        payload = {
            "task_id": task_id,
            "goal": redact_secrets(graph.goal),
            "mode": mode,
            "status": status,
            "plan_version": graph.version,
            "updated_at": time.time(),
            "nodes": [
                {
                    "step_id": n.step_id,
                    "description": redact_secrets(n.description),
                    "tool_name": n.tool_name,
                    "parameters": _sanitize_params_for_disk(n.parameters),
                    "depends_on": list(n.depends_on),
                    "expected_postcondition": n.expected_postcondition,
                    "idempotent": n.idempotent,
                    "max_retries": n.max_retries,
                    "status": n.status,
                    "attempts": n.attempts,
                }
                for n in graph.nodes
            ],
        }
        fp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return fp

    def load_raw(self, task_id: str) -> dict[str, Any] | None:
        fp = self.path_for(task_id)
        if not fp.is_file():
            return None
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def prepare_resumable_graph(
        self,
        task_id: str,
        orchestrator: ClosedLoopOrchestrator,
        *,
        allow_non_idempotent_retry: bool = False,
    ) -> tuple[TaskGraph | None, str]:
        """Reconstruct a `TaskGraph` ready to resume from the first unfinished step without duplicating completed work."""
        data = self.load_raw(task_id)
        if data is None:
            return None, f"Checkpoint '{task_id}' not found."
        updated_at = float(data.get("updated_at") or 0.0)
        if updated_at > 0 and (time.time() - updated_at) > self.max_age_s:
            return None, f"Checkpoint '{task_id}' expired (> {int(self.max_age_s)}s TTL); start a fresh task (§3.G)."

        completed_states = {"verified", "attempted_unverified"}
        nodes: list[TaskNode] = []
        for raw in data.get("nodes") or []:
            tname = str(raw.get("tool_name") or "")
            spec = orchestrator.registry.get(tname)
            is_idemp = raw.get("idempotent")
            if is_idemp is None:
                is_idemp = bool(spec.idempotent) if spec is not None else False

            saved_st = str(raw.get("status") or "queued")
            saved_attempts = int(raw.get("attempts") or 0)

            if saved_st in completed_states:
                # Keep completed steps marked completed so `run_graph()` skips them cleanly (0 re-runs!)
                resumed_st = saved_st
            elif saved_st == "active" and not is_idemp and not allow_non_idempotent_retry:
                return (
                    None,
                    f"Step '{raw.get('step_id')}' ({tname}) was interrupted mid-execution and is non-idempotent; "
                    "review state or pass allow_non_idempotent_retry=True to avoid duplicate input.",
                )
            else:
                resumed_st = "queued"

            nodes.append(
                TaskNode(
                    step_id=str(raw.get("step_id") or ""),
                    description=str(raw.get("description") or tname),
                    tool_name=tname,
                    parameters=dict(raw.get("parameters") or {}),
                    depends_on=list(raw.get("depends_on") or []),
                    expected_postcondition=raw.get("expected_postcondition"),
                    idempotent=is_idemp,
                    max_retries=int(raw.get("max_retries", 1)),
                    status=resumed_st,
                    attempts=saved_attempts if resumed_st in completed_states else 0,
                )
            )

        graph = TaskGraph(
            goal=str(data.get("goal") or ""),
            nodes=nodes,
            version=int(data.get("plan_version") or 1),
        )
        # Phase 7: strip any stale approval IDs from pending HIGH/CRITICAL or submit-like steps so resume requires fresh approval
        for node in graph.nodes:
            if node.status == "queued":
                risk, _sc = classify_action(node.tool_name, node.parameters)
                if risk in (RiskLevel.HIGH, RiskLevel.CRITICAL) or is_submit_like_action(
                    ActionRequest(action_type=node.tool_name, parameters=node.parameters, risk_level=risk)
                ):
                    node.approval_id = ""
        return graph, ""

    def review_checkpoint(self, task_id: str, orchestrator: ClosedLoopOrchestrator) -> CheckpointReview:
        """Build a human-reviewable checkpoint summary before resuming (CHIEF 5.0 Phase 7)."""
        data = self.load_raw(task_id)
        if data is None:
            return CheckpointReview(task_id=task_id, goal="", completed_steps=(), pending_steps=(), approval_required_steps=(), safe_to_resume=False, warning="Checkpoint not found.")
        updated_at = float(data.get("updated_at") or 0.0)
        expired = bool(updated_at > 0 and (time.time() - updated_at) > self.max_age_s)
        done_ids: list[str] = []
        pending_ids: list[str] = []
        apr_ids: list[str] = []
        non_idemp_interrupted = False
        for raw in data.get("nodes") or []:
            sid = str(raw.get("step_id") or "")
            st = str(raw.get("status") or "queued")
            tname = str(raw.get("tool_name") or "")
            params = dict(raw.get("parameters") or {})
            if st in ("verified", "attempted_unverified"):
                done_ids.append(sid)
            else:
                pending_ids.append(sid)
                spec = orchestrator.registry.get(tname)
                is_idemp = raw.get("idempotent")
                if is_idemp is None:
                    is_idemp = bool(spec.idempotent) if spec is not None else False
                if st == "active" and not is_idemp:
                    non_idemp_interrupted = True
                risk, _sc = classify_action(tname, params)
                if risk in (RiskLevel.HIGH, RiskLevel.CRITICAL) or is_submit_like_action(
                    ActionRequest(action_type=tname, parameters=params, risk_level=risk)
                ):
                    apr_ids.append(sid)
        warn = ""
        if expired:
            warn = "Checkpoint expired."
        elif non_idemp_interrupted:
            warn = "Interrupted mid-flight on a non-idempotent step; manual review required."
        elif apr_ids:
            warn = f"Fresh approval required before resuming step(s): {', '.join(apr_ids)}."
        return CheckpointReview(
            task_id=task_id,
            goal=str(data.get("goal") or ""),
            completed_steps=tuple(done_ids),
            pending_steps=tuple(pending_ids),
            approval_required_steps=tuple(apr_ids),
            expired=expired,
            safe_to_resume=(not expired and not non_idemp_interrupted),
            warning=warn,
        )


# ---------------------------------------------------------------------------
# Semantic Reusable Macros with Mandatory Dry-Run Review (A17)
# ---------------------------------------------------------------------------
@dataclass
class MacroStep:
    step_id: str
    description: str
    tool_name: str
    parameters: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    expected_postcondition: Any = None


@dataclass
class MacroDefinition:
    name: str
    description: str
    steps: list[MacroStep] = field(default_factory=list)
    slots: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    last_preview_fingerprint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "slots": list(self.slots),
            "created_at": self.created_at,
            "steps": [
                {
                    "step_id": s.step_id,
                    "description": s.description,
                    "tool_name": s.tool_name,
                    "parameters": s.parameters,
                    "depends_on": s.depends_on,
                    "expected_postcondition": s.expected_postcondition,
                }
                for s in self.steps
            ],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> MacroDefinition:
        steps = [
            MacroStep(
                step_id=str(s.get("step_id") or f"m{i}"),
                description=str(s.get("description") or ""),
                tool_name=str(s.get("tool_name") or ""),
                parameters=dict(s.get("parameters") or {}),
                depends_on=list(s.get("depends_on") or []),
                expected_postcondition=s.get("expected_postcondition"),
            )
            for i, s in enumerate(raw.get("steps") or [], start=1)
        ]
        return cls(
            name=str(raw.get("name") or ""),
            description=str(raw.get("description") or ""),
            steps=steps,
            slots=list(raw.get("slots") or []),
            created_at=float(raw.get("created_at") or time.time()),
        )


def _expand_slots(obj: Any, variables: dict[str, str]) -> Any:
    if isinstance(obj, str):
        return _SLOT_RE.sub(lambda m: str(variables.get(m.group(1), m.group(0))), obj)
    if isinstance(obj, list):
        return [_expand_slots(x, variables) for x in obj]
    if isinstance(obj, dict):
        return {k: _expand_slots(v, variables) for k, v in obj.items()}
    return obj


def _macro_fingerprint(macro: MacroDefinition, variables: dict[str, str]) -> str:
    canonical = json.dumps(
        {"macro": macro.to_dict(), "vars": {str(k): str(v) for k, v in sorted((variables or {}).items())}},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


class MacroRecorder:
    """Records semantic `TaskGraph` runs into parameterized macros and enforces dry-run review before execution (A17)."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.dir = Path(base_dir) if base_dir is not None else (DATA_DIR / "macros")
        self.dir.mkdir(parents=True, exist_ok=True)
        self._macros: dict[str, MacroDefinition] = {}
        self._load_all()

    def _slug(self, name: str) -> str:
        return re.sub(r"[^a-zA-Z0-9_-]", "_", str(name or "").strip().lower()).strip("_")[:48] or "macro"

    def _load_all(self) -> None:
        for fp in sorted(self.dir.glob("*.json")):
            try:
                raw = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("name"):
                    m = MacroDefinition.from_dict(raw)
                    self._macros[self._slug(m.name)] = m
            except Exception:
                continue

    def list_macros(self) -> list[dict[str, Any]]:
        return [self._macros[k].to_dict() for k in sorted(self._macros.keys())]

    def get(self, name: str) -> MacroDefinition | None:
        return self._macros.get(self._slug(name))

    def record_from_graph(
        self,
        name: str,
        graph: TaskGraph,
        *,
        description: str = "",
        parameterize: dict[str, str] | None = None,
    ) -> MacroDefinition:
        """Convert a semantic `TaskGraph` into a reusable macro (stripping raw pixel coords & secrets)."""
        rep_map = {str(lit): f"{{{slot}}}" for slot, lit in (parameterize or {}).items() if str(lit)}
        slots_found: set[str] = set()
        m_steps: list[MacroStep] = []

        def _templatize(val: Any) -> Any:
            if isinstance(val, str):
                out = val
                for lit, tok in rep_map.items():
                    if lit in out:
                        out = out.replace(lit, tok)
                for m in _SLOT_RE.finditer(out):
                    slots_found.add(m.group(1))
                return out
            if isinstance(val, list):
                return [_templatize(x) for x in val]
            if isinstance(val, dict):
                return {k: _templatize(v) for k, v in val.items()}
            return val

        for n in graph.nodes:
            clean_p = _sanitize_params_for_disk(n.parameters, strip_raw_xy_when_semantic=True)
            tmpl_p = _templatize(clean_p)
            tmpl_post = _templatize(n.expected_postcondition)
            m_steps.append(
                MacroStep(
                    step_id=n.step_id,
                    description=_templatize(redact_secrets(n.description)),
                    tool_name=n.tool_name,
                    parameters=tmpl_p,
                    depends_on=list(n.depends_on),
                    expected_postcondition=tmpl_post,
                )
            )

        macro = MacroDefinition(
            name=name.strip(),
            description=description.strip() or redact_secrets(graph.goal),
            steps=m_steps,
            slots=sorted(slots_found),
        )
        slug = self._slug(name)
        self._macros[slug] = macro
        (self.dir / f"{slug}.json").write_text(json.dumps(macro.to_dict(), indent=2), encoding="utf-8")
        return macro

    def build_graph(self, name: str, variables: dict[str, str] | None = None) -> tuple[TaskGraph | None, str]:
        macro = self.get(name)
        if macro is None:
            return None, f"Macro '{name}' not found."
        vars_clean = {str(k): str(v) for k, v in (variables or {}).items()}
        missing = [s for s in macro.slots if s not in vars_clean]
        if missing:
            return None, f"Macro '{name}' missing required slot variable(s): {', '.join(missing)}"

        nodes = [
            TaskNode(
                step_id=s.step_id,
                description=_expand_slots(s.description, vars_clean),
                tool_name=s.tool_name,
                parameters=_expand_slots(s.parameters, vars_clean),
                depends_on=list(s.depends_on),
                expected_postcondition=_expand_slots(s.expected_postcondition, vars_clean),
            )
            for s in macro.steps
        ]
        return TaskGraph(goal=f"macro:{macro.name}", nodes=nodes), ""

    def preview_macro(
        self,
        name: str,
        orchestrator: ClosedLoopOrchestrator,
        *,
        variables: dict[str, str] | None = None,
    ) -> OrchestrationReport:
        """Execute mandatory non-mutating `dry-run` preview and authorize exact parameter fingerprint (A17)."""
        vars_clean = {str(k): str(v) for k, v in (variables or {}).items()}
        graph, err = self.build_graph(name, vars_clean)
        if graph is None:
            return OrchestrationReport(
                ok=False,
                task_id="macro_err",
                goal=f"macro:{name}",
                status="failed",
                truth=ResultTruth.FAILED,
                plan_version=1,
                steps=[],
                summary=err,
                error_code=ErrorCode.AMBIGUOUS_RESULT,
                error_message=err,
            )
        rep = orchestrator.run_graph(graph, mode="dry-run")
        macro = self.get(name)
        if rep.ok and macro is not None:
            macro.last_preview_fingerprint = _macro_fingerprint(macro, vars_clean)
        return rep

    def run_macro(
        self,
        name: str,
        orchestrator: ClosedLoopOrchestrator,
        *,
        variables: dict[str, str] | None = None,
        mode: str = "drive",
        require_preview_first: bool = True,
    ) -> OrchestrationReport:
        """Run a semantic macro, enforcing mandatory prior `dry-run` preview for live `drive` mode (A17)."""
        vars_clean = {str(k): str(v) for k, v in (variables or {}).items()}
        macro = self.get(name)
        if macro is None:
            msg = f"Macro '{name}' not found."
            return OrchestrationReport(
                ok=False,
                task_id="macro_missing",
                goal=f"macro:{name}",
                status="failed",
                truth=ResultTruth.FAILED,
                plan_version=1,
                steps=[],
                summary=msg,
                error_code=ErrorCode.TARGET_NOT_FOUND,
                error_message=msg,
            )

        if mode == "drive" and require_preview_first:
            want_fp = _macro_fingerprint(macro, vars_clean)
            if macro.last_preview_fingerprint != want_fp:
                msg = (
                    f"Macro '{macro.name}' must be previewed in dry-run with identical variables before live execution (A17)."
                )
                orchestrator.registry.context.session_mgr.record_audit(
                    "macro_unpreviewed_blocked",
                    risk_level="medium",
                    status="denied",
                    summary=msg,
                )
                return OrchestrationReport(
                    ok=False,
                    task_id="macro_blocked",
                    goal=f"macro:{macro.name}",
                    status="blocked",
                    truth=ResultTruth.BLOCKED,
                    plan_version=1,
                    steps=[],
                    summary=msg,
                    error_code=ErrorCode.BLOCKED_BY_POLICY,
                    error_message=msg,
                )

        graph, err = self.build_graph(name, vars_clean)
        if graph is None:
            return OrchestrationReport(
                ok=False,
                task_id="macro_err",
                goal=f"macro:{macro.name}",
                status="failed",
                truth=ResultTruth.FAILED,
                plan_version=1,
                steps=[],
                summary=err,
                error_code=ErrorCode.AMBIGUOUS_RESULT,
                error_message=err,
            )
        return orchestrator.run_graph(graph, mode=mode)
