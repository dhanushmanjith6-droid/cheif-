"""CHIEF 4.0 Phase 4 — Typed ToolRegistry, Schema Validation & Policy-Gated Tool Dispatch.

Implements §07:
- Strongly-typed `ToolSpec` catalog covering desktop observation, UIA pattern invocation,
  pointer/keyboard actions, safe workspace document creation/reading, reversible window
  layout control, safe `ms-settings:` deep links, and semantic postcondition verification.
- Impossible-to-bypass `PolicyGate` pre-check and `PostconditionVerifier` post-check on
  every tool invocation.
- Explicit `idempotent` metadata so the Phase 4 `ClosedLoopOrchestrator` never auto-retries
  non-idempotent actions (such as typing text, pressing Enter/Submit, or appending to files).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .browser_pw import PlaywrightBrowserAdapter
from .contracts import (
    ActionRequest,
    ActionResult,
    CancellationToken,
    ErrorCode,
    PermissionScope,
    ResultTruth,
    RiskLevel,
    TargetRef,
)
from .input_broker import InputBroker, SavedWindowPlacement, SettingsAdapter, TextWorkspaceAdapter, WindowLayoutAdapter
from .perception import PerceptionService
from .policy import PolicyGate, classify_action, detect_prompt_injection
from .session import SessionManager
from .skydive_extensions import ApprovedPreferenceStore, SpreadsheetAdapter, TaskWorkingMemory
from .storage import DATA_DIR
from .verifier import PostconditionVerifier


@dataclass
class ToolContext:
    session_mgr: SessionManager
    policy: PolicyGate
    perception: PerceptionService
    broker: InputBroker
    verifier: PostconditionVerifier
    workspace: TextWorkspaceAdapter
    window_layout: WindowLayoutAdapter
    browser: PlaywrightBrowserAdapter | None = None
    spreadsheet: SpreadsheetAdapter | None = None
    working_memory: TaskWorkingMemory = field(default_factory=TaskWorkingMemory)
    preferences: ApprovedPreferenceStore | None = None
    saved_placements: dict[int, SavedWindowPlacement] = field(default_factory=dict)
    app_launcher: Callable[[str], tuple[bool, str]] | None = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    handler: Callable[[ActionRequest, ToolContext], ActionResult]
    required_params: tuple[str, ...] = ()
    optional_params: tuple[str, ...] = ()
    param_types: dict[str, Any] = field(default_factory=dict)
    risk_level: RiskLevel = RiskLevel.LOW
    required_scope: PermissionScope = PermissionScope.CONTROL_UI
    idempotent: bool = False
    mutating: bool = True

    def to_mcp_schema(self) -> dict[str, Any]:
        props: dict[str, dict[str, str]] = {}
        type_names = {
            str: "string",
            int: "integer",
            float: "number",
            bool: "boolean",
            list: "array",
            dict: "object",
        }
        for p in self.required_params + self.optional_params:
            expected = self.param_types.get(p, str)
            if isinstance(expected, tuple):
                t_str = type_names.get(expected[0], "string")
            else:
                t_str = type_names.get(expected, "string")
            props[p] = {"type": t_str}
        return {
            "name": self.name,
            "description": self.description,
            "idempotent": self.idempotent,
            "risk_level": self.risk_level.value,
            "required_scope": self.required_scope.value,
            "inputSchema": {
                "type": "object",
                "properties": props,
                "required": list(self.required_params),
            },
        }


# ---------------------------------------------------------------------------
# Built-in Tool Handlers
# ---------------------------------------------------------------------------
def _handle_observe_desktop(req: ActionRequest, ctx: ToolContext) -> ActionResult:
    t0 = time.monotonic()
    include_shot = bool(req.parameters.get("include_screenshot", False))
    bundle = ctx.perception.observe(include_screenshot=include_shot, include_uia=True, run_ocr="auto")
    fg = bundle.state.foreground_window or "Desktop"
    ctrl_count = len(bundle.uia_snapshot.nodes) if bundle.uia_snapshot else 0
    return ActionResult(
        action_id=req.action_id,
        status="verified",
        truth=ResultTruth.VERIFIED,
        started_at=t0,
        finished_at=time.monotonic(),
        target_observed=fg,
        postcondition_evidence=f"window={fg};controls={ctrl_count}",
    )


def _handle_uia_pattern(action_alias: str) -> Callable[[ActionRequest, ToolContext], ActionResult]:
    def _runner(req: ActionRequest, ctx: ToolContext) -> ActionResult:
        sub_req = ActionRequest(
            action_type=action_alias,
            parameters=dict(req.parameters),
            session_id=req.session_id,
            task_id=req.task_id,
            action_id=req.action_id,
            target_ref=req.target_ref,
            risk_level=req.risk_level,
            required_scope=req.required_scope,
            expected_postcondition=req.expected_postcondition,
            idempotent=req.idempotent,
            approval_id=req.approval_id,
            cancel_token=req.cancel_token,
        )
        return ctx.broker.execute(sub_req)

    return _runner


def _handle_click_element(req: ActionRequest, ctx: ToolContext) -> ActionResult:
    params = dict(req.parameters)
    tref = req.target_ref
    if tref is None and (params.get("automation_id") or params.get("target") or params.get("name")):
        tref = ctx.perception.ground_target(
            str(params.get("target") or params.get("name") or ""),
            role=str(params.get("role") or ""),
            automation_id=str(params.get("automation_id") or ""),
        )
        if tref is None and "x" not in params and "_resolved_px" not in params:
            now = time.monotonic()
            return ActionResult(
                action_id=req.action_id,
                status="failed",
                truth=ResultTruth.FAILED,
                started_at=now,
                finished_at=now,
                error_code=ErrorCode.TARGET_NOT_FOUND,
                error_message=f"Target '{params.get('target') or params.get('automation_id')}' not found in UIA or OCR.",
                retryable=True,
            )
    btn_kind = str(params.get("click_type") or "click").lower()
    act_type = btn_kind if btn_kind in ("click", "double_click", "right_click") else "click"
    if act_type == "click" and "prefer_uia_invoke" not in params:
        params["prefer_uia_invoke"] = bool(params.get("use_invoke", False))
    sub_req = ActionRequest(
        action_type=act_type,
        parameters=params,
        session_id=req.session_id,
        task_id=req.task_id,
        action_id=req.action_id,
        target_ref=tref,
        risk_level=req.risk_level,
        required_scope=req.required_scope,
        approval_id=req.approval_id,
        cancel_token=req.cancel_token,
    )
    return ctx.broker.execute(sub_req)


def _handle_open_target(req: ActionRequest, ctx: ToolContext) -> ActionResult:
    t0 = time.monotonic()
    name = str(req.parameters.get("name") or req.parameters.get("target") or "").strip()
    if not name:
        return ActionResult(
            action_id=req.action_id,
            status="failed",
            truth=ResultTruth.FAILED,
            started_at=t0,
            finished_at=time.monotonic(),
            error_code=ErrorCode.AMBIGUOUS_RESULT,
            error_message="Missing target name to open.",
        )
    if ctx.app_launcher is not None:
        ok, src = ctx.app_launcher(name)
        if not ok:
            return ActionResult(
                action_id=req.action_id,
                status="failed",
                truth=ResultTruth.FAILED,
                started_at=t0,
                finished_at=time.monotonic(),
                target_observed=name,
                error_code=ErrorCode.TARGET_NOT_FOUND,
                error_message=f"Could not launch '{name}' ({src}).",
                retryable=True,
            )
        return ActionResult(
            action_id=req.action_id,
            status="attempted",
            truth=ResultTruth.ATTEMPTED_UNVERIFIED,
            started_at=t0,
            finished_at=time.monotonic(),
            target_observed=name,
            postcondition_evidence=f"launched:{src}",
        )
    return ActionResult(
        action_id=req.action_id,
        status="failed",
        truth=ResultTruth.FAILED,
        started_at=t0,
        finished_at=time.monotonic(),
        error_code=ErrorCode.TARGET_NOT_FOUND,
        error_message="No app_launcher configured in ToolContext.",
    )


def _handle_open_settings(req: ActionRequest, _ctx: ToolContext) -> ActionResult:
    t0 = time.monotonic()
    page = str(req.parameters.get("page") or "").strip()
    ok, msg = SettingsAdapter.open_page(page, dry_run=False)
    if not ok:
        return ActionResult(
            action_id=req.action_id,
            status="failed",
            truth=ResultTruth.FAILED,
            started_at=t0,
            finished_at=time.monotonic(),
            error_code=ErrorCode.TARGET_NOT_FOUND,
            error_message=msg,
        )
    return ActionResult(
        action_id=req.action_id,
        status="attempted",
        truth=ResultTruth.ATTEMPTED_UNVERIFIED,
        started_at=t0,
        finished_at=time.monotonic(),
        target_observed=page,
        postcondition_evidence=msg,
    )


def _handle_write_workspace_doc(req: ActionRequest, ctx: ToolContext) -> ActionResult:
    t0 = time.monotonic()
    rel_path = str(req.parameters.get("path") or "").strip()
    content = str(req.parameters.get("content") or "")
    append = bool(req.parameters.get("append", False))
    ok, resolved, msg = ctx.workspace.write_document(rel_path, content, append=append)
    if not ok or resolved is None:
        return ActionResult(
            action_id=req.action_id,
            status="denied",
            truth=ResultTruth.BLOCKED,
            started_at=t0,
            finished_at=time.monotonic(),
            error_code=ErrorCode.BLOCKED_BY_POLICY,
            error_message=msg,
        )
    # Self-verify written content on disk immediately!
    ok_r, disk_txt, _ = ctx.workspace.read_document(resolved)
    verified = ok_r and (disk_txt.endswith(content) if append else disk_txt == content)
    return ActionResult(
        action_id=req.action_id,
        status="verified" if verified else "attempted",
        truth=ResultTruth.VERIFIED if verified else ResultTruth.ATTEMPTED_UNVERIFIED,
        started_at=t0,
        finished_at=time.monotonic(),
        target_observed=str(resolved),
        postcondition_evidence=f"verified_bytes={len(disk_txt.encode('utf-8'))}" if verified else msg,
    )


def _handle_read_workspace_doc(req: ActionRequest, ctx: ToolContext) -> ActionResult:
    t0 = time.monotonic()
    rel_path = str(req.parameters.get("path") or "").strip()
    ok, content, err = ctx.workspace.read_document(rel_path)
    if not ok:
        is_pol = "Blocked" in err or "outside allowed" in err
        return ActionResult(
            action_id=req.action_id,
            status="denied" if is_pol else "failed",
            truth=ResultTruth.BLOCKED if is_pol else ResultTruth.FAILED,
            started_at=t0,
            finished_at=time.monotonic(),
            error_code=ErrorCode.BLOCKED_BY_POLICY if is_pol else ErrorCode.TARGET_NOT_FOUND,
            error_message=err,
        )
    return ActionResult(
        action_id=req.action_id,
        status="verified",
        truth=ResultTruth.VERIFIED,
        started_at=t0,
        finished_at=time.monotonic(),
        target_observed=rel_path,
        postcondition_evidence=content[:500],
    )


def _handle_arrange_window(req: ActionRequest, ctx: ToolContext) -> ActionResult:
    t0 = time.monotonic()
    hwnd = int(req.parameters.get("hwnd") or 0)
    if not hwnd:
        hwnd = ctx.perception._window_fn().hwnd
    x = int(req.parameters.get("x", 0))
    y = int(req.parameters.get("y", 0))
    w = int(req.parameters.get("width", 960))
    h = int(req.parameters.get("height", 720))
    if hwnd and hwnd not in ctx.saved_placements:
        snap = ctx.window_layout.snapshot_placement(hwnd)
        if snap is not None:
            ctx.saved_placements[hwnd] = snap
    ok = ctx.window_layout.move_resize(hwnd, x, y, w, h)
    if not ok:
        return ActionResult(
            action_id=req.action_id,
            status="failed",
            truth=ResultTruth.FAILED,
            started_at=t0,
            finished_at=time.monotonic(),
            error_code=ErrorCode.TARGET_NOT_FOUND,
            error_message=f"Could not move/resize window hwnd={hwnd}.",
        )
    obs_bounds = ctx.window_layout.get_bounds(hwnd)
    return ActionResult(
        action_id=req.action_id,
        status="verified" if obs_bounds is not None else "attempted",
        truth=ResultTruth.VERIFIED if obs_bounds is not None else ResultTruth.ATTEMPTED_UNVERIFIED,
        started_at=t0,
        finished_at=time.monotonic(),
        target_observed=f"hwnd:{hwnd}",
        postcondition_evidence=f"bounds={obs_bounds}",
    )


def _handle_restore_window(req: ActionRequest, ctx: ToolContext) -> ActionResult:
    t0 = time.monotonic()
    hwnd = int(req.parameters.get("hwnd") or 0)
    saved = ctx.saved_placements.get(hwnd)
    if saved is None:
        return ActionResult(
            action_id=req.action_id,
            status="failed",
            truth=ResultTruth.FAILED,
            started_at=t0,
            finished_at=time.monotonic(),
            error_code=ErrorCode.TARGET_NOT_FOUND,
            error_message=f"No saved placement recorded for hwnd={hwnd}.",
        )
    ok = ctx.window_layout.restore(saved)
    return ActionResult(
        action_id=req.action_id,
        status="verified" if ok else "failed",
        truth=ResultTruth.VERIFIED if ok else ResultTruth.FAILED,
        started_at=t0,
        finished_at=time.monotonic(),
        target_observed=f"hwnd:{hwnd}",
        postcondition_evidence=f"restored={saved.bounds}",
        error_code=ErrorCode.NONE if ok else ErrorCode.APP_NOT_RESPONDING,
    )


def _handle_verify_postcondition(req: ActionRequest, ctx: ToolContext) -> ActionResult:
    t0 = time.monotonic()
    spec = req.parameters.get("spec") or req.expected_postcondition
    timeout_ms = int(req.parameters.get("timeout_ms", 1600))
    out = ctx.verifier.verify(spec, timeout_ms=timeout_ms, cancel_token=req.cancel_token)
    return ActionResult(
        action_id=req.action_id,
        status="verified" if out.verified else "failed",
        truth=out.truth,
        started_at=t0,
        finished_at=time.monotonic(),
        postcondition_evidence=out.evidence,
        error_code=out.error_code,
        error_message="" if out.verified else out.evidence,
        retryable=out.error_code in (ErrorCode.TARGET_NOT_FOUND, ErrorCode.TIMEOUT),
    )


def _handle_browser_extract_cited(req: ActionRequest, ctx: ToolContext) -> ActionResult:
    t0 = time.monotonic()
    pw = ctx.browser or PlaywrightBrowserAdapter(ctx.session_mgr)
    url = str(req.parameters.get("url") or "").strip()
    save_as = str(req.parameters.get("save_path") or "").strip()
    ext = pw.extract_cited_section(url, max_bullets=int(req.parameters.get("max_bullets", 6)))
    if not ext.ok:
        st = "denied" if ext.error_code == ErrorCode.BLOCKED_BY_POLICY else "failed"
        tr = ResultTruth.BLOCKED if ext.error_code == ErrorCode.BLOCKED_BY_POLICY else ResultTruth.FAILED
        return ActionResult(
            action_id=req.action_id,
            status=st,
            truth=tr,
            started_at=t0,
            finished_at=time.monotonic(),
            error_code=ext.error_code,
            error_message=ext.error_message,
        )
    if save_as:
        ok_w, resolved, msg_w = ctx.workspace.write_document(save_as, ext.markdown_note)
        if not ok_w or resolved is None:
            return ActionResult(
                action_id=req.action_id,
                status="denied",
                truth=ResultTruth.BLOCKED,
                started_at=t0,
                finished_at=time.monotonic(),
                error_code=ErrorCode.BLOCKED_BY_POLICY,
                error_message=msg_w,
            )
        return ActionResult(
            action_id=req.action_id,
            status="verified",
            truth=ResultTruth.VERIFIED,
            started_at=t0,
            finished_at=time.monotonic(),
            target_observed=str(resolved),
            postcondition_evidence=f"cited_note_saved:{ext.domain}:{resolved.name}",
        )
    return ActionResult(
        action_id=req.action_id,
        status="verified",
        truth=ResultTruth.VERIFIED,
        started_at=t0,
        finished_at=time.monotonic(),
        target_observed=ext.title,
        postcondition_evidence=ext.markdown_note[:500],
    )


def _handle_extract_web_value(req: ActionRequest, ctx: ToolContext) -> ActionResult:
    """Extract a matching value from a browser page into short-term `TaskWorkingMemory` (§7 Cross-app copy)."""
    t0 = time.monotonic()
    pw = ctx.browser or PlaywrightBrowserAdapter(ctx.session_mgr)
    url = str(req.parameters.get("url") or "").strip()
    pattern = str(req.parameters.get("pattern") or "").strip()
    slot = str(req.parameters.get("slot") or "copied_value").strip()

    if url:
        nav = pw.navigate(url)
        if nav.status in ("denied", "failed"):
            return nav
    drv, err = pw._get_driver()
    if drv is None:
        return ActionResult(action_id=req.action_id, status="failed", truth=ResultTruth.FAILED, started_at=t0, finished_at=time.monotonic(), error_code=ErrorCode.TARGET_NOT_FOUND, error_message=err)

    raw_body = drv.extract_text()
    safe_lines = [ln.strip() for ln in raw_body.splitlines() if ln.strip() and not detect_prompt_injection(ln)]
    clean_body = "\n".join(safe_lines)

    extracted = ""
    if pattern:
        try:
            m = re.search(pattern, clean_body, re.IGNORECASE)
            if m:
                extracted = (m.group(1) if m.lastindex else m.group(0)).strip()
        except re.error as exc:
            return ActionResult(action_id=req.action_id, status="failed", truth=ResultTruth.FAILED, started_at=t0, finished_at=time.monotonic(), error_code=ErrorCode.AMBIGUOUS_RESULT, error_message=f"Invalid regex pattern: {exc}")
    else:
        extracted = safe_lines[0][:200] if safe_lines else ""

    if not extracted:
        return ActionResult(
            action_id=req.action_id,
            status="failed",
            truth=ResultTruth.FAILED,
            started_at=t0,
            finished_at=time.monotonic(),
            error_code=ErrorCode.TARGET_NOT_FOUND,
            error_message=f"No value matching '{pattern}' found on web page.",
        )

    ctx.working_memory.put(slot, extracted, source=drv.current_url() or url or "web_page")
    return ActionResult(
        action_id=req.action_id,
        status="verified",
        truth=ResultTruth.VERIFIED,
        started_at=t0,
        finished_at=time.monotonic(),
        target_observed=f"working_memory[{slot}]",
        postcondition_evidence=f"{slot}={extracted}",
    )


def _handle_write_spreadsheet_cell(req: ActionRequest, ctx: ToolContext) -> ActionResult:
    """Write a literal or `TaskWorkingMemory` value into a target `.csv`/`.tsv` cell and verify on disk (§7)."""
    t0 = time.monotonic()
    sheet = ctx.spreadsheet or SpreadsheetAdapter(ctx.workspace.workspace_root)
    rel_path = str(req.parameters.get("path") or "").strip()
    cell = str(req.parameters.get("cell") or "").strip()
    mem_slot = str(req.parameters.get("from_working_memory") or "").strip()

    if mem_slot:
        val = ctx.working_memory.get(mem_slot)
        if val is None:
            return ActionResult(
                action_id=req.action_id,
                status="failed",
                truth=ResultTruth.FAILED,
                started_at=t0,
                finished_at=time.monotonic(),
                error_code=ErrorCode.TARGET_NOT_FOUND,
                error_message=f"Working memory slot '{mem_slot}' is empty.",
            )
    else:
        val = str(req.parameters.get("value") or "")

    ok_w, resolved, msg = sheet.write_cell(rel_path, cell, val)
    if not ok_w or resolved is None:
        is_pol = "Blocked" in msg or "outside allowed" in msg
        return ActionResult(
            action_id=req.action_id,
            status="denied" if is_pol else "failed",
            truth=ResultTruth.BLOCKED if is_pol else ResultTruth.FAILED,
            started_at=t0,
            finished_at=time.monotonic(),
            error_code=ErrorCode.BLOCKED_BY_POLICY if is_pol else ErrorCode.AMBIGUOUS_RESULT,
            error_message=msg,
        )

    ok_r, disk_val, _ = sheet.read_cell(resolved, cell)
    verified = ok_r and (disk_val == val)
    return ActionResult(
        action_id=req.action_id,
        status="verified" if verified else "failed",
        truth=ResultTruth.VERIFIED if verified else ResultTruth.FAILED,
        started_at=t0,
        finished_at=time.monotonic(),
        target_observed=f"{resolved.name}!{cell.upper()}",
        postcondition_evidence=f"{cell.upper()}={disk_val}",
        error_code=ErrorCode.NONE if verified else ErrorCode.AMBIGUOUS_RESULT,
    )


def _handle_read_spreadsheet_cell(req: ActionRequest, ctx: ToolContext) -> ActionResult:
    t0 = time.monotonic()
    sheet = ctx.spreadsheet or SpreadsheetAdapter(ctx.workspace.workspace_root)
    rel_path = str(req.parameters.get("path") or "").strip()
    cell = str(req.parameters.get("cell") or "").strip()
    ok_r, val, err = sheet.read_cell(rel_path, cell)
    if not ok_r:
        is_pol = "Blocked" in err or "outside allowed" in err
        return ActionResult(
            action_id=req.action_id,
            status="denied" if is_pol else "failed",
            truth=ResultTruth.BLOCKED if is_pol else ResultTruth.FAILED,
            started_at=t0,
            finished_at=time.monotonic(),
            error_code=ErrorCode.BLOCKED_BY_POLICY if is_pol else ErrorCode.TARGET_NOT_FOUND,
            error_message=err,
        )
    slot = str(req.parameters.get("save_to_slot") or "").strip()
    if slot:
        ctx.working_memory.put(slot, val, source=f"{rel_path}!{cell.upper()}")
    return ActionResult(
        action_id=req.action_id,
        status="verified",
        truth=ResultTruth.VERIFIED,
        started_at=t0,
        finished_at=time.monotonic(),
        target_observed=f"{rel_path}!{cell.upper()}",
        postcondition_evidence=val,
    )


# ---------------------------------------------------------------------------
# ToolRegistry
# ---------------------------------------------------------------------------
class ToolRegistry:
    """Central typed tool catalog enforcing schema checks, PolicyGate, and postconditions (§07)."""

    def __init__(self, context: ToolContext) -> None:
        self.context = context
        self._tools: dict[str, ToolSpec] = {}
        self._register_defaults()

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(str(name or "").strip())

    def names(self) -> list[str]:
        return sorted(self._tools.keys())

    def list_schemas(self) -> list[dict[str, Any]]:
        return [self._tools[k].to_mcp_schema() for k in self.names()]

    def validate_call(self, name: str, params: dict[str, Any] | None) -> tuple[bool, str]:
        spec = self.get(name)
        if spec is None:
            return False, f"Unknown tool '{name}'."
        p = params or {}
        if not isinstance(p, dict):
            return False, f"Tool '{name}' parameters must be a JSON object."
        for req_key in spec.required_params:
            if req_key not in p or p[req_key] is None or (isinstance(p[req_key], str) and not p[req_key].strip() and req_key != "content"):
                return False, f"Tool '{name}' missing required parameter '{req_key}'."
        for key, val in p.items():
            if val is None or key not in spec.param_types:
                continue
            expected = spec.param_types[key]
            # In Python `bool` is a subclass of `int`; guard against bool passing for int!
            if expected is int and isinstance(val, bool):
                return False, f"Parameter '{key}' for '{name}' must be int, got bool."
            if not isinstance(val, expected):
                return False, f"Parameter '{key}' for '{name}' has invalid type {type(val).__name__}."
        return True, ""

    def invoke(
        self,
        name: str,
        params: dict[str, Any] | None = None,
        *,
        mode: str = "drive",
        task_id: str = "",
        approval_id: str = "",
        target_ref: TargetRef | None = None,
        expected_postcondition: Any = None,
        cancel_token: CancellationToken | None = None,
    ) -> ActionResult:
        t0 = time.monotonic()
        clean_params = dict(params or {})
        ok_schema, schema_err = self.validate_call(name, clean_params)
        if not ok_schema:
            return ActionResult(
                action_id=f"invalid_{name}",
                status="failed",
                truth=ResultTruth.FAILED,
                started_at=t0,
                finished_at=time.monotonic(),
                error_code=ErrorCode.AMBIGUOUS_RESULT,
                error_message=schema_err,
            )

        spec = self._tools[name]
        # Map tool name to PolicyGate canonical action class for risk/scope evaluation
        policy_action_map = {
            "observe_desktop": "observe",
            "click_element": str(clean_params.get("click_type") or "click"),
            "invoke_uia": "uia_invoke",
            "set_value": "set_value",
            "toggle_uia": "toggle",
            "select_uia_item": "select_item",
            "type_text": "type",
            "press_key": "key",
            "scroll_view": "scroll",
            "drag_path": "drag",
            "open_target": "open",
            "open_settings": "open",
            "write_workspace_doc": "write_file",
            "read_workspace_doc": "read_file",
            "arrange_window": "move_window",
            "restore_window": "move_window",
            "verify_postcondition": "observe",
            "browser_extract_cited": "open",
            "extract_web_value": "open",
            "write_spreadsheet_cell": "write_file",
            "read_spreadsheet_cell": "read_file",
        }
        pol_act = policy_action_map.get(name, name)
        dyn_risk, dyn_scope = classify_action(pol_act, clean_params)
        final_risk = dyn_risk if dyn_risk.requires_explicit_approval else max((spec.risk_level, dyn_risk), key=lambda r: ("low", "medium", "high", "critical").index(r.value))
        is_idemp = bool(spec.idempotent) and not final_risk.requires_explicit_approval
        if name == "write_workspace_doc" and clean_params.get("append"):
            is_idemp = False

        tok = cancel_token or CancellationToken()
        req = ActionRequest(
            action_type=pol_act,
            parameters=clean_params,
            session_id=self.context.session_mgr.session.session_id,
            task_id=task_id,
            target_ref=target_ref,
            risk_level=final_risk,
            required_scope=spec.required_scope if spec.required_scope != PermissionScope.CONTROL_UI else dyn_scope,
            expected_postcondition=str(expected_postcondition or ""),
            idempotent=is_idemp,
            approval_id=approval_id,
            cancel_token=tok,
        )

        # Central PolicyGate check (impossible to bypass!)
        dec = self.context.policy.evaluate(req, mode=mode)
        if not dec.allowed:
            return ActionResult(
                action_id=req.action_id,
                status="denied",
                truth=ResultTruth.BLOCKED,
                started_at=t0,
                finished_at=time.monotonic(),
                error_code=dec.error_code,
                error_message=dec.reason,
                retryable=False,
            )

        # Dry-run / guide modes never mutate OS or disk state
        if mode in ("dry-run", "guide") and spec.mutating:
            res_dry = ActionResult(
                action_id=req.action_id,
                status=mode,
                truth=ResultTruth.DRY_RUN,
                started_at=t0,
                finished_at=time.monotonic(),
                target_observed=str(clean_params.get("target") or clean_params.get("path") or clean_params.get("name") or name),
                postcondition_evidence=f"[{mode}] planned {name}",
            )
            self.context.session_mgr.record_audit(
                "tool_planned",
                task_id=task_id,
                action_id=req.action_id,
                trace_id=res_dry.trace_id,
                risk_level=final_risk.value,
                status=mode,
                summary=f"{name} ({mode})",
            )
            return res_dry

        res = spec.handler(req, self.context)
        if res.status in ("denied", "cancelled", "failed"):
            self.context.session_mgr.record_audit(
                f"tool_{res.status}",
                task_id=task_id,
                action_id=req.action_id,
                trace_id=res.trace_id,
                risk_level=final_risk.value,
                status=res.status,
                summary=f"{name}: {res.error_message}",
            )
            return res

        # Optional postcondition verification upgrade
        if expected_postcondition:
            ver = self.context.verifier.verify(
                expected_postcondition,
                window_hwnd=int(clean_params.get("hwnd") or 0),
                timeout_ms=int(clean_params.get("verify_timeout_ms", 1600)),
                cancel_token=tok,
            )
            if not ver.verified:
                fail_res = ActionResult(
                    action_id=req.action_id,
                    status="cancelled" if ver.error_code == ErrorCode.CANCELLED else "failed",
                    truth=ResultTruth.FAILED,
                    started_at=t0,
                    finished_at=time.monotonic(),
                    target_observed=res.target_observed,
                    postcondition_evidence=ver.evidence,
                    error_code=ver.error_code,
                    error_message=f"Postcondition failed for {name}: {ver.evidence}",
                    retryable=is_idemp and ver.error_code in (ErrorCode.TARGET_NOT_FOUND, ErrorCode.TIMEOUT, ErrorCode.STALE_STATE),
                )
                self.context.session_mgr.record_audit(
                    "tool_postcondition_failed",
                    task_id=task_id,
                    action_id=req.action_id,
                    trace_id=fail_res.trace_id,
                    risk_level=final_risk.value,
                    status="failed",
                    summary=fail_res.error_message,
                )
                return fail_res
            res = ActionResult(
                action_id=req.action_id,
                status="verified",
                truth=ResultTruth.VERIFIED,
                trace_id=res.trace_id,
                started_at=t0,
                finished_at=time.monotonic(),
                target_observed=res.target_observed,
                postcondition_evidence=ver.evidence,
            )

        self.context.session_mgr.record_audit(
            "tool_executed",
            task_id=task_id,
            action_id=req.action_id,
            trace_id=res.trace_id,
            risk_level=final_risk.value,
            status=res.status,
            summary=f"{name} -> {res.truth.value}",
        )
        return res

    def _register_defaults(self) -> None:
        self.register(
            ToolSpec(
                name="observe_desktop",
                description="Capture timestamped DesktopState, foreground window, and semantic UIA control tree.",
                handler=_handle_observe_desktop,
                optional_params=("include_screenshot",),
                param_types={"include_screenshot": bool},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.OBSERVE,
                idempotent=True,
                mutating=False,
            )
        )
        self.register(
            ToolSpec(
                name="invoke_uia",
                description="Invoke a Windows UI Automation control via native InvokePattern without moving cursor.",
                handler=_handle_uia_pattern("uia_invoke"),
                optional_params=("automation_id", "target", "name", "role"),
                param_types={"automation_id": str, "target": str, "name": str, "role": str},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.CONTROL_UI,
                idempotent=True,
            )
        )
        self.register(
            ToolSpec(
                name="set_value",
                description="Set text/value on a UIA control via ValuePattern (blocks password controls).",
                handler=_handle_uia_pattern("set_value"),
                required_params=("value",),
                optional_params=("automation_id", "target", "name", "role"),
                param_types={"value": str, "automation_id": str, "target": str, "name": str, "role": str},
                risk_level=RiskLevel.MEDIUM,
                required_scope=PermissionScope.CONTROL_UI,
                idempotent=True,
            )
        )
        self.register(
            ToolSpec(
                name="toggle_uia",
                description="Toggle a checkbox or switch via UIA TogglePattern.",
                handler=_handle_uia_pattern("toggle"),
                optional_params=("automation_id", "target", "name", "role"),
                param_types={"automation_id": str, "target": str, "name": str, "role": str},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.CONTROL_UI,
                idempotent=False,
            )
        )
        self.register(
            ToolSpec(
                name="select_uia_item",
                description="Select a list/tab/radio item via UIA SelectionItemPattern.",
                handler=_handle_uia_pattern("select_item"),
                optional_params=("automation_id", "target", "name", "role"),
                param_types={"automation_id": str, "target": str, "name": str, "role": str},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.CONTROL_UI,
                idempotent=True,
            )
        )
        self.register(
            ToolSpec(
                name="click_element",
                description="Ground target via UIA/OCR (freshly re-resolved before click) and click cleanly.",
                handler=_handle_click_element,
                optional_params=("target", "name", "automation_id", "role", "x", "y", "click_type", "use_invoke"),
                param_types={
                    "target": str,
                    "name": str,
                    "automation_id": str,
                    "role": str,
                    "x": (int, float),
                    "y": (int, float),
                    "click_type": str,
                    "use_invoke": bool,
                },
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.CONTROL_UI,
                idempotent=True,
            )
        )
        self.register(
            ToolSpec(
                name="type_text",
                description="Type text into the verified focused non-password input field (checks expected_window focus if specified).",
                handler=_handle_uia_pattern("type"),
                required_params=("text",),
                optional_params=("expected_window", "expected_app"),
                param_types={"text": str, "expected_window": str, "expected_app": str},
                risk_level=RiskLevel.MEDIUM,
                required_scope=PermissionScope.CONTROL_UI,
                idempotent=False,
            )
        )
        self.register(
            ToolSpec(
                name="press_key",
                description="Send a safe keyboard shortcut chord (non-idempotent).",
                handler=_handle_uia_pattern("key"),
                required_params=("keys",),
                param_types={"keys": (list, tuple)},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.CONTROL_UI,
                idempotent=False,
            )
        )
        self.register(
            ToolSpec(
                name="scroll_view",
                description="Scroll the active viewport by wheel delta.",
                handler=_handle_uia_pattern("scroll"),
                optional_params=("amount",),
                param_types={"amount": int},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.CONTROL_UI,
                idempotent=True,
            )
        )
        self.register(
            ToolSpec(
                name="drag_path",
                description="Drag smoothly along normalized screen coordinates (interruptible on every waypoint).",
                handler=_handle_uia_pattern("drag"),
                required_params=("points",),
                param_types={"points": list},
                risk_level=RiskLevel.MEDIUM,
                required_scope=PermissionScope.CONTROL_UI,
                idempotent=False,
            )
        )
        self.register(
            ToolSpec(
                name="open_target",
                description="Launch or focus a Windows desktop application or URL.",
                handler=_handle_open_target,
                required_params=("name",),
                param_types={"name": str},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.RUN_COMMANDS,
                idempotent=True,
            )
        )
        self.register(
            ToolSpec(
                name="open_settings",
                description="Open a safe Windows Settings deep-link page (`ms-settings:`).",
                handler=_handle_open_settings,
                required_params=("page",),
                param_types={"page": str},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.RUN_COMMANDS,
                idempotent=True,
            )
        )
        self.register(
            ToolSpec(
                name="write_workspace_doc",
                description="Create, overwrite, or append a UTF-8 document inside Chief's approved workspace folder.",
                handler=_handle_write_workspace_doc,
                required_params=("path", "content"),
                optional_params=("append",),
                param_types={"path": str, "content": str, "append": bool},
                risk_level=RiskLevel.MEDIUM,
                required_scope=PermissionScope.WRITE_FILES,
                idempotent=True,  # Overwrite is idempotent; dynamically set False when append=True
            )
        )
        self.register(
            ToolSpec(
                name="read_workspace_doc",
                description="Read a UTF-8 document from Chief's approved workspace folder.",
                handler=_handle_read_workspace_doc,
                required_params=("path",),
                param_types={"path": str},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.READ_FILES,
                idempotent=True,
                mutating=False,
            )
        )
        self.register(
            ToolSpec(
                name="arrange_window",
                description="Reversibly move/resize a top-level Win32 window (snapshots original placement first).",
                handler=_handle_arrange_window,
                optional_params=("hwnd", "x", "y", "width", "height"),
                param_types={"hwnd": int, "x": int, "y": int, "width": int, "height": int},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.CONTROL_UI,
                idempotent=True,
            )
        )
        self.register(
            ToolSpec(
                name="restore_window",
                description="Restore a previously snapshotted Win32 window back to its original bounds.",
                handler=_handle_restore_window,
                required_params=("hwnd",),
                param_types={"hwnd": int},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.CONTROL_UI,
                idempotent=True,
            )
        )
        self.register(
            ToolSpec(
                name="verify_postcondition",
                description="Verify an observable postcondition (file, UIA element, window title/process/bounds, screen diff).",
                handler=_handle_verify_postcondition,
                required_params=("spec",),
                optional_params=("timeout_ms",),
                param_types={"spec": (str, dict), "timeout_ms": int},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.OBSERVE,
                idempotent=True,
                mutating=False,
            )
        )
        self.register(
            ToolSpec(
                name="browser_extract_cited",
                description="Extract web page section as untrusted data and write a cited Markdown research summary.",
                handler=_handle_browser_extract_cited,
                optional_params=("url", "save_path", "max_bullets"),
                param_types={"url": str, "save_path": str, "max_bullets": int},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.BROWSER_NET,
                idempotent=True,
            )
        )
        self.register(
            ToolSpec(
                name="extract_web_value",
                description="Read a specific value matching a regex/pattern from a browser page into short-term working memory.",
                handler=_handle_extract_web_value,
                optional_params=("url", "pattern", "slot"),
                param_types={"url": str, "pattern": str, "slot": str},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.BROWSER_NET,
                idempotent=True,
                mutating=False,
            )
        )
        self.register(
            ToolSpec(
                name="write_spreadsheet_cell",
                description="Enter a literal or working-memory value into a workspace spreadsheet (.csv/.tsv) A1 cell and verify.",
                handler=_handle_write_spreadsheet_cell,
                required_params=("path", "cell"),
                optional_params=("value", "from_working_memory"),
                param_types={"path": str, "cell": str, "value": str, "from_working_memory": str},
                risk_level=RiskLevel.MEDIUM,
                required_scope=PermissionScope.WRITE_FILES,
                idempotent=True,
            )
        )
        self.register(
            ToolSpec(
                name="read_spreadsheet_cell",
                description="Read an A1 cell value from a workspace spreadsheet (.csv/.tsv).",
                handler=_handle_read_spreadsheet_cell,
                required_params=("path", "cell"),
                optional_params=("save_to_slot",),
                param_types={"path": str, "cell": str, "save_to_slot": str},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.READ_FILES,
                idempotent=True,
                mutating=False,
            )
        )
        # -- CHIEF 5.0 Phase 2 & 6 Tools (Digital Twin, System Control, winget, Office COM & Inspector) --
        self.register(
            ToolSpec(
                name="inspect_digital_twin",
                description="Inspect live Windows capability map (monitors, DPI, telemetry, windows, Office COM, tools).",
                handler=_handle_inspect_digital_twin,
                optional_params=("include_installed_apps", "force"),
                param_types={"include_installed_apps": bool, "force": bool},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.OBSERVE,
                idempotent=True,
                mutating=False,
            )
        )
        self.register(
            ToolSpec(
                name="system_control",
                description="Execute safe Windows system controls (volume, brightness, mute, battery, storage, media, network, printers).",
                handler=_handle_system_control,
                required_params=("action",),
                optional_params=("params",),
                param_types={"action": str, "params": dict},
                risk_level=RiskLevel.MEDIUM,
                required_scope=PermissionScope.CONTROL_UI,
                idempotent=True,
            )
        )
        self.register(
            ToolSpec(
                name="winget_package",
                description="Search/list or approval-gated install/upgrade/uninstall packages via winget (never bypasses UAC).",
                handler=_handle_winget_package,
                required_params=("subcommand",),
                optional_params=("package_id",),
                param_types={"subcommand": str, "package_id": str},
                risk_level=RiskLevel.HIGH,
                required_scope=PermissionScope.RUN_COMMANDS,
                idempotent=False,
            )
        )
        self.register(
            ToolSpec(
                name="office_create_pptx",
                description="Create a native PowerPoint presentation via Windows COM (never overwrites without approval).",
                handler=_handle_office_create_pptx,
                required_params=("output_path", "slides"),
                optional_params=("animate", "transition", "pdf_path", "allow_overwrite"),
                param_types={"output_path": str, "slides": list, "animate": bool, "transition": str, "pdf_path": str, "allow_overwrite": bool},
                risk_level=RiskLevel.MEDIUM,
                required_scope=PermissionScope.WRITE_FILES,
                idempotent=False,
            )
        )
        self.register(
            ToolSpec(
                name="office_create_excel",
                description="Create a native Excel workbook with formulas/charts via Windows COM.",
                handler=_handle_office_create_excel,
                required_params=("output_path", "rows"),
                optional_params=("sheet_name", "formulas", "add_chart", "chart_title", "pdf_path", "allow_overwrite"),
                param_types={"output_path": str, "rows": list, "sheet_name": str, "formulas": dict, "add_chart": bool, "chart_title": str, "pdf_path": str, "allow_overwrite": bool},
                risk_level=RiskLevel.MEDIUM,
                required_scope=PermissionScope.WRITE_FILES,
                idempotent=False,
            )
        )
        self.register(
            ToolSpec(
                name="office_create_word",
                description="Create a native Word document with styles/tables/PDF export via Windows COM.",
                handler=_handle_office_create_word,
                required_params=("output_path", "title", "sections"),
                optional_params=("header_text", "footer_text", "pdf_path", "include_toc", "allow_overwrite"),
                param_types={"output_path": str, "title": str, "sections": list, "header_text": str, "footer_text": str, "pdf_path": str, "include_toc": bool, "allow_overwrite": bool},
                risk_level=RiskLevel.MEDIUM,
                required_scope=PermissionScope.WRITE_FILES,
                idempotent=False,
            )
        )
        self.register(
            ToolSpec(
                name="office_inspect_quality",
                description="Independently reopen and validate generated PPTX/XLSX/DOCX/PDF output files.",
                handler=_handle_office_inspect_quality,
                required_params=("path",),
                optional_params=("required_terms", "expected_min_slides", "expected_min_rows"),
                param_types={"path": str, "required_terms": list, "expected_min_slides": int, "expected_min_rows": int},
                risk_level=RiskLevel.LOW,
                required_scope=PermissionScope.READ_FILES,
                idempotent=True,
                mutating=False,
            )
        )


def _handle_inspect_digital_twin(req: ActionRequest, ctx: ToolContext) -> ActionResult:
    from .digital_twin import ComputerDigitalTwin

    t0 = time.monotonic()
    twin = ComputerDigitalTwin(approved_folders=(str(ctx.workspace.workspace_root),))
    snap = twin.snapshot(force=bool(req.parameters.get("force", False)), include_installed_apps=bool(req.parameters.get("include_installed_apps", False)))
    return ActionResult(
        action_id=req.action_id,
        status="verified",
        truth=ResultTruth.VERIFIED,
        started_at=t0,
        finished_at=time.monotonic(),
        target_observed="digital_twin",
        postcondition_evidence=f"interfaces={','.join(snap['automation_interfaces'])}",
    )


def _handle_system_control(req: ActionRequest, _ctx: ToolContext) -> ActionResult:
    from .digital_twin import WindowsSystemController

    t0 = time.monotonic()
    res = WindowsSystemController().perform(str(req.parameters.get("action") or ""), dict(req.parameters.get("params") or {}))
    ok = bool(res.get("ok"))
    return ActionResult(
        action_id=req.action_id,
        status="verified" if ok else "failed",
        truth=ResultTruth.VERIFIED if ok else ResultTruth.FAILED,
        started_at=t0,
        finished_at=time.monotonic(),
        postcondition_evidence=str(res.get("summary") or res.get("uri") or res.get("action") or "")[:180],
        error_code=ErrorCode.NONE if ok else ErrorCode.APP_NOT_RESPONDING,
        error_message="" if ok else str(res.get("error") or ""),
    )


def _handle_winget_package(req: ActionRequest, _ctx: ToolContext) -> ActionResult:
    from .digital_twin import WindowsSystemController

    t0 = time.monotonic()
    res = WindowsSystemController().winget_action(
        str(req.parameters.get("subcommand") or ""),
        str(req.parameters.get("package_id") or ""),
        approval_id=req.approval_id,
    )
    ok = bool(res.get("ok"))
    return ActionResult(
        action_id=req.action_id,
        status="verified" if ok else "blocked" if res.get("requires_approval") else "failed",
        truth=ResultTruth.VERIFIED if ok else ResultTruth.BLOCKED if res.get("requires_approval") else ResultTruth.FAILED,
        started_at=t0,
        finished_at=time.monotonic(),
        postcondition_evidence=str(res.get("stdout") or "")[:180],
        error_code=ErrorCode.NONE if ok else ErrorCode.BLOCKED_BY_POLICY if res.get("requires_approval") else ErrorCode.APP_NOT_RESPONDING,
        error_message="" if ok else str(res.get("error") or res.get("stderr") or ""),
    )


def _handle_office_create_pptx(req: ActionRequest, _ctx: ToolContext) -> ActionResult:
    from .office import PowerPointCOMAdapter

    t0 = time.monotonic()
    p = req.parameters
    res = PowerPointCOMAdapter().create_presentation(
        str(p["output_path"]),
        list(p.get("slides") or []),
        animate=bool(p.get("animate", True)),
        transition=str(p.get("transition") or "fade"),
        pdf_path=p.get("pdf_path"),
        allow_overwrite=bool(p.get("allow_overwrite", False)),
    )
    ok = bool(res.get("ok"))
    return ActionResult(
        action_id=req.action_id,
        status="verified" if ok else "failed",
        truth=ResultTruth.VERIFIED if ok else ResultTruth.FAILED,
        started_at=t0,
        finished_at=time.monotonic(),
        target_observed=str(res.get("path") or ""),
        postcondition_evidence=f"slides={res.get('slide_count', 0)};anim={res.get('animations_applied', 0)}" if ok else "",
        error_code=ErrorCode.NONE if ok else ErrorCode.APP_NOT_RESPONDING,
        error_message="" if ok else str(res.get("error") or ""),
    )


def _handle_office_create_excel(req: ActionRequest, _ctx: ToolContext) -> ActionResult:
    from .office import ExcelCOMAdapter

    t0 = time.monotonic()
    p = req.parameters
    res = ExcelCOMAdapter().create_dashboard_workbook(
        str(p["output_path"]),
        list(p.get("rows") or []),
        sheet_name=str(p.get("sheet_name") or "Data"),
        formulas=p.get("formulas"),
        add_chart=bool(p.get("add_chart", True)),
        chart_title=str(p.get("chart_title") or "Summary Chart"),
        pdf_path=p.get("pdf_path"),
        allow_overwrite=bool(p.get("allow_overwrite", False)),
    )
    ok = bool(res.get("ok"))
    return ActionResult(
        action_id=req.action_id,
        status="verified" if ok else "failed",
        truth=ResultTruth.VERIFIED if ok else ResultTruth.FAILED,
        started_at=t0,
        finished_at=time.monotonic(),
        target_observed=str(res.get("path") or ""),
        postcondition_evidence=f"rows={res.get('row_count', 0)};chart={res.get('chart_created', False)}" if ok else "",
        error_code=ErrorCode.NONE if ok else ErrorCode.APP_NOT_RESPONDING,
        error_message="" if ok else str(res.get("error") or ""),
    )


def _handle_office_create_word(req: ActionRequest, _ctx: ToolContext) -> ActionResult:
    from .office import WordCOMAdapter

    t0 = time.monotonic()
    p = req.parameters
    res = WordCOMAdapter().create_document(
        str(p["output_path"]),
        str(p.get("title") or "Document"),
        list(p.get("sections") or []),
        header_text=str(p.get("header_text") or ""),
        footer_text=str(p.get("footer_text") or "Generated by CHIEF 5.0"),
        pdf_path=p.get("pdf_path"),
        include_toc=bool(p.get("include_toc", False)),
        allow_overwrite=bool(p.get("allow_overwrite", False)),
    )
    ok = bool(res.get("ok"))
    return ActionResult(
        action_id=req.action_id,
        status="verified" if ok else "failed",
        truth=ResultTruth.VERIFIED if ok else ResultTruth.FAILED,
        started_at=t0,
        finished_at=time.monotonic(),
        target_observed=str(res.get("path") or ""),
        postcondition_evidence=f"paragraphs={res.get('paragraph_count', 0)};tables={res.get('table_count', 0)}" if ok else "",
        error_code=ErrorCode.NONE if ok else ErrorCode.APP_NOT_RESPONDING,
        error_message="" if ok else str(res.get("error") or ""),
    )


def _handle_office_inspect_quality(req: ActionRequest, _ctx: ToolContext) -> ActionResult:
    from .office import OfficeExportManager

    t0 = time.monotonic()
    p = req.parameters
    res = OfficeExportManager().verify_artifact(
        str(p["path"]),
        required_terms=p.get("required_terms"),
        expected_min_slides=int(p.get("expected_min_slides", 1)),
        expected_min_rows=int(p.get("expected_min_rows", 1)),
    )
    ok = bool(res.get("ok"))
    return ActionResult(
        action_id=req.action_id,
        status="verified" if ok else "failed",
        truth=ResultTruth.VERIFIED if ok else ResultTruth.FAILED,
        started_at=t0,
        finished_at=time.monotonic(),
        target_observed=str(res.get("target") or ""),
        postcondition_evidence=str(res.get("summary") or ""),
        error_code=ErrorCode.NONE if ok else ErrorCode.AMBIGUOUS_RESULT,
        error_message="" if ok else "; ".join(res.get("issues") or []),
    )


def build_default_tool_registry(
    *,
    session_mgr: SessionManager,
    policy: PolicyGate,
    perception: PerceptionService,
    broker: InputBroker,
    verifier: PostconditionVerifier,
    workspace_root: Path | None = None,
    browser: PlaywrightBrowserAdapter | None = None,
    preferences: ApprovedPreferenceStore | None = None,
    app_launcher: Callable[[str], tuple[bool, str]] | None = None,
) -> ToolRegistry:
    ws_dir = workspace_root or (DATA_DIR / "workspace")
    ctx = ToolContext(
        session_mgr=session_mgr,
        policy=policy,
        perception=perception,
        broker=broker,
        verifier=verifier,
        workspace=TextWorkspaceAdapter(ws_dir),
        window_layout=WindowLayoutAdapter(),
        browser=browser or PlaywrightBrowserAdapter(session_mgr),
        spreadsheet=SpreadsheetAdapter(ws_dir),
        preferences=preferences,
        app_launcher=app_launcher,
    )
    return ToolRegistry(ctx)
