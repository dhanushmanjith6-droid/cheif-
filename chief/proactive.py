"""CHIEF 5.0 Extension #11 — Optional Proactive Assistant (Proposes Without Auto-Executing Sensitive Ops)."""

from __future__ import annotations

from pathlib import Path
from typing import Any


class ProactiveAssistant:
    """Evaluates opt-in system/deadline/project events and proposes safe user-approved actions."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        low_battery_pct: int = 20,
        low_disk_free_gb: float = 10.0,
    ) -> None:
        self.enabled = bool(enabled)
        self.low_battery_pct = int(low_battery_pct)
        self.low_disk_free_gb = float(low_disk_free_gb)

    def evaluate(
        self,
        telemetry: dict[str, Any],
        *,
        expected_project_files: list[str | Path] = (),
        upcoming_deadlines: list[dict[str, str]] = (),
    ) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        proposals: list[dict[str, Any]] = []
        bat = telemetry.get("battery_percent")
        plugged = telemetry.get("battery_plugged")
        if bat is not None and not plugged and int(bat) <= self.low_battery_pct:
            proposals.append(
                {
                    "kind": "low_battery",
                    "severity": "warning",
                    "message": f"Battery at {bat}% on battery power.",
                    "suggested_action": "Lower brightness & pause heavy background jobs",
                    "auto_executed": False,
                }
            )
        free_gb = telemetry.get("disk_free_gb")
        if free_gb is not None and float(free_gb) <= self.low_disk_free_gb:
            proposals.append(
                {
                    "kind": "low_storage",
                    "severity": "warning",
                    "message": f"Only {free_gb} GB free on system drive.",
                    "suggested_action": "Review duplicate files in Downloads",
                    "auto_executed": False,
                }
            )
        for fp in expected_project_files:
            if not Path(fp).exists():
                proposals.append(
                    {
                        "kind": "missing_project_file",
                        "severity": "info",
                        "message": f"Missing expected project file: {Path(fp).name}",
                        "suggested_action": "Search backups or restore from Undo Center",
                        "auto_executed": False,
                    }
                )
        for dl in upcoming_deadlines:
            proposals.append(
                {
                    "kind": "upcoming_deadline",
                    "severity": "info",
                    "message": f"Upcoming deadline: {dl.get('title', 'Task')} ({dl.get('due', '')})",
                    "suggested_action": "Open planner & prioritize task",
                    "auto_executed": False,
                }
            )
        return proposals
