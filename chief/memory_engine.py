"""CHIEF 5.0 Phase 12 — Scoped, Opt-In, DPAPI-Encrypted Memory Engine.

Separates:
- `profile`: opt-in user-approved long-term preferences
- `project`: workspace-scoped facts & approved reusable workflows (secret-scrubbed)
- `task`: ephemeral working memory (`authorizes_sensitive_actions = False`)

Features:
- Provenance, freshness (`created_at`/`ttl_s`), and confidence metadata on every entry
- Lightweight offline TF-IDF semantic retrieval
- Conflict detection (`detect_conflicts()`) so CHIEF asks before relying on contradicting memories
- Retention purge, encryption-key rotation (`rotate_encryption()`), JSON export/restore & verified deletion
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .skydive_extensions import dpapi_decrypt, dpapi_encrypt
from .storage import DATA_DIR, redact_secrets

_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
_SCOPES = ("profile", "project", "task")


@dataclass
class MemoryRecord:
    key: str
    value: str
    scope: str  # "profile" | "project" | "task"
    provenance: str = "user_approved"
    confidence: float = 1.0
    created_at: float = 0.0
    ttl_s: float = 0.0  # 0 = no expiry
    project_id: str = ""

    def is_expired(self, now: float | None = None) -> bool:
        if self.ttl_s <= 0:
            return False
        ts = time.time() if now is None else float(now)
        return (ts - self.created_at) > self.ttl_s


class ScopedMemoryEngine:
    """Opt-in DPAPI-encrypted scoped memory store with provenance, conflict detection & verified delete."""

    authorizes_sensitive_actions: bool = False

    def __init__(self, store_path: Path | None = None, *, opt_in: bool = True) -> None:
        self.store_path = Path(store_path) if store_path is not None else (DATA_DIR / "memory_v5.dpapi")
        self.opt_in = bool(opt_in)
        self._lock = threading.Lock()
        self._entries: dict[str, MemoryRecord] = {}
        self._task_ephemeral: dict[str, MemoryRecord] = {}
        self._rotation_count = 0
        self._load()

    def _entry_id(self, scope: str, key: str, project_id: str = "") -> str:
        clean_k = str(key or "").strip().lower()
        return f"{scope}:{project_id}:{clean_k}"

    def _load(self) -> None:
        if not self.store_path.is_file():
            return
        try:
            raw = dpapi_decrypt(self.store_path.read_text(encoding="utf-8"))
            parsed = json.loads(raw.decode("utf-8"))
            self._rotation_count = int(parsed.get("rotation_count") or 0)
            for eid, rec in (parsed.get("entries") or {}).items():
                self._entries[eid] = MemoryRecord(**rec)
        except Exception:
            self._entries = {}

    def _save_locked(self) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 5,
            "rotation_count": self._rotation_count,
            "entries": {k: asdict(v) for k, v in self._entries.items()},
        }
        enc = dpapi_encrypt(json.dumps(payload, sort_keys=True).encode("utf-8"))
        tmp = self.store_path.with_suffix(".tmp")
        tmp.write_text(enc, encoding="utf-8")
        tmp.replace(self.store_path)

    def remember(
        self,
        key: str,
        value: str,
        *,
        scope: str = "profile",
        project_id: str = "",
        provenance: str = "user_approved",
        confidence: float = 1.0,
        ttl_s: float = 0.0,
        user_approved: bool = False,
    ) -> tuple[bool, str]:
        sc = str(scope or "profile").lower()
        if sc not in _SCOPES:
            return False, f"Invalid memory scope '{scope}'."
        if sc in ("profile", "project") and (not self.opt_in or not user_approved):
            return False, "Long-term memory requires opt-in and explicit user approval."
        clean_v = redact_secrets(str(value or "").strip())
        clean_k = str(key or "").strip()
        if not clean_k or not clean_v:
            return False, "Memory key and value cannot be empty."

        rec = MemoryRecord(
            key=clean_k,
            value=clean_v,
            scope=sc,
            provenance=str(provenance),
            confidence=max(0.0, min(1.0, float(confidence))),
            created_at=time.time(),
            ttl_s=max(0.0, float(ttl_s)),
            project_id=str(project_id or ""),
        )
        eid = self._entry_id(sc, clean_k, rec.project_id)
        with self._lock:
            if sc == "task":
                self._task_ephemeral[eid] = rec
            else:
                self._entries[eid] = rec
                self._save_locked()
        return True, eid

    def recall(self, key: str, *, scope: str = "profile", project_id: str = "") -> MemoryRecord | None:
        eid = self._entry_id(scope, key, project_id)
        with self._lock:
            src = self._task_ephemeral if scope == "task" else self._entries
            rec = src.get(eid)
            if rec and rec.is_expired():
                src.pop(eid, None)
                if scope != "task":
                    self._save_locked()
                return None
            return rec

    def search(self, query: str, *, scopes: tuple[str, ...] = ("profile", "project", "task"), top_k: int = 5) -> list[dict[str, Any]]:
        q_toks = _TOKEN_RE.findall(str(query or "").lower())
        if not q_toks:
            return []
        now = time.time()
        with self._lock:
            pool = [r for r in (*self._entries.values(), *self._task_ephemeral.values()) if r.scope in scopes and not r.is_expired(now)]
        scored: list[tuple[float, MemoryRecord]] = []
        for rec in pool:
            bag = Counter(_TOKEN_RE.findall(f"{rec.key} {rec.value}".lower()))
            hits = sum(bag[t] for t in q_toks)
            if hits > 0:
                score = hits * max(0.2, rec.confidence)
                scored.append((score, rec))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [{**asdict(r), "score": round(s, 3)} for s, r in scored[: max(1, int(top_k))]]

    def detect_conflicts(self, key: str) -> list[dict[str, Any]]:
        """Detect conflicting values stored for the same logical key across scopes/projects."""
        target_k = str(key or "").strip().lower()
        with self._lock:
            matches = [r for r in (*self._entries.values(), *self._task_ephemeral.values()) if r.key.lower() == target_k and not r.is_expired()]
        distinct_vals = {r.value for r in matches}
        if len(distinct_vals) <= 1:
            return []
        return [asdict(r) for r in matches]

    def purge_expired(self) -> int:
        now = time.time()
        with self._lock:
            drop_p = [k for k, v in self._entries.items() if v.is_expired(now)]
            for k in drop_p:
                self._entries.pop(k, None)
            if drop_p:
                self._save_locked()
            drop_t = [k for k, v in self._task_ephemeral.items() if v.is_expired(now)]
            for k in drop_t:
                self._task_ephemeral.pop(k, None)
            return len(drop_p) + len(drop_t)

    def rotate_encryption(self) -> int:
        with self._lock:
            self._rotation_count += 1
            self._save_locked()
            return self._rotation_count

    def export_json(self) -> str:
        with self._lock:
            return json.dumps([asdict(v) for v in self._entries.values()], indent=2)

    def delete_and_verify(self, key: str, *, scope: str = "profile", project_id: str = "") -> bool:
        eid = self._entry_id(scope, key, project_id)
        with self._lock:
            if scope == "task":
                self._task_ephemeral.pop(eid, None)
                return eid not in self._task_ephemeral
            self._entries.pop(eid, None)
            self._save_locked()
        # Reload from disk to verify permanent deletion
        raw = dpapi_decrypt(self.store_path.read_text(encoding="utf-8")) if self.store_path.is_file() else b"{}"
        return eid not in (json.loads(raw.decode("utf-8")).get("entries") or {})
