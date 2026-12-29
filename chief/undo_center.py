"""CHIEF 5.0 Extension #10 — Undo & Recovery Center (Honest Reversibility + File Rollback)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .adapters.documents import UnifiedFileService

_IRREVERSIBLE_ACTIONS = frozenset({"send_mail", "send_message", "publish", "pay", "purchase", "delete_permanent", "git_push"})


class UndoRecoveryCenter:
    """Tracks checkpoints, file version history, rollback previews & honest reversibility flags."""

    def __init__(self, workspace_root: str | Path, *, checkpoint_store: Any = None) -> None:
        self.files = UnifiedFileService(workspace_root)
        self.checkpoints = checkpoint_store
        self._journal: list[dict[str, Any]] = []

    def record_action(self, action_type: str, target: str, *, note: str = "", version_id: str = "") -> dict[str, Any]:
        rev = str(action_type).lower() not in _IRREVERSIBLE_ACTIONS
        entry = {
            "action_type": str(action_type),
            "target": str(target),
            "note": str(note)[:160],
            "version_id": str(version_id),
            "reversible": rev,
            "reason": "" if rev else f"Action '{action_type}' is irreversible once executed.",
        }
        self._journal.append(entry)
        return entry

    def preview_recovery(self, path: str | Path) -> dict[str, Any]:
        versions = self.files.list_versions(path)
        return {"path": str(path), "available_versions": versions, "can_restore": bool(versions)}

    def restore_file(self, path: str | Path, version_id: str) -> dict[str, Any]:
        return self.files.restore_version(path, version_id)

    def recent_journal(self, limit: int = 20) -> list[dict[str, Any]]:
        return list(self._journal[-max(1, int(limit)) :])
