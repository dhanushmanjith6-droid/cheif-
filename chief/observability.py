"""CHIEF 5.0 Extension #14 — Performance, Latency, Tool Usage, Cost & Failure Observability."""

from __future__ import annotations

import json
import threading
import time
from collections import Counter, deque
from pathlib import Path
from typing import Any

from .storage import redact_secrets


class ObservabilityTracker:
    """Tracks real task success/recovery rates, latencies, API usage/cost & failure patterns."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._speech_ms: deque[float] = deque(maxlen=200)
        self._screen_ms: deque[float] = deque(maxlen=200)
        self._model_ms: deque[float] = deque(maxlen=200)
        self._tool_counts: Counter[str] = Counter()
        self._failures: Counter[str] = Counter()
        self._tasks_ok = 0
        self._tasks_failed = 0
        self._recoveries = 0
        self._api_calls = 0
        self._api_cost_usd = 0.0

    def record_task(self, *, ok: bool, recovered: bool = False, failure_kind: str = "") -> None:
        with self._lock:
            if ok:
                self._tasks_ok += 1
            else:
                self._tasks_failed += 1
                if failure_kind:
                    self._failures[redact_secrets(failure_kind)[:60]] += 1
            if recovered:
                self._recoveries += 1

    def record_tool(self, tool_name: str) -> None:
        with self._lock:
            self._tool_counts[str(tool_name)[:60]] += 1

    def record_latency(self, kind: str, ms: float) -> None:
        val = max(0.0, float(ms))
        with self._lock:
            if kind == "speech_to_action":
                self._speech_ms.append(val)
            elif kind == "screen_to_action":
                self._screen_ms.append(val)
            else:
                self._model_ms.append(val)

    def record_api_usage(self, *, estimated_cost_usd: float = 0.0) -> None:
        with self._lock:
            self._api_calls += 1
            self._api_cost_usd += max(0.0, float(estimated_cost_usd))

    @staticmethod
    def _avg(buf: deque[float]) -> float:
        return round(sum(buf) / len(buf), 2) if buf else 0.0

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            total = self._tasks_ok + self._tasks_failed
            return {
                "timestamp": time.time(),
                "task_total": total,
                "task_success_rate": round(self._tasks_ok / total, 3) if total else 1.0,
                "recovery_count": self._recoveries,
                "avg_speech_to_action_ms": self._avg(self._speech_ms),
                "avg_screen_to_action_ms": self._avg(self._screen_ms),
                "avg_model_latency_ms": self._avg(self._model_ms),
                "api_calls": self._api_calls,
                "estimated_api_cost_usd": round(self._api_cost_usd, 6),
                "top_tools": dict(self._tool_counts.most_common(12)),
                "top_failures": dict(self._failures.most_common(8)),
            }

    def export_redacted(self, out_path: str | Path) -> Path:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(redact_secrets(json.dumps(self.snapshot(), indent=2)), encoding="utf-8")
        return p
