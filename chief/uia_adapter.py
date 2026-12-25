"""CHIEF 4.0 Phase 2 — Native Windows UI Automation Semantic Tree & Pattern Adapter.

Guarantees (§05.3, §06.1, §12):
- Exposes a clean, pure-Python typed API (`UIAElementNode`, `UITreeSnapshot`, `UIAPatternResult`);
  never leaks raw COM objects outside this module.
- Prioritizes stable `automation_id` over accessible `name` + `role` over token overlap.
- Supports `Invoke`, `Value`, `Toggle`, `SelectionItem`, `ExpandCollapse`, `Scroll`, and `Window` patterns.
- Marks custom/canvas/unsupported controls (`unsupported_custom=True`) for OCR/visual fallback.
- Handles elevated / UIPI `AccessDenied` windows safely without crashing or trying to bypass UAC.
- Hard Security Invariant: NEVER reads from, writes to, or invokes password/credential controls.
- Supports `re_resolve_fresh(TargetRef)` immediately before actuation to eliminate stale-target clicks.
"""

from __future__ import annotations

import os
import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

from .contracts import ErrorCode, TargetRef

_PASSWORD_RE = re.compile(
    r"\b(?:password|passcode|passphrase|pin\s*code|secret\s*key|cvv|cvc|otp|one[\s-]*time\s*(?:code|password))\b",
    re.I,
)

_CONTROL_TYPE_TO_ROLE: dict[str, str] = {
    "buttoncontrol": "button",
    "splitbuttoncontrol": "button",
    "editcontrol": "edit",
    "documentcontrol": "edit",
    "hyperlinkcontrol": "link",
    "menuitemcontrol": "menuitem",
    "tabitemcontrol": "tab",
    "checkboxcontrol": "checkbox",
    "radiobuttoncontrol": "radio",
    "listitemcontrol": "listitem",
    "comboboxcontrol": "combobox",
    "slidercontrol": "slider",
    "treeitemcontrol": "treeitem",
    "windowcontrol": "window",
    "textcontrol": "text",
    "customcontrol": "custom",
    "panecontrol": "pane",
    "imagecontrol": "image",
    " toolbarcontrol": "toolbar",
}

_INTERACTIVE_ROLES: frozenset[str] = frozenset(
    {"button", "edit", "link", "menuitem", "tab", "checkbox", "radio", "listitem", "combobox", "slider", "treeitem"}
)

_STOP_WORDS: frozenset[str] = frozenset(
    {"the", "a", "an", "on", "in", "of", "to", "for", "and", "button", "link", "field", "box", "item", "tab"}
)

_PATTERN_ATTRS: tuple[tuple[str, str], ...] = (
    ("invoke", "GetInvokePattern"),
    ("value", "GetValuePattern"),
    ("toggle", "GetTogglePattern"),
    ("selection_item", "GetSelectionItemPattern"),
    ("expand_collapse", "GetExpandCollapsePattern"),
    ("scroll", "GetScrollPattern"),
    ("text", "GetTextPattern"),
    ("window", "GetWindowPattern"),
)


def normalize_uia_role(control_type: str) -> str:
    ct = str(control_type or "").strip().lower()
    if ct in _CONTROL_TYPE_TO_ROLE:
        return _CONTROL_TYPE_TO_ROLE[ct]
    if ct.endswith("control"):
        return ct[:-7] or "custom"
    return ct or "custom"


def is_password_element(*, is_password_flag: bool, control_type: str, name: str, automation_id: str) -> bool:
    if is_password_flag:
        return True
    role = normalize_uia_role(control_type)
    if role in ("edit", "combobox", "custom", ""):
        combined = f"{name or ''} {automation_id or ''}".strip()
        if combined and _PASSWORD_RE.search(combined):
            return True
    return False


def _is_chief_title(title: str) -> bool:
    low = str(title or "").strip().lower()
    if not low:
        return False
    return low in ("chief", "chief — neural interface", "chief — unified ai companion") or low.startswith(
        ("chief —", "chief -", "chief v", "c·h·i·e·f")
    )


@dataclass(frozen=True)
class UIAElementNode:
    """Pure-Python semantic UI Automation element descriptor."""

    ref_id: str
    name: str
    role: str
    control_type: str
    bounds: tuple[int, int, int, int]
    automation_id: str = ""
    class_name: str = ""
    window_hwnd: int = 0
    app_id: str = ""
    is_enabled: bool = True
    is_visible: bool = True
    is_offscreen: bool = False
    is_password: bool = False
    patterns: tuple[str, ...] = ()
    unsupported_custom: bool = False
    observed_at: float = field(default_factory=time.monotonic)

    @property
    def center(self) -> tuple[int, int]:
        x1, y1, x2, y2 = self.bounds
        return ((x1 + x2) // 2, (y1 + y2) // 2)

    def to_target_ref(self, *, ttl_s: float = 2.5, confidence: float = 0.96) -> TargetRef:
        return TargetRef(
            name=self.name or self.automation_id or self.ref_id,
            role=self.role,
            app_id=self.app_id,
            window_id=self.window_hwnd,
            automation_id=self.automation_id,
            bounding_box=self.bounds,
            confidence=confidence,
            observed_at=self.observed_at,
            ttl_s=ttl_s,
        )


@dataclass
class UIAPatternResult:
    ok: bool
    pattern: str
    target_name: str = ""
    error_code: ErrorCode = ErrorCode.NONE
    detail: str = ""


def score_element_match(
    node: UIAElementNode,
    *,
    automation_id: str = "",
    name: str = "",
    role: str = "",
) -> int:
    """Score a `UIAElementNode` prioritizing stable `automation_id` > exact `name`+`role` > token overlap."""
    if not node.is_visible or node.is_offscreen:
        return 0
    x1, y1, x2, y2 = node.bounds
    if x2 <= x1 or y2 <= y1:
        return 0

    want_aid = str(automation_id or "").strip().lower()
    want_name = " ".join(str(name or "").strip().lower().split())
    want_role = str(role or "").strip().lower()

    node_aid = str(node.automation_id or "").strip().lower()
    node_name = " ".join(str(node.name or "").strip().lower().split())
    role_ok = (not want_role) or (node.role == want_role) or (want_role in node.control_type.lower())

    score = 0
    # 1) Stable AutomationId match ALWAYS outranks positional or partial label matches (§5.3)
    if want_aid and node_aid:
        if node_aid == want_aid:
            score = 135 if role_ok else 120
        elif node_aid.endswith(f".{want_aid}") or node_aid.endswith(f"_{want_aid}"):
            score = 115 if role_ok else 102

    # 2) Accessible Name matching
    if score == 0 and want_name:
        if node_name == want_name:
            score = 110 if role_ok else 96
        elif node_aid == want_name:
            score = 104 if role_ok else 92
        elif len(want_name) >= 2 and node_name.startswith(want_name):
            score = 86 if role_ok else 74
        elif len(want_name) >= 2 and want_name in node_name:
            score = 72 if role_ok else 60
        else:
            q_toks = [t for t in re.findall(r"[a-z0-9]+", want_name) if len(t) >= 2 and t not in _STOP_WORDS]
            if not q_toks:
                q_toks = [t for t in re.findall(r"[a-z0-9]+", want_name) if len(t) >= 2]
            if q_toks and node_name:
                n_toks = set(re.findall(r"[a-z0-9]+", node_name))
                hits = sum(1 for t in q_toks if t in n_toks or any(nt.startswith(t) for nt in n_toks))
                if hits == len(q_toks):
                    score = 78 if role_ok else 66
                elif hits >= 2 and (hits / len(q_toks)) >= 0.65:
                    score = 64 if role_ok else 54

    if score > 0:
        if node.is_enabled:
            score += 6
        if node.role in _INTERACTIVE_ROLES:
            score += 5
    return score


@dataclass
class UITreeSnapshot:
    window_hwnd: int
    window_title: str
    app_id: str = ""
    observed_at: float = field(default_factory=time.monotonic)
    elapsed_ms: float = 0.0
    access_denied: bool = False
    error: str = ""
    nodes: list[UIAElementNode] = field(default_factory=list)
    has_unsupported_custom: bool = False

    def by_ref(self, ref_id: str) -> UIAElementNode | None:
        raw = str(ref_id or "").strip()
        if not raw:
            return None
        key = raw if raw.startswith("#") else f"#{raw}"
        for n in self.nodes:
            if n.ref_id == key:
                return n
        return None

    def find_best(
        self,
        *,
        automation_id: str = "",
        name: str = "",
        role: str = "",
        min_score: int = 55,
    ) -> UIAElementNode | None:
        best_score = min_score - 1
        best_node: UIAElementNode | None = None
        for n in self.nodes:
            sc = score_element_match(n, automation_id=automation_id, name=name, role=role)
            if sc > best_score:
                best_score = sc
                best_node = n
        return best_node

    def interactive_count(self) -> int:
        return sum(1 for n in self.nodes if n.role in _INTERACTIVE_ROLES and n.is_enabled)

    def format_compact(self, *, max_items: int = 36) -> str:
        """Compact semantic UI table for planner grounding (passwords explicitly redacted)."""
        if self.access_denied:
            return f"[UIA access denied for elevated window '{self.window_title}' — use visual/OCR fallback]"
        if not self.nodes:
            return f"[UIA tree empty for '{self.window_title}' — use visual/OCR fallback]"
        lines: list[str] = []
        for n in self.nodes[: max(1, int(max_items))]:
            x1, y1, x2, y2 = n.bounds
            aid_part = f" aid={n.automation_id}" if n.automation_id else ""
            pat_part = f" [{','.join(n.patterns)}]" if n.patterns else ""
            if n.is_password:
                lines.append(f'{n.ref_id} [{n.role}] "[PASSWORD-BLOCKED]"{aid_part} @({x1},{y1}..{x2},{y2})')
            else:
                lbl = (n.name or "").replace("\n", " ").strip()[:64]
                custom_tag = " [custom-fallback]" if n.unsupported_custom else ""
                state_tag = "" if n.is_enabled else " [disabled]"
                lines.append(f'{n.ref_id} [{n.role}] "{lbl}"{aid_part} @({x1},{y1}..{x2},{y2}){pat_part}{state_tag}{custom_tag}')
        return "\n".join(lines)

    def to_summary_dicts(self, *, max_items: int = 30) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for n in self.nodes[: max(1, int(max_items))]:
            out.append(
                {
                    "ref_id": n.ref_id,
                    "role": n.role,
                    "name": "[PASSWORD-BLOCKED]" if n.is_password else n.name[:80],
                    "automation_id": n.automation_id[:60],
                    "bounds": list(n.bounds),
                    "enabled": n.is_enabled,
                    "is_password": n.is_password,
                    "patterns": list(n.patterns),
                    "unsupported_custom": n.unsupported_custom,
                }
            )
        return out


def _probe_supported_patterns(ctrl: Any) -> tuple[str, ...]:
    found: list[str] = []
    for pname, getter_name in _PATTERN_ATTRS:
        getter = getattr(ctrl, getter_name, None)
        if getter is None:
            continue
        try:
            pat = getter()
            if pat is not None:
                found.append(pname)
        except Exception:
            continue
    return tuple(found)


def _is_access_denied_exc(exc: BaseException) -> bool:
    low = str(exc).lower()
    return isinstance(exc, PermissionError) or any(
        tok in low for tok in ("access is denied", "0x80070005", "e_accessdenied", "uipi", "elevation")
    )


class UIAAdapter:
    """Windows UI Automation semantic tree & pattern adapter with injectable offline test hooks."""

    def __init__(
        self,
        *,
        tree_provider: Callable[[int | None], UITreeSnapshot] | None = None,
        pattern_runner: Callable[[UIAElementNode, str, str], UIAPatternResult] | None = None,
    ) -> None:
        self._tree_provider = tree_provider
        self._pattern_runner = pattern_runner

    def snapshot_window(
        self,
        window_hwnd: int | None = None,
        *,
        app_id: str = "",
        max_depth: int = 7,
        max_nodes: int = 120,
        timeout_s: float = 0.55,
    ) -> UITreeSnapshot:
        if self._tree_provider is not None:
            return self._tree_provider(window_hwnd)

        t0 = time.monotonic()
        if os.name != "nt":
            return UITreeSnapshot(window_hwnd=window_hwnd or 0, window_title="", app_id=app_id, observed_at=t0, error="non_windows")
        try:
            import uiautomation as uia
        except Exception as exc:
            return UITreeSnapshot(window_hwnd=window_hwnd or 0, window_title="", app_id=app_id, observed_at=t0, error=f"uia_unavailable: {exc}")

        deadline = t0 + max(0.10, float(timeout_s))
        nodes: list[UIAElementNode] = []
        has_custom = False
        win_title = ""
        resolved_hwnd = int(window_hwnd or 0)

        try:
            with uia.UIAutomationInitializerInThread():
                root = None
                if resolved_hwnd:
                    try:
                        root = uia.ControlFromHandle(resolved_hwnd)
                    except Exception as exc:
                        if _is_access_denied_exc(exc):
                            return UITreeSnapshot(
                                window_hwnd=resolved_hwnd,
                                window_title="",
                                app_id=app_id,
                                observed_at=t0,
                                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                                access_denied=True,
                                error="access_denied",
                            )
                if root is None:
                    fg = uia.GetForegroundControl()
                    if fg is not None and not _is_chief_title(str(getattr(fg, "Name", "") or "")):
                        root = fg
                    else:
                        desktop = uia.GetRootControl()
                        for child in desktop.GetChildren():
                            cname = str(getattr(child, "Name", "") or "").strip()
                            if cname and not _is_chief_title(cname) and cname.lower() not in ("program manager", "taskbar"):
                                root = child
                                break
                if root is None:
                    return UITreeSnapshot(window_hwnd=resolved_hwnd, window_title="", app_id=app_id, observed_at=t0)

                win_title = str(getattr(root, "Name", "") or "").strip()
                resolved_hwnd = int(getattr(root, "NativeWindowHandle", 0) or resolved_hwnd)

                q: deque[tuple[Any, int]] = deque([(root, 0)])
                visited = 0
                while q and len(nodes) < max_nodes and visited < (max_nodes * 4) and time.monotonic() < deadline:
                    ctrl, depth = q.popleft()
                    visited += 1
                    try:
                        offscreen = bool(getattr(ctrl, "IsOffscreen", False))
                        if offscreen and depth > 0:
                            continue
                        br = ctrl.BoundingRectangle
                        left, top, right, bottom = int(br.left), int(br.top), int(br.right), int(br.bottom)
                    except Exception as exc:
                        if depth == 0 and _is_access_denied_exc(exc):
                            return UITreeSnapshot(
                                window_hwnd=resolved_hwnd,
                                window_title=win_title,
                                app_id=app_id,
                                observed_at=t0,
                                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                                access_denied=True,
                                error="access_denied",
                            )
                        continue

                    children: list[Any] = []
                    if depth < max_depth and time.monotonic() < deadline:
                        try:
                            children = list(ctrl.GetChildren())
                        except Exception as exc:
                            if depth == 0 and _is_access_denied_exc(exc):
                                return UITreeSnapshot(
                                    window_hwnd=resolved_hwnd,
                                    window_title=win_title,
                                    app_id=app_id,
                                    observed_at=t0,
                                    elapsed_ms=(time.monotonic() - t0) * 1000.0,
                                    access_denied=True,
                                    error="access_denied",
                                )
                            children = []

                    if right > left and bottom > top and depth > 0:
                        ctype = str(getattr(ctrl, "ControlTypeName", "") or "").strip()
                        role = normalize_uia_role(ctype)
                        name = str(getattr(ctrl, "Name", "") or "").strip()
                        aid = str(getattr(ctrl, "AutomationId", "") or "").strip()
                        cls_name = str(getattr(ctrl, "ClassName", "") or "").strip()
                        enabled = bool(getattr(ctrl, "IsEnabled", True))
                        pw_flag = bool(getattr(ctrl, "IsPassword", False))
                        is_pw = is_password_element(is_password_flag=pw_flag, control_type=ctype, name=name, automation_id=aid)

                        keep = bool(name or aid or role in _INTERACTIVE_ROLES or role == "custom")
                        if keep:
                            pats = _probe_supported_patterns(ctrl) if (role in _INTERACTIVE_ROLES or role == "custom") else ()
                            unsupported = (
                                role in ("custom", "pane", "image")
                                and not children
                                and not pats
                                and (right - left) >= 80
                                and (bottom - top) >= 40
                            )
                            if unsupported:
                                has_custom = True
                            ref_id = f"#{len(nodes) + 1}"
                            nodes.append(
                                UIAElementNode(
                                    ref_id=ref_id,
                                    name=name,
                                    role=role,
                                    control_type=ctype,
                                    bounds=(left, top, right, bottom),
                                    automation_id=aid,
                                    class_name=cls_name,
                                    window_hwnd=resolved_hwnd,
                                    app_id=app_id,
                                    is_enabled=enabled,
                                    is_visible=not offscreen,
                                    is_offscreen=offscreen,
                                    is_password=is_pw,
                                    patterns=pats,
                                    unsupported_custom=unsupported,
                                    observed_at=time.monotonic(),
                                )
                            )

                    for ch in children:
                        q.append((ch, depth + 1))
        except Exception as exc:
            if _is_access_denied_exc(exc):
                return UITreeSnapshot(
                    window_hwnd=resolved_hwnd,
                    window_title=win_title,
                    app_id=app_id,
                    observed_at=t0,
                    elapsed_ms=(time.monotonic() - t0) * 1000.0,
                    access_denied=True,
                    error="access_denied",
                )
            return UITreeSnapshot(
                window_hwnd=resolved_hwnd,
                window_title=win_title,
                app_id=app_id,
                observed_at=t0,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                nodes=nodes,
                has_unsupported_custom=has_custom,
                error=str(exc)[:140],
            )

        return UITreeSnapshot(
            window_hwnd=resolved_hwnd,
            window_title=win_title,
            app_id=app_id,
            observed_at=t0,
            elapsed_ms=(time.monotonic() - t0) * 1000.0,
            nodes=nodes,
            has_unsupported_custom=has_custom,
        )

    def resolve_target(
        self,
        *,
        automation_id: str = "",
        name: str = "",
        role: str = "",
        window_hwnd: int | None = None,
        ttl_s: float = 2.5,
    ) -> TargetRef | None:
        snap = self.snapshot_window(window_hwnd)
        node = snap.find_best(automation_id=automation_id, name=name, role=role)
        if node is None or not node.is_enabled:
            return None
        return node.to_target_ref(ttl_s=ttl_s)

    def re_resolve_fresh(self, target: TargetRef, *, ttl_s: float = 2.5) -> TargetRef | None:
        """Re-query live UIA immediately before actuation so moved/closed/disabled targets never blind-click."""
        snap = self.snapshot_window(target.window_id or None, app_id=target.app_id)
        if snap.access_denied:
            return None
        node = snap.find_best(
            automation_id=target.automation_id,
            name=target.name,
            role=target.role,
            min_score=65,
        )
        if node is None or not node.is_enabled or not node.is_visible or node.is_offscreen:
            return None
        if node.is_password:
            return None
        return node.to_target_ref(ttl_s=ttl_s, confidence=0.98)

    def execute_pattern(
        self,
        target: TargetRef | UIAElementNode,
        pattern: str,
        *,
        value: str = "",
    ) -> UIAPatternResult:
        """Invoke a semantic UIA pattern (`invoke`, `value`, `toggle`, `selection_item`, `expand`, `collapse`)."""
        pat_low = str(pattern or "invoke").strip().lower()
        if isinstance(target, UIAElementNode):
            node = target
        else:
            snap = self.snapshot_window(target.window_id or None, app_id=target.app_id)
            if snap.access_denied:
                return UIAPatternResult(False, pat_low, target.name, ErrorCode.PERMISSION_DENIED, "UIPI access denied on elevated window.")
            found = snap.find_best(automation_id=target.automation_id, name=target.name, role=target.role, min_score=65)
            if found is None:
                return UIAPatternResult(False, pat_low, target.name, ErrorCode.TARGET_NOT_FOUND, f"Target '{target.name}' not found in live UIA tree.")
            node = found

        # Hard security invariant: NEVER actuate password or secret fields via any UIA pattern
        if node.is_password or is_password_element(
            is_password_flag=False,
            control_type=node.control_type,
            name=node.name,
            automation_id=node.automation_id,
        ):
            return UIAPatternResult(
                False,
                pat_low,
                node.name or node.automation_id,
                ErrorCode.BLOCKED_BY_POLICY,
                "Refused UIA pattern actuation on a password/secret control.",
            )

        if not node.is_enabled or not node.is_visible or node.is_offscreen:
            return UIAPatternResult(
                False,
                pat_low,
                node.name or node.automation_id,
                ErrorCode.TARGET_NOT_FOUND,
                f"Control '{node.name or node.automation_id}' is disabled or off-screen.",
            )

        if self._pattern_runner is not None:
            return self._pattern_runner(node, pat_low, value)

        if os.name != "nt":
            return UIAPatternResult(False, pat_low, node.name, ErrorCode.BLOCKED_BY_POLICY, "UIA patterns require Windows.")

        try:
            import uiautomation as uia

            with uia.UIAutomationInitializerInThread():
                cx, cy = node.center
                ctrl = uia.ControlFromPoint(cx, cy)
                if ctrl is None:
                    return UIAPatternResult(False, pat_low, node.name, ErrorCode.TARGET_NOT_FOUND, "ControlFromPoint returned None.")
                if bool(getattr(ctrl, "IsPassword", False)):
                    return UIAPatternResult(False, pat_low, node.name, ErrorCode.BLOCKED_BY_POLICY, "Refused password control at point.")

                if pat_low == "invoke":
                    ctrl.GetInvokePattern().Invoke()
                    return UIAPatternResult(True, pat_low, node.name, detail="Invoked via UIA InvokePattern.")
                if pat_low == "value":
                    ctrl.GetValuePattern().SetValue(str(value))
                    return UIAPatternResult(True, pat_low, node.name, detail="Set value via UIA ValuePattern.")
                if pat_low == "toggle":
                    ctrl.GetTogglePattern().Toggle()
                    return UIAPatternResult(True, pat_low, node.name, detail="Toggled via UIA TogglePattern.")
                if pat_low in ("select", "selection_item"):
                    ctrl.GetSelectionItemPattern().Select()
                    return UIAPatternResult(True, "selection_item", node.name, detail="Selected via UIA SelectionItemPattern.")
                if pat_low == "expand":
                    ctrl.GetExpandCollapsePattern().Expand()
                    return UIAPatternResult(True, pat_low, node.name, detail="Expanded via UIA ExpandCollapsePattern.")
                if pat_low == "collapse":
                    ctrl.GetExpandCollapsePattern().Collapse()
                    return UIAPatternResult(True, pat_low, node.name, detail="Collapsed via UIA ExpandCollapsePattern.")
                return UIAPatternResult(False, pat_low, node.name, ErrorCode.TARGET_NOT_FOUND, f"Unsupported UIA pattern: {pat_low}")
        except Exception as exc:
            if _is_access_denied_exc(exc):
                return UIAPatternResult(False, pat_low, node.name, ErrorCode.PERMISSION_DENIED, "UIPI access denied.")
            return UIAPatternResult(False, pat_low, node.name, ErrorCode.TARGET_NOT_FOUND, str(exc)[:160])
