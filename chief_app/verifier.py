"""Pillar 4 — Per-Step Postcondition Verification & 1-Retry Self-Correction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PIL import Image


@dataclass(frozen=True)
class ScreenState:
    frame: Image.Image | None
    window_title: str
    changed_from_before: bool
    changed_rect: tuple[int, int, int, int] | None
    frame_size: tuple[int, int]


@dataclass(frozen=True)
class VerificationResult:
    ok: bool
    reason: str
    adjusted_action: dict[str, Any] | None = None


def default_expectation_for_action(action: dict[str, Any]) -> dict[str, Any]:
    """Build a sensible default postcondition expectation for an action."""
    if isinstance(action.get("expect"), dict):
        return dict(action["expect"])
    do = str(action.get("do", "")).lower()
    if do == "open":
        target = str(action.get("name", "")).strip()
        if target.lower().startswith(("http://", "https://")):
            return {"screen_changed": True}
        return {"screen_changed": True, "window_title_contains": target} if target else {"screen_changed": True}
    if do in ("click", "double_click", "type", "scroll", "drag"):
        return {"screen_changed": True}
    return {}


def _build_adjusted_retry(action: dict[str, Any] | None) -> dict[str, Any] | None:
    if not action:
        return None
    do = str(action.get("do", "")).lower()
    if do == "click":
        # Common failure on YouTube/browser cards: single click only focused the window or missed slightly.
        retry = dict(action)
        retry["x"] = max(0, min(1000, int(action.get("x", 500))))
        retry["y"] = max(0, min(1000, int(action.get("y", 500)) + 12))
        return retry
    if do == "scroll":
        retry = dict(action)
        amt = int(action.get("amount", -360))
        retry["amount"] = int(amt * 1.4)
        return retry
    if do in ("double_click", "type", "key", "open"):
        return dict(action)
    return None


def verify_state(
    expectation: dict[str, Any],
    before: ScreenState,
    after: ScreenState,
    action: dict[str, Any] | None = None,
) -> VerificationResult:
    """Assert observable state after an action; propose 1 adjusted retry on failure."""
    if not expectation:
        return VerificationResult(ok=True, reason="no postcondition required")

    title_want = str(expectation.get("window_title_contains") or "").strip().lower()
    app_want = str(expectation.get("frontmost_app") or "").strip().lower()
    title_after = (after.window_title or "").lower()

    if app_want and app_want not in title_after:
        # Allow if screen changed visibly even when window title format differs.
        if not after.changed_from_before:
            return VerificationResult(
                ok=False,
                reason=f"Expected frontmost app '{app_want}' (got '{after.window_title}').",
                adjusted_action=_build_adjusted_retry(action),
            )

    if title_want and title_want not in title_after:
        if not after.changed_from_before:
            return VerificationResult(
                ok=False,
                reason=f"Expected window containing '{title_want}' (got '{after.window_title}').",
                adjusted_action=_build_adjusted_retry(action),
            )

    if expectation.get("screen_changed") is True and not after.changed_from_before:
        return VerificationResult(
            ok=False,
            reason="No visible screen change detected after action.",
            adjusted_action=_build_adjusted_retry(action),
        )

    return VerificationResult(ok=True, reason="postcondition verified")
