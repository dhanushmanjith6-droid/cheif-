"""CHIEF 4.0 Phase 1 — Typed Control-Plane Contracts, State Schemas & Cancellation Tokens.

Defines the strongly-typed data structures required across every layer of CHIEF 4.0:
- Session, Task, PlanStep, DesktopState, TargetRef (with observation TTL / stale check)
- ActionRequest, ActionResult, ApprovalRequest (bound to exact action_id + params + expiry)
- RiskLevel, PermissionScope, ResultTruth, ErrorCode, CancellationToken, AuditEvent
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @property
    def requires_explicit_approval(self) -> bool:
        return self in (RiskLevel.HIGH, RiskLevel.CRITICAL)


class PermissionScope(str, Enum):
    OBSERVE = "observe"
    CONTROL_UI = "control_ui"
    READ_FILES = "read_files"
    WRITE_FILES = "write_files"
    RUN_COMMANDS = "run_commands"
    BROWSER_NET = "browser_net"
    SENSITIVE_ACTION = "sensitive_action"
    SYS_ADMIN = "sys_admin"


DEFAULT_SESSION_SCOPES: frozenset[PermissionScope] = frozenset(
    {
        PermissionScope.OBSERVE,
        PermissionScope.CONTROL_UI,
        PermissionScope.READ_FILES,
        PermissionScope.WRITE_FILES,
        PermissionScope.RUN_COMMANDS,
        PermissionScope.BROWSER_NET,
        PermissionScope.SENSITIVE_ACTION,
    }
)


class ResultTruth(str, Enum):
    VERIFIED = "verified"
    ATTEMPTED_UNVERIFIED = "attempted_unverified"
    PARTIAL = "partial"
    BLOCKED = "blocked"
    FAILED = "failed"
    DRY_RUN = "dry_run"


class ErrorCode(str, Enum):
    NONE = "none"
    TARGET_NOT_FOUND = "target_not_found"
    STALE_STATE = "stale_state"
    PERMISSION_DENIED = "permission_denied"
    APP_NOT_RESPONDING = "app_not_responding"
    TIMEOUT = "timeout"
    NETWORK_ERROR = "network_error"
    AMBIGUOUS_RESULT = "ambiguous_result"
    BLOCKED_BY_POLICY = "blocked_by_policy"
    CANCELLED = "cancelled"
    USER_TAKEOVER = "user_takeover"
    MODEL_ERROR = "model_error"
    PATTERN_UNSUPPORTED = "pattern_unsupported"


class ActionCancelledError(RuntimeError):
    """Raised immediately when a CancellationToken is tripped by Stop or Human Takeover."""

    def __init__(self, reason: str = "cancelled") -> None:
        super().__init__(f"Action cancelled: {reason}")
        self.reason = reason


class CancellationToken:
    """Thread-safe cooperative + preemptive cancellation token (< 1 ms check)."""

    def __init__(self) -> None:
        self._ev = threading.Event()
        self._lock = threading.Lock()
        self._reason: str = ""
        self._cancelled_at: float = 0.0

    @property
    def is_cancelled(self) -> bool:
        return self._ev.is_set()

    @property
    def reason(self) -> str:
        return self._reason

    @property
    def cancelled_at(self) -> float:
        return self._cancelled_at

    def cancel(self, reason: str = "emergency_stop") -> bool:
        with self._lock:
            if self._ev.is_set():
                return False
            self._reason = str(reason or "cancelled")
            self._cancelled_at = time.monotonic()
            self._ev.set()
            return True

    def raise_if_cancelled(self) -> None:
        if self._ev.is_set():
            raise ActionCancelledError(self._reason or "cancelled")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def canonical_params_fingerprint(action_type: str, parameters: dict[str, Any]) -> str:
    """Deterministic SHA-256 fingerprint of action type + externally-relevant parameters."""
    filtered = {
        str(k): v
        for k, v in sorted((parameters or {}).items())
        if not str(k).startswith("_")
    }
    raw = json.dumps({"action_type": str(action_type).lower(), "params": filtered}, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


@dataclass(frozen=True)
class TargetRef:
    """Grounded UI/window target reference with explicit observation timestamp and expiry TTL."""

    name: str
    role: str = ""
    app_id: str = ""
    window_id: int = 0
    automation_id: str = ""
    bounding_box: tuple[int, int, int, int] = (0, 0, 0, 0)
    confidence: float = 1.0
    observed_at: float = field(default_factory=time.monotonic)
    ttl_s: float = 2.5

    @property
    def center(self) -> tuple[int, int]:
        x1, y1, x2, y2 = self.bounding_box
        return ((x1 + x2) // 2, (y1 + y2) // 2)

    def is_stale(self, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else float(now)
        return (ts - self.observed_at) > max(0.05, float(self.ttl_s))


@dataclass
class DesktopState:
    """Timestamped snapshot of the user's visible Windows desktop state (§05.5)."""

    session_id: str
    timestamp: float = field(default_factory=time.monotonic)
    foreground_window: str = ""
    process_name: str = ""
    window_hwnd: int = 0
    monitors: list[dict[str, int]] = field(default_factory=list)
    ui_tree_summary: list[dict[str, Any]] = field(default_factory=list)
    visible_text: str = ""
    screenshot_ref: str = ""
    active_browser_tab: str = ""
    recent_screen_changes: float = 0.0
    exclusions: tuple[str, ...] = ()


@dataclass
class ActionRequest:
    """Typed contract for every computer action before PolicyGate and actuation (§06.4)."""

    action_type: str
    parameters: dict[str, Any] = field(default_factory=dict)
    session_id: str = ""
    task_id: str = ""
    action_id: str = field(default_factory=lambda: new_id("act"))
    target_ref: TargetRef | None = None
    risk_level: RiskLevel = RiskLevel.LOW
    required_scope: PermissionScope = PermissionScope.CONTROL_UI
    preconditions: list[str] = field(default_factory=list)
    expected_postcondition: str = ""
    timeout_ms: int = 8000
    idempotent: bool = False
    cancellable: bool = True
    approval_id: str = ""
    cancel_token: CancellationToken = field(default_factory=CancellationToken)

    def fingerprint(self) -> str:
        return canonical_params_fingerprint(self.action_type, self.parameters)


@dataclass
class ActionResult:
    """Truthful outcome record of an executed, dry-run, or denied action (§06.4 & §16)."""

    action_id: str
    status: str  # "completed" | "verified" | "attempted" | "denied" | "cancelled" | "failed" | "dry-run"
    truth: ResultTruth = ResultTruth.ATTEMPTED_UNVERIFIED
    trace_id: str = field(default_factory=lambda: new_id("trc"))
    started_at: float = field(default_factory=time.monotonic)
    finished_at: float = field(default_factory=time.monotonic)
    target_observed: str = ""
    postcondition_evidence: str = ""
    error_code: ErrorCode = ErrorCode.NONE
    error_message: str = ""
    retryable: bool = False

    @property
    def elapsed_ms(self) -> float:
        return max(0.0, (self.finished_at - self.started_at) * 1000.0)


@dataclass
class ApprovalRequest:
    """Single-use, short-lived, parameter-bound user approval request (§12.6)."""

    action_id: str
    session_id: str
    task_id: str
    operation: str
    target_app: str
    destination: str
    preview: str
    params_fingerprint: str
    risk_level: RiskLevel
    approval_id: str = field(default_factory=lambda: new_id("apr"))
    created_at: float = field(default_factory=time.monotonic)
    expires_at: float = 0.0
    consumed: bool = False
    decision: str = "pending"  # "pending" | "approved" | "declined"

    def __post_init__(self) -> None:
        if self.expires_at <= 0.0:
            self.expires_at = self.created_at + 60.0

    def is_expired(self, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else float(now)
        return ts > self.expires_at

    def matches(self, req: ActionRequest, *, now: float | None = None) -> tuple[bool, str]:
        if self.consumed:
            return False, "Approval was already consumed and cannot be reused."
        if self.decision != "approved":
            return False, f"Approval state is '{self.decision}', not 'approved'."
        if self.is_expired(now):
            return False, "Approval expired; fresh confirmation is required."
        if self.action_id != req.action_id:
            return False, "Approval is bound to a different action ID."
        if self.params_fingerprint != req.fingerprint():
            return False, "Action parameters changed after approval (recipient/path/target mismatch)."
        return True, ""

    def to_public_dict(self) -> dict[str, Any]:
        rem = max(0.0, self.expires_at - time.monotonic())
        return {
            "approval_id": self.approval_id,
            "action_id": self.action_id,
            "task_id": self.task_id,
            "operation": self.operation,
            "target_app": self.target_app,
            "destination": self.destination,
            "preview": self.preview,
            "risk_level": self.risk_level.value,
            "decision": self.decision,
            "expires_in_s": round(rem, 1),
        }


@dataclass
class PlanStep:
    step_id: str
    description: str
    tool_name: str = ""
    dependencies: list[str] = field(default_factory=list)
    risk_level: RiskLevel = RiskLevel.LOW
    preconditions: list[str] = field(default_factory=list)
    postconditions: list[str] = field(default_factory=list)
    status: str = "queued"  # queued | active | verifying | verified | attempted | blocked | failed | cancelled


@dataclass
class TaskState:
    goal: str
    session_id: str
    mode: str = "drive"
    task_id: str = field(default_factory=lambda: new_id("tsk"))
    status: str = "planning"  # planning | acting | verifying | waiting_for_user | interrupted | stopped | completed | failed
    plan_version: int = 1
    steps: list[PlanStep] = field(default_factory=list)
    current_step_idx: int = 0
    current_action_desc: str = ""
    next_action_desc: str = ""
    confidence: float = 1.0
    assumptions: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    time_budget_s: float = 180.0
    created_at: float = field(default_factory=time.monotonic)
    cancel_token: CancellationToken = field(default_factory=CancellationToken)


@dataclass
class AgentSession:
    session_id: str = field(default_factory=lambda: new_id("ses"))
    profile: str = "default"
    input_mode: str = "hybrid"  # voice | text | hybrid
    operational_mode: str = "drive"
    local_only: bool = False
    state: str = "idle"
    permission_grants: set[PermissionScope] = field(default_factory=lambda: set(DEFAULT_SESSION_SCOPES))
    created_at: float = field(default_factory=time.monotonic)


@dataclass
class AuditEvent:
    event_type: str
    session_id: str
    task_id: str = ""
    action_id: str = ""
    trace_id: str = ""
    risk_level: str = "low"
    status: str = ""
    summary: str = ""
    timestamp: float = field(default_factory=time.time)


@dataclass(frozen=True)
class SandboxQuota:
    """Resource and permission bounds for sandboxed terminal/code execution (CHIEF 5.0)."""

    max_wall_s: float = 20.0
    max_output_bytes: int = 262_144
    allow_network: bool = False
    allowed_roots: tuple[str, ...] = ()


@dataclass(frozen=True)
class CheckpointReview:
    """Human-reviewable summary before resuming a persisted task checkpoint (CHIEF 5.0 Phase 7)."""

    task_id: str
    goal: str
    completed_steps: tuple[str, ...]
    pending_steps: tuple[str, ...]
    approval_required_steps: tuple[str, ...]
    expired: bool = False
    safe_to_resume: bool = True
    warning: str = ""


@dataclass(frozen=True)
class AuditChainEntry:
    """Hash-chained tamper-evident audit entry (CHIEF 5.0 Phase 17)."""

    seq: int
    timestamp: float
    event_type: str
    payload: dict[str, Any]
    prev_hash: str
    entry_hash: str


@dataclass(frozen=True)
class SpecialistOutcome:
    """Structured result emitted by a scoped specialist agent before independent verification (CHIEF 5.0 Phase 16)."""

    specialist: str
    ok: bool
    summary: str
    artifacts: tuple[str, ...] = ()
    evidence: dict[str, Any] = field(default_factory=dict)
    verified_by_critic: bool = False
    critic_note: str = ""


class ManagedTaskStatus(str, Enum):
    PENDING = "pending"
    QUEUED = "queued"
    PLANNING = "planning"
    RUNNING = "running"
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    WAITING_FOR_RESOURCE = "waiting_for_resource"
    PAUSED = "paused"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TaskPriority(int, Enum):
    CRITICAL = 0
    HIGH = 1
    NORMAL = 2
    LOW = 3


class ExecutionLane(str, Enum):
    RESEARCH = "research"
    FILE_OPS = "file_ops"
    DOC_GEN = "doc_gen"
    API_BG = "api_bg"
    DESKTOP_CONTROL = "desktop_control"


@dataclass(frozen=True)
class ShadowPlanPreview:
    """Pre-execution dry-run impact preview (Shadow Mode) before running complex tasks."""

    goal: str
    apps_involved: tuple[str, ...]
    expected_file_changes: tuple[str, ...]
    required_permissions: tuple[str, ...]
    dependencies: dict[str, tuple[str, ...]]
    risks: tuple[str, ...]
    estimated_resources: tuple[str, ...]
    step_count: int
    requires_approval: bool
    plan_fingerprint: str


@dataclass
class ManagedTask:
    """Tracked multitasking job across the 5 execution lanes with resource locking & checkpoints."""

    task_id: str
    name: str
    description: str
    lane: ExecutionLane = ExecutionLane.API_BG
    priority: TaskPriority = TaskPriority.NORMAL
    status: ManagedTaskStatus = ManagedTaskStatus.QUEUED
    dependencies: list[str] = field(default_factory=list)
    required_resources: list[str] = field(default_factory=list)
    start_time: float = 0.0
    end_time: float = 0.0
    progress: float = 0.0
    checkpoint: dict[str, Any] = field(default_factory=dict)
    logs: list[str] = field(default_factory=list)
    retry_count: int = 0
    cancel_token: CancellationToken = field(default_factory=CancellationToken)
    output_files: list[str] = field(default_factory=list)
    error_details: str = ""
    requires_approval: bool = False
    approval_granted: bool = False

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "name": self.name,
            "description": self.description,
            "lane": self.lane.value,
            "priority": self.priority.name.lower(),
            "status": self.status.value,
            "dependencies": list(self.dependencies),
            "required_resources": list(self.required_resources),
            "start_time": self.start_time,
            "end_time": self.end_time,
            "progress": round(float(self.progress), 3),
            "retry_count": self.retry_count,
            "output_files": list(self.output_files),
            "error_details": self.error_details,
            "requires_approval": self.requires_approval,
            "approval_granted": self.approval_granted,
            "recent_logs": list(self.logs[-6:]),
        }


@dataclass(frozen=True)
class QualityInspectionReport:
    """Independent Quality Inspector result verified outside the executing agent."""

    target: str
    kind: str  # "pptx" | "xlsx" | "docx" | "pdf" | "download" | "browser" | "file"
    passed: bool
    checks: dict[str, bool] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    issues: tuple[str, ...] = ()
    summary: str = ""
