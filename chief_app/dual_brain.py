"""Pillar 1 — Dual-Brain Architecture: FastRouter (zero-LLM) + FastDecider (local yes/no).

Cuts unnecessary heavy vision/planner calls by handling high-frequency desktop,
browser, media, mode-switch, and safety decisions locally in milliseconds.
Positional on-screen requests ("play the first song", "play song at top right",
"open first link") are routed to the visual planner with an explicit hint so
Chief clicks the exact visible item instead of opening a new search URL.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from .executor_guards import (
    check_key_chord,
    check_modifiers_for_typing,
    has_positional_reference,
    route_instant_command,
)
from .privacy_shield import check_secure_field_action, is_point_inside_rects

_MODE_PHRASES: dict[str, str] = {
    "dry run": "dry-run",
    "dry-run": "dry-run",
    "dry run mode": "dry-run",
    "guide mode": "guide",
    "background mode": "background",
    "drive mode": "drive",
}

_STOP_PHRASES: frozenset[str] = frozenset(
    {"stop", "stop everything", "emergency stop", "abort", "cancel"}
)

POSITIONAL_HINT = (
    "Positional on-screen target requested: click directly on the matching song, video, "
    "thumbnail, or link ALREADY visible on the screenshot at the requested position/rank. "
    "Do NOT open a new search URL or type a search query."
)


@dataclass(frozen=True)
class RouteDecision:
    kind: str  # "instant" | "mode" | "stop" | "planner"
    actions: list[dict] = field(default_factory=list)
    mode: str | None = None
    hint: str = ""
    reason: str = ""


class FastRouter:
    """Zero-LLM deterministic router sitting in front of the visual planner."""

    def __init__(self) -> None:
        self.routed_locally: int = 0
        self.sent_to_planner: int = 0

    def route(
        self,
        text: str,
        *,
        frame_w: int,
        frame_h: int,
        pointer: tuple[int, int] | None = None,
        last_scroll: tuple[float, int, int] | None = None,
        now: float | None = None,
        app: str | None = None,
        resolve_yt_autoplay: bool = False,
    ) -> RouteDecision:
        low = " ".join(str(text or "").strip().lower().split()).rstrip(".!?")
        if not low:
            return RouteDecision(kind="stop", reason="empty command")

        if low in _STOP_PHRASES:
            self.routed_locally += 1
            return RouteDecision(kind="stop", reason="stop command")

        if low in _MODE_PHRASES:
            self.routed_locally += 1
            return RouteDecision(kind="mode", mode=_MODE_PHRASES[low], reason="mode switch")

        instant_actions = route_instant_command(
            text,
            frame_w=frame_w,
            frame_h=frame_h,
            pointer=pointer,
            last_scroll=last_scroll,
            now=now,
            app=app,
            platform_name="windows",
            resolve_yt_autoplay=resolve_yt_autoplay,
        )
        if instant_actions:
            self.routed_locally += 1
            return RouteDecision(kind="instant", actions=instant_actions, reason="deterministic match")

        self.sent_to_planner += 1
        hint = POSITIONAL_HINT if has_positional_reference(text) else ""
        return RouteDecision(
            kind="planner",
            hint=hint,
            reason="positional screen target" if hint else "requires visual planner",
        )


class FastDecider:
    """Lightweight local yes/no decision brain (no heavy model call)."""

    @staticmethod
    def needs_planner(decision: RouteDecision) -> bool:
        return decision.kind == "planner"

    @staticmethod
    def is_action_safe(
        action: dict,
        *,
        opts: dict,
        app_rects: Iterable[tuple[int, int, int, int]] | None,
        sw: int,
        sh: int,
        held_modifiers: set[str] | None = None,
        focused_is_password: bool | None = None,
    ) -> tuple[bool, str]:
        do = str(action.get("do", "")).lower()
        if do == "key":
            ok, reason = check_key_chord(action.get("keys") or [])
            if not ok:
                return False, reason
        if do == "type":
            ok, reason = check_modifiers_for_typing(held_modifiers or set())
            if not ok:
                return False, reason
        ok, reason = check_secure_field_action(action, focused_is_password=focused_is_password, strict=False)
        if not ok:
            return False, reason
        if opts.get("private", False) and do in ("click", "double_click", "right_click", "drag"):
            rects = list(app_rects or [])
            if not rects:
                return False, "Private One-App Mode blocked action: target app window not found."
            if do == "drag":
                for p in action.get("points") or []:
                    if len(p) >= 2:
                        px_x = int(float(p[0]) / 1000 * (sw - 1))
                        px_y = int(float(p[1]) / 1000 * (sh - 1))
                        if not is_point_inside_rects(px_x, px_y, rects):
                            return False, "Private One-App Mode blocked drag outside target app window."
            else:
                px_x = int(float(action.get("x", 0)) / 1000 * (sw - 1))
                px_y = int(float(action.get("y", 0)) / 1000 * (sh - 1))
                if not is_point_inside_rects(px_x, px_y, rects):
                    return False, "Private One-App Mode blocked click outside target app window."
        return True, ""

    @staticmethod
    def is_task_done(
        *,
        explicit_done: bool,
        executed_count: int,
        last_verified_ok: bool,
        settled_changed: bool,
    ) -> bool:
        if explicit_done:
            return True
        if executed_count > 0 and not last_verified_ok:
            return True
        if executed_count > 0 and not settled_changed:
            return True
        return False
