"""Rotating scrubbed log and diagnostic report builder with secret redaction."""

from __future__ import annotations

import os
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from freefall import typed_text
from freefall.redact import redact


def _scrub(text: str) -> str:
    if not text:
        return ""
    return typed_text.scrub(redact(str(text)))


class RotatingScrubbedLog:
    """Writes scrubbed log lines and rotates `chief.log` -> `chief.1.log`..`chief.3.log`."""

    def __init__(
        self,
        log_dir: str | Path,
        base_name: str = "chief.log",
        max_bytes: int = 64 * 1024,
        backups: int = 3,
    ) -> None:
        self.log_dir = Path(log_dir).expanduser()
        self.base_name = base_name
        self.path = self.log_dir / base_name
        self.max_bytes = max(1024, int(max_bytes))
        self.backups = max(1, int(backups))

    def _backup_path(self, index: int) -> Path:
        stem = Path(self.base_name).stem
        suffix = Path(self.base_name).suffix
        return self.log_dir / f"{stem}.{index}{suffix}"

    def _rotate_if_needed(self, incoming_bytes: int) -> None:
        try:
            current_size = self.path.stat().st_size
        except FileNotFoundError:
            return
        if current_size + incoming_bytes <= self.max_bytes:
            return
        oldest = self._backup_path(self.backups)
        oldest.unlink(missing_ok=True)
        for i in range(self.backups - 1, 0, -1):
            src = self._backup_path(i)
            if src.exists():
                os.replace(src, self._backup_path(i + 1))
        if self.path.exists():
            os.replace(self.path, self._backup_path(1))

    def write(self, message: str, level: str = "INFO") -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        safe_msg = _scrub(message).replace("\r\n", " ").replace("\n", " ")
        line = f"[{stamp}] [{level.upper()}] {safe_msg}\n"
        encoded = line.encode("utf-8", errors="replace")
        self._rotate_if_needed(len(encoded))
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(line)

    def read_tail(self, max_bytes: int = 64 * 1024) -> str:
        """Read up to the last `max_bytes` across rotated log files, oldest to newest."""
        files = [self._backup_path(i) for i in range(self.backups, 0, -1)] + [self.path]
        chunks: list[bytes] = []
        total = 0
        # Walk newest first so we keep the most recent tail bytes.
        for f in reversed(files):
            if not f.exists():
                continue
            data = f.read_bytes()
            need = max_bytes - total
            if need <= 0:
                break
            if len(data) > need:
                chunks.append(data[-need:])
                total += need
                break
            chunks.append(data)
            total += len(data)
        combined = b"".join(reversed(chunks)).decode("utf-8", errors="replace")
        return _scrub(combined)


def _freefall_version() -> str:
    try:
        import freefall

        return str(getattr(freefall, "__version__", "0.3.0"))
    except Exception:
        return "unknown"


def build_diagnostic_report(
    *,
    chief_version: str = "0.3.0",
    mode: str = "dry-run",
    capture_mode: str = "full-screen",
    provider: str = "gemini",
    model: str = "unknown",
    key_env_names: Iterable[str] = ("GEMINI_API_KEY",),
    active_app: str = "",
    last_task: str = "",
    last_error: str = "",
    log_tail: str = "",
    extra_notes: str = "",
) -> str:
    """Build a shareable diagnostic report with all secret values scrubbed."""
    key_lines = []
    for env_name in key_env_names:
        status = "saved" if os.environ.get(env_name) else "missing"
        key_lines.append(f"  - {env_name}: {status}")

    sections = [
        "=== Chief Diagnostic Report ===",
        f"Generated: {datetime.now(timezone.utc).isoformat()}",
        f"Chief version: {chief_version}",
        f"Freefall package version: {_freefall_version()}",
        f"OS: {platform.platform()}",
        f"Python: {sys.version.split()[0]}",
        f"Mode: {mode}",
        f"Capture mode: {capture_mode}",
        f"Provider / Model: {provider}:{model}",
        f"Active / Target app: {active_app or '(none)'}",
        "API keys (presence only):",
        *key_lines,
        f"Last task: {last_task or '(none)'}",
        f"Last problem: {last_error or '(none)'}",
    ]
    if extra_notes:
        sections.append(f"Notes: {extra_notes}")
    sections.append("--- Recent Logs (up to 64 KB, redacted) ---")
    sections.append(log_tail or "(no logs)")
    report = "\n".join(sections)
    return _scrub(report)
