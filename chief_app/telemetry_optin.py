"""P2 & P1 — Strictly Opt-In Redacted Telemetry & Six-Clock JSONL Run Logger.

- `enabled=False` by default (zero background telemetry unless explicitly opted in).
- Always writes local owner-only 6-clock run logs (`runs/<run_id>.jsonl`) for
  `chief replay`, scrubbed through `freefall.redact.redact` and `freefall.typed_text.scrub`.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from freefall import typed_text
from freefall.redact import redact

from .history import StepTiming


def _scrub(text: str) -> str:
    return typed_text.scrub(redact(str(text or "")))


class OptInTelemetryStore:
    """Manage opt-in redacted telemetry (`enabled=False` by default) and 6-clock JSONL runs."""

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir).expanduser()
        self.runs_dir = self.data_dir / "runs"
        self.settings_path = self.data_dir / "telemetry.json"

    @property
    def enabled(self) -> bool:
        try:
            raw = json.loads(self.settings_path.read_text(encoding="utf-8"))
            return bool(raw.get("enabled", False))
        except Exception:
            return False

    def set_enabled(self, enabled: bool) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path.write_text(
            json.dumps({"version": 1, "enabled": bool(enabled)}, indent=2),
            encoding="utf-8",
        )

    def record_run_step(
        self,
        run_id: str,
        *,
        command: str,
        mode: str,
        status: str,
        timing: StepTiming,
        provider: str = "",
    ) -> Path:
        """Append one 6-clock timing entry to `runs/<run_id>.jsonl` (always local & scrubbed)."""
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        safe_id = "".join(c for c in (run_id or uuid.uuid4().hex[:10]) if c.isalnum() or c in "-_")[:32]
        path = self.runs_dir / f"{safe_id}.jsonl"
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "run_id": safe_id,
            "command": _scrub(command)[:160],
            "mode": _scrub(mode),
            "status": _scrub(status),
            "provider": _scrub(provider),
            "timing": asdict(timing),
            "total_ms": round(timing.total_ms, 2),
        }
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

        if self.enabled:
            events_path = self.data_dir / "telemetry-events.jsonl"
            anon = {
                "ts": entry["ts"],
                "mode": entry["mode"],
                "status": entry["status"],
                "provider": entry["provider"],
                "total_ms": entry["total_ms"],
            }
            with events_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(anon, ensure_ascii=False) + "\n")
        return path

    def latest_run_entries(self) -> tuple[str, list[dict[str, Any]]]:
        """Return `(run_id, entries)` for the newest `.jsonl` run file."""
        if not self.runs_dir.exists():
            return "", []
        files = sorted(self.runs_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not files:
            return "", []
        latest = files[0]
        entries: list[dict[str, Any]] = []
        for line in latest.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue
        return latest.stem, entries

    def format_replay_table(self, run_id: str | None = None) -> str:
        """Format the Freefall 6-clock ASCII timing table (`See / Send / Think / Act / App / Check`)."""
        if run_id:
            target = self.runs_dir / f"{run_id}.jsonl"
            if not target.exists():
                return f"No run log found for run_id={run_id!r}."
            entries = [
                json.loads(ln)
                for ln in target.read_text(encoding="utf-8", errors="replace").splitlines()
                if ln.strip()
            ]
            rid = run_id
        else:
            rid, entries = self.latest_run_entries()

        if not entries:
            return "No recorded runs yet. Run `chief run --dry-run --text \"scroll down\"` first."

        lines = [
            f"Run ID: {rid} | Actions: {len(entries)}",
            f"{'Command':<28} {'Mode':<10} {'See':>6} {'Send':>6} {'Think':>7} {'Act':>6} {'App':>6} {'Check':>6} {'Total':>7}  Status",
            "-" * 102,
        ]
        for e in entries:
            t = e.get("timing") or {}
            cmd = str(e.get("command", ""))[:27]
            mode = str(e.get("mode", ""))[:10]
            see = float(t.get("see_ms", 0.0))
            send = float(t.get("send_ms", 0.0))
            think = float(t.get("think_ms", 0.0))
            act = float(t.get("act_ms", 0.0))
            app = float(t.get("app_ms", 0.0))
            chk = float(t.get("check_ms", 0.0))
            tot = see + send + think + act + app + chk
            st = str(e.get("status", "ok"))
            lines.append(
                f"{cmd:<28} {mode:<10} {see:>6.1f} {send:>6.1f} {think:>7.1f} {act:>6.1f} {app:>6.1f} {chk:>6.1f} {tot:>7.1f}  {st}"
            )
        return "\n".join(lines)
