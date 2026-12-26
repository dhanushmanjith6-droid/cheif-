"""CHIEF 4.0 Phase 3 — Semantic Postcondition Verifier & Truthful Result Classifier.

Implements §08.4, §16 & §20:
- Verifies observable postconditions using the strongest available signal:
    1. File / workspace artifact state (`file_exists`, `file_contains`)
    2. Semantic Windows UI Automation tree (`uia_element_present`, `uia_element_absent`)
    3. Active / top-level window metadata (`window_title_contains`, `process_active`, `window_bounds_near`)
    4. Settled visual frame change (`screen_changed`)
- Enforces truthful outcome reporting:
    - Only observed postconditions return `ResultTruth.VERIFIED`.
    - Unchecked actions return `ResultTruth.ATTEMPTED_UNVERIFIED` (never falsely marked verified).
    - Unmet postconditions return `ResultTruth.FAILED` with structured `ErrorCode`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from .contracts import CancellationToken, ErrorCode, ResultTruth
from .perception import PerceptionBundle, PerceptionService, list_top_windows
from .vision import FrameGate


@dataclass(frozen=True)
class PostconditionSpec:
    kind: str  # "none" | "window_title_contains" | "process_active" | "uia_element_present" | "uia_element_absent" | "file_exists" | "file_contains" | "window_bounds_near" | "screen_changed"
    value: str = ""
    path: str = ""
    role: str = ""
    automation_id: str = ""
    bounds: tuple[int, int, int, int] = (0, 0, 0, 0)
    tolerance_px: int = 24

    @classmethod
    def from_any(cls, raw: PostconditionSpec | dict[str, Any] | str | None) -> PostconditionSpec:
        if isinstance(raw, PostconditionSpec):
            return raw
        if raw is None or raw == "":
            return cls(kind="none")
        if isinstance(raw, str):
            s = raw.strip()
            if s.startswith("window:"):
                return cls(kind="window_title_contains", value=s[7:].strip())
            if s.startswith("process:"):
                return cls(kind="process_active", value=s[8:].strip())
            if s.startswith("uia:"):
                return cls(kind="uia_element_present", value=s[4:].strip())
            if s.startswith("uia_absent:"):
                return cls(kind="uia_element_absent", value=s[11:].strip())
            if s.startswith("file:"):
                return cls(kind="file_exists", path=s[5:].strip())
            if s == "screen_changed":
                return cls(kind="screen_changed")
            return cls(kind="window_title_contains", value=s)
        if isinstance(raw, dict):
            b_raw = raw.get("bounds") or (0, 0, 0, 0)
            b_tup = (int(b_raw[0]), int(b_raw[1]), int(b_raw[2]), int(b_raw[3])) if len(b_raw) >= 4 else (0, 0, 0, 0)
            return cls(
                kind=str(raw.get("kind") or "none").strip().lower(),
                value=str(raw.get("value") or raw.get("text") or raw.get("title") or "").strip(),
                path=str(raw.get("path") or "").strip(),
                role=str(raw.get("role") or "").strip(),
                automation_id=str(raw.get("automation_id") or "").strip(),
                bounds=b_tup,
                tolerance_px=int(raw.get("tolerance_px", 24)),
            )
        return cls(kind="none")


@dataclass
class VerificationOutcome:
    verified: bool
    truth: ResultTruth
    evidence: str = ""
    error_code: ErrorCode = ErrorCode.NONE
    elapsed_ms: float = 0.0


class PostconditionVerifier:
    """Evaluates postconditions after computer actions with bounded polling & cancellation."""

    def __init__(
        self,
        perception: PerceptionService,
        *,
        top_windows_fn: Callable[[], list[Any]] = list_top_windows,
        window_bounds_reader: Callable[[int], tuple[int, int, int, int] | None] | None = None,
    ) -> None:
        self.perception = perception
        self._top_windows_fn = top_windows_fn
        self._bounds_reader = window_bounds_reader

    def verify(
        self,
        spec_input: PostconditionSpec | dict[str, Any] | str | None,
        *,
        before_image: Image.Image | None = None,
        window_hwnd: int = 0,
        timeout_ms: int = 1600,
        poll_interval_s: float = 0.08,
        cancel_token: CancellationToken | None = None,
    ) -> VerificationOutcome:
        t0 = time.monotonic()
        spec = PostconditionSpec.from_any(spec_input)
        kind = spec.kind.lower().strip()

        if kind in ("", "none"):
            return VerificationOutcome(
                verified=False,
                truth=ResultTruth.ATTEMPTED_UNVERIFIED,
                evidence="no_postcondition_declared",
                error_code=ErrorCode.NONE,
                elapsed_ms=0.0,
            )

        deadline = t0 + max(0.05, float(timeout_ms) / 1000.0)
        gate: FrameGate | None = None
        if kind == "screen_changed" and before_image is not None:
            gate = FrameGate()
            gate.check(before_image)

        last_evidence = ""
        while True:
            if cancel_token is not None and cancel_token.is_cancelled:
                return VerificationOutcome(
                    verified=False,
                    truth=ResultTruth.FAILED,
                    evidence=f"cancelled ({cancel_token.reason})",
                    error_code=ErrorCode.CANCELLED,
                    elapsed_ms=(time.monotonic() - t0) * 1000.0,
                )

            ok, evidence = self._check_once(spec, gate=gate, window_hwnd=window_hwnd)
            last_evidence = evidence
            if ok:
                return VerificationOutcome(
                    verified=True,
                    truth=ResultTruth.VERIFIED,
                    evidence=evidence,
                    error_code=ErrorCode.NONE,
                    elapsed_ms=(time.monotonic() - t0) * 1000.0,
                )

            if time.monotonic() >= deadline:
                break
            time.sleep(max(0.02, float(poll_interval_s)))

        err = ErrorCode.TARGET_NOT_FOUND if "uia" in kind or "file" in kind else ErrorCode.TIMEOUT
        return VerificationOutcome(
            verified=False,
            truth=ResultTruth.FAILED,
            evidence=last_evidence or f"postcondition '{kind}' timed out after {timeout_ms}ms",
            error_code=err,
            elapsed_ms=(time.monotonic() - t0) * 1000.0,
        )

    def _check_once(
        self,
        spec: PostconditionSpec,
        *,
        gate: FrameGate | None = None,
        window_hwnd: int = 0,
    ) -> tuple[bool, str]:
        kind = spec.kind
        want = spec.value.lower()

        if kind == "file_exists":
            p = Path(spec.path or spec.value).expanduser()
            if p.exists():
                return True, f"file_exists:{p.name}"
            return False, f"file_missing:{p}"

        if kind == "file_contains":
            p = Path(spec.path).expanduser()
            if not p.is_file():
                return False, f"file_missing:{p}"
            try:
                content = p.read_text(encoding="utf-8", errors="replace")
                if spec.value in content:
                    return True, f"file_contains_verified:{p.name}"
                return False, f"substring_not_found_in:{p.name}"
            except Exception as exc:
                return False, f"file_read_error:{exc}"

        if kind == "window_title_contains":
            fg = self.perception._window_fn()
            if want and want in (fg.title or "").lower():
                return True, f"foreground_title:{fg.title[:80]}"
            for w in self._top_windows_fn():
                t = getattr(w, "title", "") or ""
                if want and want in t.lower():
                    return True, f"top_window_title:{t[:80]}"
            return False, f"window_title_not_found:{spec.value}"

        if kind == "process_active":
            fg = self.perception._window_fn()
            if want and want in (fg.process_name or "").lower():
                return True, f"foreground_process:{fg.process_name}"
            for w in self._top_windows_fn():
                pn = getattr(w, "process_name", "") or ""
                if want and want in pn.lower():
                    return True, f"top_window_process:{pn}"
            return False, f"process_not_active:{spec.value}"

        if kind in ("uia_element_present", "uia_element_absent"):
            self.perception.invalidate_cache()
            bundle: PerceptionBundle = self.perception.observe(include_screenshot=False, include_uia=True, run_ocr="never")
            snap = bundle.uia_snapshot
            node = (
                snap.find_best(automation_id=spec.automation_id, name=spec.value, role=spec.role)
                if snap is not None and not snap.access_denied
                else None
            )
            if kind == "uia_element_present":
                if node is not None:
                    return True, f"uia_present:{node.ref_id}:{node.name or node.automation_id}"
                return False, f"uia_missing:{spec.value or spec.automation_id}"
            else:
                if node is None:
                    return True, f"uia_absent_confirmed:{spec.value or spec.automation_id}"
                return False, f"uia_still_present:{node.ref_id}:{node.name}"

        if kind == "window_bounds_near":
            rect = None
            if self._bounds_reader is not None and window_hwnd:
                rect = self._bounds_reader(window_hwnd)
            elif window_hwnd:
                fg = self.perception._window_fn()
                if fg.hwnd == window_hwnd:
                    rect = fg.bounds
            if rect is None:
                return False, "window_bounds_unavailable"
            tol = max(2, int(spec.tolerance_px))
            diffs = [abs(int(a) - int(b)) for a, b in zip(rect, spec.bounds)]
            if all(d <= tol for d in diffs):
                return True, f"window_bounds_verified:{rect}"
            return False, f"window_bounds_mismatch:got={rect},want={spec.bounds}"

        if kind == "screen_changed":
            bundle_s = self.perception.observe(include_screenshot=True, include_uia=False, run_ocr="never")
            if bundle_s.frame is None:
                return False, "no_frame"
            if gate is not None:
                diff = gate.check(bundle_s.frame.image)
                if diff.changed:
                    return True, f"screen_changed:ratio={diff.ratio:.4f}"
                return False, f"screen_static:ratio={diff.ratio:.4f}"
            if bundle_s.frame.changed:
                return True, f"screen_changed:ratio={bundle_s.frame.diff_ratio:.4f}"
            return False, "screen_static"

        return False, f"unknown_postcondition_kind:{kind}"
