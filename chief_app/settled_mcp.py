"""Checklist Item 5 — Settled-Computer Desktop Interaction Layer & MCP Tool Schemas."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .settled_screen import SettledScreenMonitor
from .verifier import ScreenState, VerificationResult, default_expectation_for_action, verify_state

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "settled_observe",
        "description": "Capture the current screen once settled at 20 Hz and return window title + frame size.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "settled_act",
        "description": "Execute a batch of actions with 20 Hz settled-wait and per-step postcondition verification.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "actions": {"type": "array", "items": {"type": "object"}},
                "stop_on_no_change": {"type": "boolean", "default": True},
            },
            "required": ["actions"],
        },
    },
    {
        "name": "settled_verify",
        "description": "Verify an expectation against before/after settled screen states.",
        "inputSchema": {
            "type": "object",
            "properties": {"expectation": {"type": "object"}},
            "required": ["expectation"],
        },
    },
]


@dataclass(frozen=True)
class BatchedActionOutcome:
    ok: bool
    completed_steps: int
    stopped_reason: str
    results: list[dict[str, Any]]


class SettledDesktopLayer:
    """Reusable desktop interaction layer with settled-wait + stop-on-no-change."""

    def __init__(
        self,
        monitor: SettledScreenMonitor | None = None,
        window_title_fn: Callable[[], str] | None = None,
    ) -> None:
        self.monitor = monitor or SettledScreenMonitor()
        self.window_title_fn = window_title_fn or (lambda: "")

    def settled_observe(self) -> ScreenState:
        frame = self.monitor.capture_fn()
        return ScreenState(
            frame=frame,
            window_title=self.window_title_fn(),
            changed_from_before=True,
            changed_rect=(0, 0, frame.width, frame.height),
            frame_size=frame.size,
        )

    def settled_verify(
        self,
        expectation: dict[str, Any],
        before: ScreenState,
        after: ScreenState,
        action: dict[str, Any] | None = None,
    ) -> VerificationResult:
        return verify_state(expectation, before, after, action=action)

    def settled_act(
        self,
        actions: list[dict[str, Any]],
        execute_fn: Callable[[dict[str, Any]], None],
        *,
        stop_on_no_change: bool = True,
        allow_one_retry: bool = True,
        abort_event: Any = None,
    ) -> BatchedActionOutcome:
        results: list[dict[str, Any]] = []
        completed = 0

        for action in actions:
            if abort_event is not None and abort_event.is_set():
                return BatchedActionOutcome(False, completed, "aborted", results)

            before = self.settled_observe()
            execute_fn(action)
            settled = self.monitor.wait_until_settled(before.frame, abort_event=abort_event)
            after = ScreenState(
                frame=settled.frame,
                window_title=self.window_title_fn(),
                changed_from_before=settled.changed_from_before,
                changed_rect=settled.changed_rect,
                frame_size=settled.frame.size,
            )
            expectation = default_expectation_for_action(action)
            ver = self.settled_verify(expectation, before, after, action=action)

            if not ver.ok and allow_one_retry and ver.adjusted_action is not None:
                before_retry = after
                execute_fn(ver.adjusted_action)
                settled_r = self.monitor.wait_until_settled(before_retry.frame, abort_event=abort_event)
                after = ScreenState(
                    frame=settled_r.frame,
                    window_title=self.window_title_fn(),
                    changed_from_before=settled_r.changed_from_before,
                    changed_rect=settled_r.changed_rect,
                    frame_size=settled_r.frame.size,
                )
                ver = self.settled_verify(expectation, before_retry, after, action=ver.adjusted_action)
                settled = settled_r

            results.append(
                {
                    "action": action,
                    "ok": ver.ok,
                    "reason": ver.reason,
                    "changed": settled.changed_from_before,
                    "settled_in_ms": settled.settled_in_ms,
                }
            )
            completed += 1

            if stop_on_no_change and not ver.ok:
                return BatchedActionOutcome(False, completed, ver.reason, results)

        return BatchedActionOutcome(True, completed, "ok", results)
