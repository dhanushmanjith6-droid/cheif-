"""CHIEF 5.0 Phase 17 — Tamper-Evident Hash-Chained Audit Log, Least-Privilege Profiles,
Network Allowlist Policy, Signed Update Verifier & Exportable Security Report.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .contracts import AuditChainEntry, PermissionScope
from .storage import redact_secrets

GENESIS_HASH = "0" * 64

LEAST_PRIVILEGE_PROFILES: dict[str, frozenset[PermissionScope]] = {
    "strict_readonly": frozenset({PermissionScope.OBSERVE, PermissionScope.READ_FILES}),
    "workspace_only": frozenset({PermissionScope.OBSERVE, PermissionScope.READ_FILES, PermissionScope.WRITE_FILES}),
    "coding_sandbox": frozenset({PermissionScope.OBSERVE, PermissionScope.READ_FILES, PermissionScope.WRITE_FILES, PermissionScope.RUN_COMMANDS}),
    "standard_desktop": frozenset({PermissionScope.OBSERVE, PermissionScope.CONTROL_UI, PermissionScope.READ_FILES, PermissionScope.WRITE_FILES, PermissionScope.RUN_COMMANDS, PermissionScope.BROWSER_NET}),
}


def _compute_entry_hash(seq: int, ts: float, event_type: str, payload: dict[str, Any], prev_hash: str) -> str:
    canonical = json.dumps(
        {"seq": seq, "ts": round(ts, 6), "event_type": event_type, "payload": payload, "prev_hash": prev_hash},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class TamperEvidentAuditLog:
    """Append-only SHA-256 hash-chained JSONL audit log detecting any modification, deletion, or injection."""

    def __init__(self, log_path: str | Path) -> None:
        self.log_path = Path(log_path).resolve(strict=False)
        self._lock = threading.Lock()
        self._seq = 0
        self._last_hash = GENESIS_HASH
        self._sync_tail()

    def _sync_tail(self) -> None:
        if not self.log_path.is_file():
            return
        lines = [ln for ln in self.log_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
        if not lines:
            return
        try:
            last = json.loads(lines[-1])
            self._seq = int(last.get("seq") or 0)
            self._last_hash = str(last.get("entry_hash") or GENESIS_HASH)
        except Exception:
            pass

    def append(self, event_type: str, payload: dict[str, Any] | None = None) -> AuditChainEntry:
        clean_payload = {str(k): redact_secrets(str(v)) if isinstance(v, str) else v for k, v in (payload or {}).items()}
        with self._lock:
            self._seq += 1
            ts = round(time.time(), 6)
            eh = _compute_entry_hash(self._seq, ts, str(event_type), clean_payload, self._last_hash)
            entry = AuditChainEntry(seq=self._seq, timestamp=ts, event_type=str(event_type), payload=clean_payload, prev_hash=self._last_hash, entry_hash=eh)
            self._last_hash = eh
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            row = {
                "seq": entry.seq,
                "ts": entry.timestamp,
                "event_type": entry.event_type,
                "payload": entry.payload,
                "prev_hash": entry.prev_hash,
                "entry_hash": entry.entry_hash,
            }
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, sort_keys=True) + "\n")
            return entry

    def verify_chain(self) -> tuple[bool, int, str]:
        if not self.log_path.is_file():
            return True, 0, "empty"
        prev = GENESIS_HASH
        count = 0
        for idx, line in enumerate(self.log_path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except Exception:
                return False, count, f"Corrupt JSON at line {idx}"
            if row.get("prev_hash") != prev:
                return False, count, f"Broken hash chain link at seq={row.get('seq')} (line {idx})"
            expected = _compute_entry_hash(int(row["seq"]), float(row["ts"]), str(row["event_type"]), dict(row.get("payload") or {}), prev)
            if row.get("entry_hash") != expected:
                return False, count, f"Tampered payload hash at seq={row.get('seq')} (line {idx})"
            prev = expected
            count += 1
        return True, count, "ok"


@dataclass(frozen=True)
class NetworkAllowlistPolicy:
    allowed_hosts: frozenset[str]
    allow_localhost: bool = True

    def is_allowed(self, url: str) -> tuple[bool, str]:
        p = urlparse(str(url or ""))
        if p.scheme not in ("http", "https", "ws", "wss"):
            return False, f"Scheme '{p.scheme}' denied by network policy."
        host = (p.hostname or "").lower()
        if self.allow_localhost and host in ("127.0.0.1", "localhost", "::1"):
            return True, ""
        if any(host == a.lower() or host.endswith("." + a.lower().lstrip(".")) for a in self.allowed_hosts):
            return True, ""
        return False, f"Host '{host}' is not in network allowlist."


def sign_update_manifest(manifest: dict[str, Any], secret_key: bytes) -> dict[str, Any]:
    body = {k: v for k, v in manifest.items() if k != "signature"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(secret_key, canonical, hashlib.sha256).hexdigest()
    return {**body, "signature": sig}


def verify_signed_update_manifest(manifest: dict[str, Any], payload_dir: str | Path, secret_key: bytes) -> tuple[bool, str]:
    sig = str(manifest.get("signature") or "")
    if not sig:
        return False, "Missing update manifest signature."
    body = {k: v for k, v in manifest.items() if k != "signature"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    expected = hmac.new(secret_key, canonical, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False, "Invalid update manifest signature."
    base = Path(payload_dir)
    for rel, want_sha in (manifest.get("files") or {}).items():
        fp = base / rel
        if not fp.is_file():
            return False, f"Missing update payload file: {rel}"
        got = hashlib.sha256(fp.read_bytes()).hexdigest()
        if got != str(want_sha).lower():
            return False, f"SHA-256 mismatch on update file: {rel}"
    return True, "verified"


def export_security_report(audit_log: TamperEvidentAuditLog, *, out_path: str | Path | None = None) -> dict[str, Any]:
    ok, entries, detail = audit_log.verify_chain()
    rep = {
        "generated_at": time.time(),
        "audit_chain_valid": ok,
        "audit_entries": entries,
        "audit_detail": detail,
        "least_privilege_profiles": {k: sorted(s.value for s in v) for k, v in LEAST_PRIVILEGE_PROFILES.items()},
        "boundaries_enforced": [
            "password_fields_blocked",
            "uac_locked_desktop_paused",
            "captcha_never_bypassed",
            "unc_ads_vault_paths_blocked",
            "prompt_injection_quarantined",
            "non_vision_image_payloads_blocked",
            "wincred_dpapi_secret_vault",
        ],
    }
    if out_path is not None:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(rep, indent=2), encoding="utf-8")
    return rep
