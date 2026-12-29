"""CHIEF 5.0 Secure Credential Vault — Windows Credential Manager + DPAPI Fallback.

Stores provider API keys strictly outside Git, source code, config files, and frontend JavaScript:
- Primary (when using the default global vault on Windows): Windows Credential Manager
  (`advapi32.dll`: `CredWriteW`, `CredReadW`, `CredDeleteW`) under target `Chief:<ENV_NAME>`.
- Fallback / isolated vault (when `vault_path` is explicitly provided for tests/portability or
  when WinCred is unavailable): Current-User DPAPI-encrypted JSON vault (`secrets.dpapi`).

Security invariants:
- `key_status()` and `all_statuses()` NEVER return raw API keys, prefixes, or suffixes.
- `replace_key_verified()` validates the candidate key BEFORE overwriting the previous valid key.
- All error messages pass through `redact_secrets()`.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable

from .skydive_extensions import dpapi_decrypt, dpapi_encrypt
from .storage import DATA_DIR, redact_secrets

_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_DEFAULT_VAULT_PATH = DATA_DIR / "secrets.dpapi"

_VENDOR_ENV_KEYS: dict[str, tuple[str, ...]] = {
    "deepseek": ("DEEPSEEK_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "openrouter": ("OPENROUTER_API_KEY",),
    "openai-compatible": ("CHIEF_COMPAT_API_KEY", "OPENAI_API_KEY"),
    "picovoice": ("PICOVOICE_ACCESS_KEY",),
}

_CTRL_OR_WS_RE = re.compile(r"[\s\x00-\x1f\x7f]")


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", ctypes.wintypes.DWORD),
        ("Type", ctypes.wintypes.DWORD),
        ("TargetName", ctypes.wintypes.LPWSTR),
        ("Comment", ctypes.wintypes.LPWSTR),
        ("LastWritten", ctypes.wintypes.FILETIME),
        ("CredentialBlobSize", ctypes.wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", ctypes.wintypes.DWORD),
        ("AttributeCount", ctypes.wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", ctypes.wintypes.LPWSTR),
        ("UserName", ctypes.wintypes.LPWSTR),
    ]


def _canonical_vendor(vendor: str) -> str:
    v = str(vendor or "").strip().lower()
    return {"google": "gemini", "claude": "anthropic", "codex": "chatgpt"}.get(v, v)


def _primary_env_name(vendor: str) -> str:
    v = _canonical_vendor(vendor)
    names = _VENDOR_ENV_KEYS.get(v, ())
    return names[0] if names else ""


def sanitize_api_key_input(raw: str) -> str:
    """Trim whitespace, strip optional leading 'Bearer ', and strip one outer pair of matching quotes/angle brackets."""
    s = str(raw or "").strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'") or (s[0] == "<" and s[-1] == ">")):
        s = s[1:-1].strip()
    if s.lower().startswith("bearer "):
        cand = s[7:].strip()
        if cand and " " not in cand:
            s = cand
    return s


def validate_api_key_format(api_key: str) -> tuple[bool, str]:
    """Basic structural validation for an API key without leaking the key itself."""
    k = str(api_key or "")
    if not k:
        return False, "API key is empty."
    if _CTRL_OR_WS_RE.search(k):
        return False, "API key must not contain spaces, newlines, or control characters."
    if len(k) < 12:
        return False, "API key is too short (minimum 12 characters)."
    if len(k) > 512:
        return False, "API key exceeds maximum allowed length."
    return True, ""


def _wincred_write(target: str, secret: str) -> bool:
    if os.name != "nt" or not target:
        return False
    try:
        blob = secret.encode("utf-16-le")
        buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = _CREDENTIALW()
        cred.Flags = 0
        cred.Type = _CRED_TYPE_GENERIC
        cred.TargetName = target
        cred.Comment = "CHIEF Secure API Credential"
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
        cred.Persist = _CRED_PERSIST_LOCAL_MACHINE
        cred.AttributeCount = 0
        cred.Attributes = None
        cred.TargetAlias = None
        cred.UserName = "CHIEF"
        advapi32 = ctypes.windll.advapi32
        advapi32.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), ctypes.wintypes.DWORD]
        advapi32.CredWriteW.restype = ctypes.wintypes.BOOL
        return bool(advapi32.CredWriteW(ctypes.byref(cred), 0))
    except Exception:
        return False


def _wincred_read(target: str) -> str:
    if os.name != "nt" or not target:
        return ""
    try:
        advapi32 = ctypes.windll.advapi32
        advapi32.CredReadW.argtypes = [
            ctypes.wintypes.LPCWSTR,
            ctypes.wintypes.DWORD,
            ctypes.wintypes.DWORD,
            ctypes.POINTER(ctypes.POINTER(_CREDENTIALW)),
        ]
        advapi32.CredReadW.restype = ctypes.wintypes.BOOL
        advapi32.CredFree.argtypes = [ctypes.c_void_p]
        ptr = ctypes.POINTER(_CREDENTIALW)()
        if not advapi32.CredReadW(target, _CRED_TYPE_GENERIC, 0, ctypes.byref(ptr)):
            return ""
        try:
            cred = ptr.contents
            size = int(cred.CredentialBlobSize)
            if size <= 0 or not cred.CredentialBlob:
                return ""
            raw = bytes(cred.CredentialBlob[:size])
            try:
                return raw.decode("utf-16-le").strip("\x00 ")
            except Exception:
                return raw.decode("utf-8", errors="ignore").strip("\x00 ")
        finally:
            advapi32.CredFree(ptr)
    except Exception:
        return ""


def _wincred_delete(target: str) -> bool:
    if os.name != "nt" or not target:
        return False
    try:
        advapi32 = ctypes.windll.advapi32
        advapi32.CredDeleteW.argtypes = [ctypes.wintypes.LPCWSTR, ctypes.wintypes.DWORD, ctypes.wintypes.DWORD]
        advapi32.CredDeleteW.restype = ctypes.wintypes.BOOL
        return bool(advapi32.CredDeleteW(target, _CRED_TYPE_GENERIC, 0))
    except Exception:
        return False


class SecretVault:
    """Thread-safe OS-protected credential store (WinCred + DPAPI fallback)."""

    def __init__(
        self,
        vault_path: Path | None = None,
        *,
        use_wincred: bool | None = None,
    ) -> None:
        self._explicit_path = vault_path is not None
        self.vault_path = Path(vault_path) if vault_path is not None else _DEFAULT_VAULT_PATH
        if use_wincred is None:
            self.use_wincred = (os.name == "nt") and (not self._explicit_path)
        else:
            self.use_wincred = bool(use_wincred) and (os.name == "nt")
        self._lock = threading.Lock()
        self._cache: dict[str, str] | None = None

    def _load_dpapi_locked(self) -> dict[str, str]:
        if self._cache is not None:
            return self._cache
        data: dict[str, str] = {}
        if self.vault_path.is_file():
            try:
                raw_env = self.vault_path.read_text(encoding="utf-8").strip()
                if raw_env:
                    plain = dpapi_decrypt(raw_env)
                    parsed = json.loads(plain.decode("utf-8"))
                    if isinstance(parsed, dict):
                        data = {str(k): str(v) for k, v in parsed.items() if isinstance(v, str) and v}
            except Exception:
                data = {}
        self._cache = data
        return self._cache

    def _save_dpapi_locked(self, data: dict[str, str]) -> None:
        self.vault_path.parent.mkdir(parents=True, exist_ok=True)
        raw_bytes = json.dumps(data, sort_keys=True).encode("utf-8")
        envelope = dpapi_encrypt(raw_bytes)
        tmp = self.vault_path.with_suffix(".tmp")
        tmp.write_text(envelope, encoding="utf-8")
        tmp.replace(self.vault_path)
        self._cache = dict(data)

    def _read_env_fallback(self, env_name: str) -> str:
        val = os.getenv(env_name, "").strip()
        if val:
            return val
        if os.name == "nt" and not self._explicit_path:
            try:
                import winreg

                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as reg:
                    rval, _ = winreg.QueryValueEx(reg, env_name)
                    if str(rval).strip():
                        return str(rval).strip()
            except Exception:
                pass
        return ""

    def save_key(self, vendor: str, api_key: str) -> tuple[bool, str]:
        """Validate and persist `api_key` in WinCred or DPAPI-encrypted storage."""
        env_name = _primary_env_name(vendor)
        if not env_name:
            return False, f"Provider '{vendor}' does not use an API key."
        clean = sanitize_api_key_input(api_key)
        ok_fmt, err = validate_api_key_format(clean)
        if not ok_fmt:
            return False, err

        target = f"Chief:{env_name}"
        if self.use_wincred and _wincred_write(target, clean):
            # Remove any stale legacy WinCred entry and stale DPAPI copy so Chief:<ENV> stays the sole source
            _wincred_delete(env_name)
            with self._lock:
                data = self._load_dpapi_locked()
                if env_name in data:
                    data.pop(env_name, None)
                    self._save_dpapi_locked(data)
            return True, "wincred"

        if self.use_wincred:
            # Ensure stale WinCred entries cannot silently shadow the newly saved DPAPI key
            _wincred_delete(target)
            _wincred_delete(env_name)
        with self._lock:
            data = self._load_dpapi_locked()
            data[env_name] = clean
            self._save_dpapi_locked(data)
        return True, "dpapi"

    def get_key(self, vendor: str, *, include_env: bool = True) -> tuple[str, str]:
        """Retrieve `(api_key, source)` strictly inside the backend (never expose to frontend)."""
        v = _canonical_vendor(vendor)
        env_names = _VENDOR_ENV_KEYS.get(v, ())
        for env_name in env_names:
            if self.use_wincred:
                cred = _wincred_read(f"Chief:{env_name}")
                if cred:
                    return cred, "wincred"
            with self._lock:
                data = self._load_dpapi_locked()
                val = data.get(env_name, "")
                if val:
                    return val, "dpapi"
            if include_env:
                ev = self._read_env_fallback(env_name)
                if ev:
                    return ev, "env"
            if self.use_wincred:
                legacy = _wincred_read(env_name)
                if legacy:
                    return legacy, "wincred"
        return "", "unset"

    def remove_key(self, vendor: str) -> tuple[bool, str]:
        """Remove stored credentials for `vendor` from WinCred and DPAPI vault."""
        v = _canonical_vendor(vendor)
        env_names = _VENDOR_ENV_KEYS.get(v, ())
        if not env_names:
            return False, f"Provider '{vendor}' does not use an API key."
        removed_any = False
        if self.use_wincred:
            for env_name in env_names:
                if _wincred_delete(f"Chief:{env_name}"):
                    removed_any = True
                if _wincred_delete(env_name):
                    removed_any = True
        with self._lock:
            data = self._load_dpapi_locked()
            for env_name in env_names:
                if env_name in data:
                    data.pop(env_name, None)
                    removed_any = True
            if removed_any or self.vault_path.is_file():
                self._save_dpapi_locked(data)
        still_env = any(bool(self._read_env_fallback(e)) for e in env_names) if not self._explicit_path else False
        if still_env:
            return True, "Removed from secure vault (an external environment variable is still active)."
        if removed_any:
            return True, "Removed API key from secure storage."
        return True, "No stored API key found to remove."

    def key_status(self, vendor: str, *, include_env: bool = True) -> dict[str, Any]:
        """Return safe non-secret credential metadata for UI display."""
        v = _canonical_vendor(vendor)
        key, src = self.get_key(v, include_env=include_env)
        configured = bool(key)
        return {
            "vendor": v,
            "env_var": _primary_env_name(v),
            "configured": configured,
            "source": src,
            "masked": "••••••••••••" if configured else "",
            "storage_backend": "Windows Credential Manager" if src == "wincred" else ("DPAPI Encrypted Vault" if src == "dpapi" else ("Environment Variable" if src == "env" else "Not configured")),
        }

    def all_statuses(self) -> dict[str, dict[str, Any]]:
        return {v: self.key_status(v) for v in _VENDOR_ENV_KEYS}

    def diagnose_credential_sources(self, vendor: str) -> dict[str, Any]:
        """Return strictly non-secret booleans showing which stores hold a key and which source is active."""
        v = _canonical_vendor(vendor)
        env_names = _VENDOR_ENV_KEYS.get(v, ())
        wincred_chief = any(bool(_wincred_read(f"Chief:{e}")) for e in env_names) if self.use_wincred else False
        wincred_legacy = any(bool(_wincred_read(e)) for e in env_names) if self.use_wincred else False
        with self._lock:
            dpapi_data = self._load_dpapi_locked()
            dpapi_present = any(bool(dpapi_data.get(e)) for e in env_names)
        proc_env = any(bool(os.getenv(e, "").strip()) for e in env_names)
        active_key, active_src = self.get_key(v, include_env=True)
        return {
            "vendor": v,
            "configured": bool(active_key),
            "active_source": active_src,
            "sources": {
                "wincred_chief": wincred_chief,
                "wincred_legacy": wincred_legacy,
                "dpapi": dpapi_present,
                "process_env": proc_env,
            },
        }

    def replace_key_verified(
        self,
        vendor: str,
        new_key: str,
        validator_fn: Callable[[str], dict[str, Any]],
    ) -> dict[str, Any]:
        """Validate `new_key` first; overwrite previous key ONLY if validation succeeds."""
        v = _canonical_vendor(vendor)
        clean = sanitize_api_key_input(new_key)
        ok_fmt, fmt_err = validate_api_key_format(clean)
        if not ok_fmt:
            return {
                "ok": False,
                "replaced": False,
                "preserved_previous": bool(self.get_key(v)[0]),
                "error": fmt_err,
                "status": self.key_status(v),
            }

        try:
            check = dict(validator_fn(clean) or {})
        except Exception as exc:
            check = {"ok": False, "error": redact_secrets(str(exc), extra=(clean,))}

        if not check.get("ok"):
            err_msg = redact_secrets(str(check.get("error") or "API validation failed."), extra=(clean,))
            return {
                "ok": False,
                "replaced": False,
                "preserved_previous": bool(self.get_key(v)[0]),
                "error": err_msg,
                "validation": check,
                "status": self.key_status(v),
            }

        ok_save, src = self.save_key(v, clean)
        if not ok_save:
            return {
                "ok": False,
                "replaced": False,
                "preserved_previous": bool(self.get_key(v)[0]),
                "error": src,
                "status": self.key_status(v),
            }

        return {
            "ok": True,
            "replaced": True,
            "preserved_previous": False,
            "source": src,
            "validation": check,
            "status": self.key_status(v),
        }


_GLOBAL_VAULT = SecretVault()


def get_default_vault() -> SecretVault:
    return _GLOBAL_VAULT
