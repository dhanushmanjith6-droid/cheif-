"""Freefall v0.3.x parity modules integrated into the Chief desktop assistant."""

from .diagnostics import RotatingScrubbedLog, build_diagnostic_report
from .executor_guards import (
    DANGEROUS_CHORDS,
    MODES,
    POINTER_TOLERANCES,
    AnswerCardState,
    MicrophoneAudioWatch,
    check_key_chord,
    check_modifiers_for_typing,
    release_all_inputs,
    route_instant_command,
)
from .frame_gate import FrameGate, FrameGateResult
from .history import HistoryStore, StepRecord, StepTiming, TaskRecord
from .memory import AppNotesBridge, MemoryStore
from .model_resilience import (
    DEFAULT_FALLBACK_MODELS,
    DEFAULT_IMAGE_FALLBACK_MODELS,
    build_model_chain,
    generate_with_fallback,
    is_model_not_found_error,
    is_transient_model_error,
    is_zero_quota_error,
)
from .privacy_shield import (
    PASSWORD_MANAGER_KEYWORDS,
    ShareConsentStore,
    check_secure_field_action,
    detect_password_manager_rects,
    is_point_inside_rects,
    mask_outside_app,
    mask_rects_black,
    verify_private_frame,
)

__all__ = [
    "AnswerCardState",
    "AppNotesBridge",
    "DANGEROUS_CHORDS",
    "DEFAULT_FALLBACK_MODELS",
    "DEFAULT_IMAGE_FALLBACK_MODELS",
    "FrameGate",
    "FrameGateResult",
    "HistoryStore",
    "MODES",
    "MemoryStore",
    "MicrophoneAudioWatch",
    "PASSWORD_MANAGER_KEYWORDS",
    "POINTER_TOLERANCES",
    "RotatingScrubbedLog",
    "ShareConsentStore",
    "StepRecord",
    "StepTiming",
    "TaskRecord",
    "build_diagnostic_report",
    "build_model_chain",
    "check_key_chord",
    "check_modifiers_for_typing",
    "check_secure_field_action",
    "detect_password_manager_rects",
    "generate_with_fallback",
    "is_model_not_found_error",
    "is_point_inside_rects",
    "is_transient_model_error",
    "is_zero_quota_error",
    "mask_outside_app",
    "mask_rects_black",
    "release_all_inputs",
    "route_instant_command",
    "verify_private_frame",
]
