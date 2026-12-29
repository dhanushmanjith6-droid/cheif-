"""CHIEF 5.0 Extension #13 — Authenticated Local Companion Access (No Public Exposure)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any


class CompanionAccessService:
    """HMAC-authenticated device pairing for status/approval/pause/resume/stop only.

    Security invariant: NEVER exposes raw mouse/keyboard/desktop-control endpoints externally.
    """

    ALLOWED_SCOPES = frozenset({"status", "notifications", "approve", "pause", "resume", "emergency_stop"})

    def __init__(self, *, master_secret: bytes | None = None) -> None:
        self._secret = master_secret or secrets.token_bytes(32)
        self._paired: dict[str, dict[str, Any]] = {}

    def pair_device(self, device_id: str, scopes: list[str] | None = None, *, ttl_s: float = 86400.0) -> dict[str, Any]:
        req_scopes = set(scopes or ["status", "notifications", "pause", "resume", "emergency_stop"])
        denied = req_scopes - self.ALLOWED_SCOPES
        if denied:
            return {"ok": False, "error": f"Disallowed companion scopes: {sorted(denied)}"}
        exp = time.time() + max(60.0, float(ttl_s))
        payload = f"{device_id}|{int(exp)}|{','.join(sorted(req_scopes))}".encode("utf-8")
        token = hmac.new(self._secret, payload, hashlib.sha256).hexdigest()
        self._paired[device_id] = {"scopes": sorted(req_scopes), "expires_at": exp, "token_hash": hashlib.sha256(token.encode()).hexdigest()}
        return {"ok": True, "device_id": device_id, "token": token, "scopes": sorted(req_scopes), "expires_at": exp}

    def authorize(self, device_id: str, token: str, required_scope: str) -> tuple[bool, str]:
        if required_scope not in self.ALLOWED_SCOPES:
            return False, f"Scope '{required_scope}' is never exposed via Companion Access."
        rec = self._paired.get(device_id)
        if rec is None:
            return False, "Unknown companion device."
        if time.time() > rec["expires_at"]:
            return False, "Companion token expired."
        got_hash = hashlib.sha256(str(token or "").encode()).hexdigest()
        if not hmac.compare_digest(got_hash, rec["token_hash"]):
            return False, "Invalid companion token."
        if required_scope not in rec["scopes"]:
            return False, f"Device lacks scope '{required_scope}'."
        return True, "authorized"

    def revoke_device(self, device_id: str) -> bool:
        return self._paired.pop(device_id, None) is not None
