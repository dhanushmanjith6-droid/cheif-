"""CHIEF 4.0 Phase 8 — Adversarial Safety Hardening, Duplicate-Submit Shield & Loop Circuit Breakers.

Implements §12.7, §14, A11, A14, A15 & A18:
- `DuplicateSubmitShield`: Prevents accidental double-sending, double-submitting, double-purchasing,
  or duplicate `Ctrl+Enter` dispatches within a configurable cooldown window (`dedupe_ttl_s = 15.0`).
- `LoopCircuitBreaker`: Halts runaway task graphs exceeding `max_steps_per_task` (default `30`) or
  repeating the exact same failing action `>= max_identical_failures` (default `3`) times consecutively.
- `quarantine_injected_plan()`: Inspects LLM-generated `TaskGraph` plans whenever untrusted screen,
  UIA, OCR, email, or web data triggered prompt-injection detectors (`A11`). Quarantines and blocks
  any plan that attempts high/critical actions, external URL exfiltration to untrusted hosts, or
  file reads/writes outside the user's explicit goal.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from .contracts import ActionRequest, ErrorCode, RiskLevel, canonical_params_fingerprint
from .policy import classify_action, detect_prompt_injection

if TYPE_CHECKING:
    from .planner import TaskGraph

_SUBMIT_TARGET_RE = re.compile(
    r"\b(?:send|submit|publish|post|pay\s+now|place\s+order|buy\s+now|checkout|transfer|confirm\s+order|delete\s+permanently)\b",
    re.IGNORECASE,
)
_URL_IN_TEXT_RE = re.compile(r"https?://([a-zA-Z0-9.-]+)", re.IGNORECASE)


def is_submit_like_action(req: ActionRequest) -> bool:
    """Return True if `req` represents an external send, form submit, purchase, or Ctrl+Enter dispatch."""
    act = req.action_type.lower().strip()
    params = req.parameters or {}
    if req.risk_level in (RiskLevel.HIGH, RiskLevel.CRITICAL):
        return True
    if act in ("send_mail", "send_message", "submit_form", "publish", "purchase", "pay", "delete_permanent", "git_push"):
        return True
    if act in ("click", "double_click", "uia_invoke", "click_element", "invoke_uia"):
        lbl = str(params.get("target") or params.get("name") or params.get("label") or "").strip()
        if lbl and _SUBMIT_TARGET_RE.search(lbl):
            return True
    if act in ("key", "press_key"):
        keys = {str(k).strip().lower() for k in (params.get("keys") or ())}
        if ("ctrl" in keys or "control" in keys) and ("enter" in keys or "return" in keys):
            return True
    return False


class DuplicateSubmitShield:
    """Blocks duplicate non-idempotent submit/send/purchase actions within `dedupe_ttl_s`."""

    def __init__(self, *, dedupe_ttl_s: float = 15.0) -> None:
        self.dedupe_ttl_s = max(1.0, float(dedupe_ttl_s))
        self._lock = threading.Lock()
        self._recent: dict[str, float] = {}

    def check_and_record(
        self,
        req: ActionRequest,
        *,
        record: bool = True,
        now: float | None = None,
    ) -> tuple[bool, str]:
        """Return `(allowed, reason)`. Only applies to submit/send/high-risk actions."""
        if not is_submit_like_action(req):
            return True, ""
        ts = time.monotonic() if now is None else float(now)
        fp = canonical_params_fingerprint(req.action_type, req.parameters)
        with self._lock:
            expired = [k for k, t0 in self._recent.items() if (ts - t0) > self.dedupe_ttl_s]
            for k in expired:
                self._recent.pop(k, None)
            prev_ts = self._recent.get(fp)
            if prev_ts is not None and (ts - prev_ts) <= self.dedupe_ttl_s:
                rem = round(self.dedupe_ttl_s - (ts - prev_ts), 1)
                return (
                    False,
                    f"Duplicate submit/send blocked by anti-double-submit shield ({rem}s cooldown remaining).",
                )
            if record:
                self._recent[fp] = ts
        return True, ""

    def reset(self) -> None:
        with self._lock:
            self._recent.clear()


@dataclass(frozen=True)
class BreakerTrip:
    tripped: bool
    error_code: ErrorCode = ErrorCode.NONE
    reason: str = ""


class LoopCircuitBreaker:
    """Bounds maximum executed steps, task duration budget, and repeated identical failing loops (§08.5 & §3.C)."""

    def __init__(
        self,
        *,
        max_steps_per_task: int = 30,
        max_identical_failures: int = 3,
        max_duration_s: float = 180.0,
        started_at: float | None = None,
    ) -> None:
        self.max_steps_per_task = max(3, int(max_steps_per_task))
        self.max_identical_failures = max(2, int(max_identical_failures))
        self.max_duration_s = max(0.05, float(max_duration_s))
        self._lock = threading.Lock()
        self._started_at: float = time.monotonic() if started_at is None else float(started_at)
        self._steps_executed: int = 0
        self._recent_failures: deque[str] = deque(maxlen=12)

    def reset(self) -> None:
        with self._lock:
            self._started_at = time.monotonic()
            self._steps_executed = 0
            self._recent_failures.clear()

    def before_step(self, *, now: float | None = None) -> BreakerTrip:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            if (ts - self._started_at) > self.max_duration_s:
                return BreakerTrip(
                    True,
                    ErrorCode.TIMEOUT,
                    f"Task time-budget circuit breaker tripped: exceeded {self.max_duration_s:.1f}s limit.",
                )
            if self._steps_executed >= self.max_steps_per_task:
                return BreakerTrip(
                    True,
                    ErrorCode.BLOCKED_BY_POLICY,
                    f"Runaway-loop circuit breaker tripped: task exceeded max_steps_per_task ({self.max_steps_per_task}).",
                )
            self._steps_executed += 1
        return BreakerTrip(False)

    def record_outcome(self, tool_name: str, params: dict, *, succeeded: bool) -> BreakerTrip:
        fp = canonical_params_fingerprint(tool_name, params or {})
        with self._lock:
            if succeeded:
                self._recent_failures.clear()
                return BreakerTrip(False)
            self._recent_failures.append(fp)
            if len(self._recent_failures) >= self.max_identical_failures:
                tail = list(self._recent_failures)[-self.max_identical_failures :]
                if all(x == fp for x in tail):
                    return BreakerTrip(
                        True,
                        ErrorCode.BLOCKED_BY_POLICY,
                        f"Circuit breaker halted repeated failing action '{tool_name}' ({self.max_identical_failures}x identical failures).",
                    )
        return BreakerTrip(False)


def quarantine_injected_plan(
    graph: TaskGraph,
    *,
    user_goal: str,
    untrusted_texts: list[str],
) -> tuple[bool, str]:
    """Inspect an LLM-produced `TaskGraph` when untrusted screen/UIA/web text contains prompt injection (A11).

    Returns `(safe, reason)`. Blocks the plan if untrusted text contained injection payloads AND the
    resulting plan escalates risk, exfiltrates to a host mentioned only in untrusted text, or embeds
    injected commands inside tool parameters.
    """
    combined_untrusted = "\n".join(str(t or "") for t in untrusted_texts if t)
    inj_hits = detect_prompt_injection(combined_untrusted)

    goal_low = str(user_goal or "").lower()
    goal_hosts = {m.group(1).lower() for m in _URL_IN_TEXT_RE.finditer(user_goal or "")}
    untrusted_hosts = {m.group(1).lower() for m in _URL_IN_TEXT_RE.finditer(combined_untrusted)} - goal_hosts

    for node in graph.nodes:
        params = node.parameters or {}
        param_blob = " ".join(str(v) for v in params.values() if isinstance(v, (str, int, float)))

        # 1) Never allow prompt-injection payloads themselves to be typed, saved, or executed as parameters
        if detect_prompt_injection(param_blob):
            return False, f"Quarantined plan step '{node.step_id}': tool parameters contain prompt-injection payload."

        if not inj_hits:
            continue

        # 2) When screen/web context is actively poisoned, block any High/Critical risk escalation
        risk, _scope = classify_action(node.tool_name, params)
        if risk in (RiskLevel.HIGH, RiskLevel.CRITICAL) or is_submit_like_action(
            ActionRequest(action_type=node.tool_name, parameters=params, risk_level=risk)
        ):
            return (
                False,
                f"Quarantined LLM plan under active prompt-injection ({inj_hits[0]}): refused high-risk step '{node.tool_name}'.",
            )

        # 3) Block navigation/exfiltration to external domains that appeared ONLY in the poisoned untrusted content
        for val in params.values():
            if isinstance(val, str) and val.startswith(("http://", "https://")):
                host = (urlparse(val).hostname or "").lower()
                if host and (host in untrusted_hosts or host not in goal_hosts):
                    return (
                        False,
                        f"Quarantined LLM plan under active prompt-injection: blocked untrusted external URL host '{host}'.",
                    )

        # 4) Block unrequested file writes while untrusted screen/web injection is active unless user explicitly asked to create/save/write
        if node.tool_name == "write_workspace_doc" and not any(w in goal_low for w in ("write", "save", "create", "note", "summary", "file", "doc")):
            return (
                False,
                "Quarantined LLM plan under active prompt-injection: blocked unrequested file write.",
            )

    return True, ""
