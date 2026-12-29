"""CHIEF 5.0 Phase 16 — Capability-Aware Router, Multi-Agent Supervisor & Independent Critic Verifier.

Architectural invariant:
- Specialists share ONE `SessionManager`, ONE `PolicyGate`, and ONE `ToolRegistry`.
- Each specialist has a strict `allowed_tools` whitelist — NO specialist can invoke unrestricted OS tools.
- `IndependentCriticVerifier` independently checks actual disk/artifact evidence rather than trusting
  a specialist's self-reported `ok=True`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..contracts import SpecialistOutcome
from ..providers import get_model_capabilities, get_provider_telemetry, resolve_key, select_vision_model
from ..tools import ToolRegistry


class CapabilityRouter:
    """Routes tasks by modality, task type, privacy lock (`local_only`), and provider health."""

    def choose_model(
        self,
        *,
        task_type: str = "fast_chat",
        require_vision: bool = False,
        local_only: bool = False,
    ) -> dict[str, Any]:
        if local_only:
            return {
                "model": "ollama:qwen2.5vl" if require_vision else "lmstudio:local-model",
                "reason": "local_only privacy lock enabled",
                "local": True,
                "capabilities": get_model_capabilities("ollama:qwen2.5vl" if require_vision else "lmstudio:local-model").to_dict(),
            }
        if require_vision or task_type == "vision":
            vis = select_vision_model()
            if vis:
                return {"model": vis, "reason": "vision-capable provider selected", "local": False, "capabilities": get_model_capabilities(vis).to_dict()}
            return {"model": "fake:demo", "reason": "no vision model configured", "local": True, "capabilities": get_model_capabilities("fake:demo").to_dict()}

        if task_type in ("reasoning", "planning") and resolve_key("deepseek")[0]:
            tel = get_provider_telemetry("deepseek")
            if tel.get("last_status") != "error":
                return {"model": "deepseek:deepseek-reasoner", "reason": "DeepSeek reasoning health OK", "local": False, "capabilities": get_model_capabilities("deepseek:deepseek-reasoner").to_dict()}

        if task_type in ("coding", "research", "fast_chat") and resolve_key("deepseek")[0]:
            return {"model": "deepseek:deepseek-chat", "reason": "DeepSeek default healthy", "local": False, "capabilities": get_model_capabilities("deepseek:deepseek-chat").to_dict()}

        for vendor, spec in (("gemini", "gemini:gemini-3.5-flash-lite"), ("openai", "openai:gpt-4.1-mini"), ("anthropic", "anthropic:claude-sonnet-4-5")):
            if resolve_key(vendor)[0]:
                return {"model": spec, "reason": f"fallback to configured {vendor}", "local": False, "capabilities": get_model_capabilities(spec).to_dict()}

        return {"model": "fake:demo", "reason": "offline demo fallback", "local": True, "capabilities": get_model_capabilities("fake:demo").to_dict()}


@dataclass(frozen=True)
class SpecialistProfile:
    name: str
    allowed_tools: frozenset[str]


DEFAULT_SPECIALISTS: dict[str, SpecialistProfile] = {
    "research": SpecialistProfile("research", frozenset({"observe_desktop", "browser_extract_cited", "extract_web_value", "read_workspace_doc", "write_workspace_doc"})),
    "browser": SpecialistProfile("browser", frozenset({"observe_desktop", "browser_extract_cited", "extract_web_value", "open_target"})),
    "files": SpecialistProfile("files", frozenset({"read_workspace_doc", "write_workspace_doc", "read_spreadsheet_cell", "write_spreadsheet_cell", "office_inspect_quality"})),
    "coding": SpecialistProfile("coding", frozenset({"read_workspace_doc", "write_workspace_doc", "observe_desktop"})),
    "word": SpecialistProfile("word", frozenset({"read_workspace_doc", "write_workspace_doc", "office_create_word", "office_inspect_quality"})),
    "excel": SpecialistProfile("excel", frozenset({"read_workspace_doc", "read_spreadsheet_cell", "write_spreadsheet_cell", "office_create_excel", "office_inspect_quality"})),
    "powerpoint": SpecialistProfile("powerpoint", frozenset({"read_workspace_doc", "office_create_pptx", "office_inspect_quality"})),
    "data_analyst": SpecialistProfile("data_analyst", frozenset({"read_workspace_doc", "read_spreadsheet_cell", "write_spreadsheet_cell", "office_create_excel", "office_inspect_quality"})),
    "desktop_control": SpecialistProfile("desktop_control", frozenset({"observe_desktop", "invoke_uia", "set_value", "toggle_uia", "select_uia_item", "click_element", "type_text", "press_key", "scroll_view", "drag_path", "open_target", "open_settings", "arrange_window", "restore_window", "system_control", "verify_postcondition"})),
    "planner": SpecialistProfile("planner", frozenset({"observe_desktop", "verify_postcondition", "inspect_digital_twin"})),
}


class IndependentCriticVerifier:
    """Checks real filesystem/evidence postconditions independently of a specialist's self-report."""

    def verify(self, outcome: SpecialistOutcome, *, expected_files: list[str | Path] = (), expected_substrings: dict[str, str] | None = None) -> SpecialistOutcome:
        missing: list[str] = []
        mismatches: list[str] = []
        for f in expected_files:
            p = Path(f)
            if not p.is_file() or p.stat().st_size == 0:
                missing.append(p.name)
        for path_s, want_sub in (expected_substrings or {}).items():
            p = Path(path_s)
            if not p.is_file() or want_sub not in p.read_text(encoding="utf-8", errors="replace"):
                mismatches.append(f"{p.name} missing '{want_sub}'")
        if missing or mismatches:
            reasons = []
            if missing:
                reasons.append(f"Missing/empty artifact(s): {', '.join(missing)}")
            if mismatches:
                reasons.append(f"Content mismatch: {', '.join(mismatches)}")
            return SpecialistOutcome(
                specialist=outcome.specialist,
                ok=False,
                summary=outcome.summary,
                artifacts=outcome.artifacts,
                evidence=outcome.evidence,
                verified_by_critic=True,
                critic_note="; ".join(reasons),
            )
        return SpecialistOutcome(
            specialist=outcome.specialist,
            ok=outcome.ok,
            summary=outcome.summary,
            artifacts=outcome.artifacts,
            evidence=outcome.evidence,
            verified_by_critic=True,
            critic_note="Independent critic verified all artifact evidence.",
        )


class MultiAgentSupervisor:
    """Single supervisor delegating to least-privilege specialist agents under ONE `PolicyGate`."""

    def __init__(self, registry: ToolRegistry, *, specialists: dict[str, SpecialistProfile] | None = None) -> None:
        self.registry = registry
        self.router = CapabilityRouter()
        self.specialists = dict(specialists or DEFAULT_SPECIALISTS)
        self.critic = IndependentCriticVerifier()

    def invoke_specialist_tool(self, specialist_name: str, tool_name: str, params: dict[str, Any], *, mode: str = "drive") -> SpecialistOutcome:
        prof = self.specialists.get(specialist_name)
        if prof is None:
            return SpecialistOutcome(specialist_name, False, f"Unknown specialist '{specialist_name}'.")
        if tool_name not in prof.allowed_tools:
            self.registry.context.session_mgr.record_audit(
                "specialist_scope_denied",
                risk_level="high",
                status="denied",
                summary=f"{specialist_name} refused tool '{tool_name}'",
            )
            return SpecialistOutcome(specialist_name, False, f"Specialist '{specialist_name}' is not permitted to call '{tool_name}'.")
        res = self.registry.invoke(tool_name, params, mode=mode)
        ok = res.status in ("verified", "dry_run", "attempted")
        arts = (res.target_observed,) if res.target_observed and Path(res.target_observed).is_file() else ()
        return SpecialistOutcome(specialist_name, ok, res.error_message or res.postcondition_evidence or res.status, artifacts=arts, evidence={"status": res.status, "truth": res.truth.value})
