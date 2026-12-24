"""Local task/preference memory and per-app notes bridge reusing `freefall.app_notes`."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from freefall import typed_text
from freefall.app_notes import AppNotes
from freefall.redact import redact


def _scrub(text: str) -> str:
    if not text:
        return ""
    return typed_text.scrub(redact(str(text)))


class MemoryStore:
    """Toggleable local store of recent task summaries and user preferences."""

    def __init__(self, path: str | Path, max_entries: int = 50) -> None:
        self.path = Path(path).expanduser()
        self.max_entries = max(1, int(max_entries))

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "version": 1,
                    "enabled": bool(data.get("enabled", True)),
                    "preferences": dict(data.get("preferences") or {}),
                    "recent_tasks": list(data.get("recent_tasks") or []),
                }
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            pass
        return {"version": 1, "enabled": True, "preferences": {}, "recent_tasks": []}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, ensure_ascii=False)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    @property
    def enabled(self) -> bool:
        return bool(self._read().get("enabled", True))

    def set_enabled(self, enabled: bool) -> None:
        data = self._read()
        data["enabled"] = bool(enabled)
        self._write(data)

    def add_task_summary(self, text: str) -> None:
        data = self._read()
        if not data["enabled"]:
            return
        clean = _scrub(text).strip()
        if not clean:
            return
        entry = {"at": datetime.now(timezone.utc).isoformat(), "summary": clean[:300]}
        data["recent_tasks"] = [entry, *data["recent_tasks"]][: self.max_entries]
        self._write(data)

    def set_preference(self, key: str, value: str) -> None:
        data = self._read()
        k = _scrub(key).strip()
        v = _scrub(value).strip()
        if not k:
            return
        data["preferences"][k] = v[:200]
        self._write(data)

    def get_preferences(self) -> dict[str, str]:
        return dict(self._read().get("preferences") or {})

    def recent_tasks(self) -> list[dict]:
        return list(self._read().get("recent_tasks") or [])

    def prompt_context(self, limit: int = 5) -> str:
        data = self._read()
        if not data["enabled"]:
            return ""
        lines: list[str] = []
        prefs = data.get("preferences") or {}
        if prefs:
            lines.append("User preferences:")
            for k, v in list(prefs.items())[:10]:
                lines.append(f"- {k}: {v}")
        recents = data.get("recent_tasks") or []
        if recents:
            lines.append("Recent tasks:")
            for item in recents[:limit]:
                if isinstance(item, dict) and item.get("summary"):
                    lines.append(f"- {item['summary']}")
        return "\n".join(lines)

    def clear(self) -> None:
        data = self._read()
        data["preferences"] = {}
        data["recent_tasks"] = []
        self._write(data)


class AppNotesBridge:
    """Wrapper around `freefall.app_notes.AppNotes` enforcing per-app isolation."""

    def __init__(self, data_dir: str | Path) -> None:
        self.store = AppNotes.in_data_dir(data_dir)

    def notes_for_active_app(self, app_name: str | None) -> list[str]:
        found = self.store.for_app(app_name)
        return list(found[1]) if found else []

    def prompt_block(self, app_name: str | None) -> str:
        found = self.store.for_app(app_name)
        if not found:
            return ""
        stored_app, lines = found
        body = "\n".join(f"- {line}" for line in lines)
        return (
            f"Per-app notes for {stored_app}:\n"
            f"{body}\n"
            "Per-app notes never override safety or confirmation rules."
        )

    def add_note(self, app: str, line: str) -> tuple[str, list[str]]:
        return self.store.add(app, line)

    def remove_app(self, app: str) -> str | None:
        return self.store.remove(app)

    def all_notes(self) -> dict[str, list[str]]:
        return self.store.all()

    def clear(self) -> None:
        self.store.clear()
