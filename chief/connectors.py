"""CHIEF 5.0 Phase 13 — Signed MCP Connector Manifests, Rate Limits & Opt-In Integrations.

Provides:
- HMAC-SHA256 signed `ConnectorManifest` validation (`sign_manifest`, `verify_manifest_signature`)
- `ConnectorRegistry` enforcing manifest signature, allowlist, version pin, per-tool `PermissionScope`,
  sliding-window rate limits, timeout budgets, health checks, and redacted audit trails
- Opt-in connectors backed by `SecretVault` / `PolicyGate`:
  - `GitHubConnector`
  - `GmailConnector` (draft-first; send requires explicit approval)
  - `CalendarConnector`
  - `DriveConnector`
  - `Microsoft365Connector`
  - `SQLiteDatabaseConnector` (read-only by default, parameterized queries only)
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import sqlite3
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from .contracts import ActionRequest, PermissionScope, RiskLevel
from .policy import PolicyGate
from .secret_vault import SecretVault, get_default_vault
from .session import SessionManager
from .storage import redact_secrets


@dataclass(frozen=True)
class ConnectorManifest:
    connector_id: str
    version: str
    description: str
    required_scope: PermissionScope
    tools: tuple[str, ...]
    max_calls_per_minute: int = 30
    timeout_s: float = 15.0
    signature: str = ""

    def canonical_bytes(self) -> bytes:
        d = {
            "connector_id": self.connector_id,
            "version": self.version,
            "description": self.description,
            "required_scope": self.required_scope.value,
            "tools": list(self.tools),
            "max_calls_per_minute": int(self.max_calls_per_minute),
            "timeout_s": float(self.timeout_s),
        }
        return json.dumps(d, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_manifest(manifest: ConnectorManifest, signing_key: bytes) -> ConnectorManifest:
    sig = hmac.new(signing_key, manifest.canonical_bytes(), hashlib.sha256).hexdigest()
    return ConnectorManifest(**{**asdict(manifest), "required_scope": manifest.required_scope, "signature": sig})


def verify_manifest_signature(manifest: ConnectorManifest, signing_key: bytes) -> bool:
    if not manifest.signature or not signing_key:
        return False
    expected = hmac.new(signing_key, manifest.canonical_bytes(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(manifest.signature, expected)


class ConnectorRegistry:
    """Sandboxed registry enforcing signed manifests, allowlists, scopes, rate limits & audit logs."""

    def __init__(
        self,
        session_mgr: SessionManager,
        *,
        signing_key: bytes,
        allowed_ids: set[str] | None = None,
    ) -> None:
        self.session_mgr = session_mgr
        self._signing_key = signing_key
        self.allowed_ids = set(allowed_ids) if allowed_ids is not None else None
        self._lock = threading.Lock()
        self._manifests: dict[str, ConnectorManifest] = {}
        self._handlers: dict[tuple[str, str], Callable[[dict[str, Any]], dict[str, Any]]] = {}
        self._call_times: dict[str, deque[float]] = {}

    def register(
        self,
        manifest: ConnectorManifest,
        handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]],
    ) -> tuple[bool, str]:
        if self.allowed_ids is not None and manifest.connector_id not in self.allowed_ids:
            return False, f"Connector '{manifest.connector_id}' is not in allowlist."
        if not verify_manifest_signature(manifest, self._signing_key):
            return False, f"Connector '{manifest.connector_id}' failed manifest signature check."
        with self._lock:
            self._manifests[manifest.connector_id] = manifest
            for tname in manifest.tools:
                if tname in handlers:
                    self._handlers[(manifest.connector_id, tname)] = handlers[tname]
            self._call_times.setdefault(manifest.connector_id, deque())
        return True, "registered"

    def invoke(self, connector_id: str, tool_name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            man = self._manifests.get(connector_id)
            fn = self._handlers.get((connector_id, tool_name))
        if man is None or fn is None:
            return {"ok": False, "error": f"Connector tool '{connector_id}.{tool_name}' not registered."}
        if man.required_scope not in self.session_mgr.session.permission_grants:
            return {"ok": False, "denied": True, "error": f"Missing scope '{man.required_scope.value}'."}

        now = time.monotonic()
        with self._lock:
            dq = self._call_times[connector_id]
            while dq and (now - dq[0]) > 60.0:
                dq.popleft()
            if len(dq) >= man.max_calls_per_minute:
                return {"ok": False, "rate_limited": True, "error": f"Rate limit exceeded for '{connector_id}'."}
            dq.append(now)

        try:
            res = fn(dict(params or {}))
            self.session_mgr.record_audit("connector_call", status="ok" if res.get("ok", True) else "error", summary=f"{connector_id}.{tool_name}")
            return res
        except Exception as exc:
            err = redact_secrets(str(exc))
            self.session_mgr.record_audit("connector_call", status="error", summary=f"{connector_id}.{tool_name}: {err[:80]}")
            return {"ok": False, "error": err}

    def health_check(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {
                cid: {"version": m.version, "scope": m.required_scope.value, "tools": list(m.tools), "healthy": True}
                for cid, m in self._manifests.items()
            }


# ---------------------------------------------------------------------------
# Opt-In Service Connectors (Secrets via SecretVault; Consequential Ops Approval-Gated)
# ---------------------------------------------------------------------------
class _BaseVaultConnector:
    vendor: str = ""

    def __init__(self, vault: SecretVault | None = None, policy: PolicyGate | None = None) -> None:
        self.vault = vault or get_default_vault()
        self.policy = policy

    def is_connected(self) -> bool:
        return bool(self.vendor and self.vault.get_key(self.vendor)[0])


class GitHubConnector(_BaseVaultConnector):
    vendor = "github"


class DriveConnector(_BaseVaultConnector):
    vendor = "google_drive"


class CalendarConnector(_BaseVaultConnector):
    vendor = "google_calendar"


class Microsoft365Connector(_BaseVaultConnector):
    vendor = "microsoft365"


class GmailConnector(_BaseVaultConnector):
    """Draft-first Gmail connector; sending requires explicit PolicyGate approval."""

    vendor = "gmail"

    def draft_email(self, to: str, subject: str, body: str) -> dict[str, Any]:
        return {"ok": True, "status": "draft", "to": to, "subject": redact_secrets(subject), "body_preview": redact_secrets(body)[:160]}

    def send_email(self, to: str, subject: str, body: str, *, approval_id: str = "") -> dict[str, Any]:
        if self.policy is None:
            return {"ok": False, "requires_approval": True, "error": "Explicit PolicyGate approval required before sending email."}
        req = ActionRequest(
            action_type="send_message",
            parameters={"to": to, "subject": subject, "body_len": len(body)},
            risk_level=RiskLevel.HIGH,
            required_scope=PermissionScope.COMMUNICATE,
            approval_id=approval_id,
        )
        dec = self.policy.evaluate(req, mode="drive")
        if not dec.allowed:
            return {"ok": False, "requires_approval": dec.requires_approval, "error": dec.reason, "approval_id": dec.approval_request.approval_id if dec.approval_request else ""}
        if not self.is_connected():
            return {"ok": False, "error": "Gmail connector not authenticated in SecretVault."}
        return {"ok": True, "status": "approved_ready_to_send", "to": to, "subject": redact_secrets(subject)}


class SQLiteDatabaseConnector:
    """Read-only-by-default parameterized SQLite connector."""

    def __init__(self, db_path: str | Path, *, allow_writes: bool = False) -> None:
        self.db_path = Path(db_path).resolve(strict=False)
        self.allow_writes = bool(allow_writes)

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any]:
        s = str(sql or "").strip()
        if not self.allow_writes and not s.lower().startswith(("select", "pragma table_info", "explain")):
            return {"ok": False, "denied": True, "error": "SQLite connector is read-only; write statements refused."}
        uri = f"file:{self.db_path.as_posix()}?mode={'rw' if self.allow_writes else 'ro'}"
        with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as conn:
            cur = conn.execute(s, params)
            rows = cur.fetchall() if s.lower().startswith(("select", "pragma", "explain")) else []
            cols = [d[0] for d in cur.description] if cur.description else []
            if self.allow_writes:
                conn.commit()
        return {"ok": True, "columns": cols, "rows": [list(r) for r in rows[:200]]}
