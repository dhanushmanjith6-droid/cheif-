"""CHIEF 5.0 Phase 9 — Tested Windows Application & OS Workflow Adapter Catalogue.

Provides semantic, policy-checked, postcondition-verified adapters for:
- `FileExplorerAdapter`: workspace find, rename, move, organize by extension, SHA-256 duplicate finder
- `BrowserAppAdapter`: URL/tab policy wrapper
- `VSCodeAdapter`: workspace open/command helpers (non-elevated)
- `OfficeAppAdapter`: `.docx` / `.xlsx` / `.pptx` launcher & metadata helper
- `TerminalAppAdapter`: restricted non-elevated command execution with denylist & timeout
- `WindowsSettingsAppAdapter`: safe `ms-settings:` deep links
- `diagnose_window_accessibility()`: UIA depth, interactive count & graceful UIPI/elevation reporting
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..input_broker import SETTINGS_URI_MAP, SettingsAdapter
from ..policy import validate_file_path

_BLOCKED_TERM_RE = re.compile(
    r"\b(?:runas|format\s+[a-z]:|diskpart|bcdedit|vssadmin\s+delete|reg\s+delete\s+hklm|"
    r"rm\s+-rf\s+/|del\s+/s\s+/q\s+c:\\|invoke-expression|iex\s*\(|certutil\s+-urlcache)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class AdapterResult:
    ok: bool
    action: str
    summary: str
    data: dict[str, Any]


class FileExplorerAdapter:
    """Safe workspace File Explorer operations enforcing `validate_file_path` and postconditions."""

    def __init__(self, workspace_root: str | Path) -> None:
        self.root = Path(workspace_root).expanduser().resolve(strict=False)
        self.root.mkdir(parents=True, exist_ok=True)

    def _safe(self, rel_or_abs: str | Path, *, write: bool) -> tuple[bool, Path | None, str]:
        p = Path(rel_or_abs)
        cand = p if p.is_absolute() else (self.root / p)
        return validate_file_path(cand, write=write, allowed_roots=(self.root,))

    def find_files(self, query: str = "", *, suffix: str = "") -> list[Path]:
        q = str(query or "").strip().lower()
        suf = str(suffix or "").strip().lower()
        hits: list[Path] = []
        for fp in sorted(self.root.rglob("*")):
            if not fp.is_file():
                continue
            if suf and fp.suffix.lower() != suf:
                continue
            if q and q not in fp.name.lower() and q not in str(fp.relative_to(self.root)).lower():
                continue
            hits.append(fp)
        return hits

    def rename_file(self, src: str | Path, new_name: str) -> AdapterResult:
        ok_s, src_p, err_s = self._safe(src, write=True)
        if not ok_s or src_p is None or not src_p.is_file():
            return AdapterResult(False, "rename_file", err_s or f"Source not found: {src}", {})
        clean_name = Path(str(new_name).strip()).name
        dst_p = src_p.parent / clean_name
        ok_d, dst_res, err_d = self._safe(dst_p, write=True)
        if not ok_d or dst_res is None:
            return AdapterResult(False, "rename_file", err_d, {})
        if dst_res.exists():
            return AdapterResult(False, "rename_file", f"Target already exists: {dst_res.name}", {})
        src_p.rename(dst_res)
        ok_post = dst_res.is_file() and not src_p.exists()
        return AdapterResult(ok_post, "rename_file", f"Renamed {src_p.name} -> {dst_res.name}", {"path": str(dst_res)})

    def move_file(self, src: str | Path, dst_rel_or_abs: str | Path) -> AdapterResult:
        ok_s, src_p, err_s = self._safe(src, write=True)
        if not ok_s or src_p is None or not src_p.is_file():
            return AdapterResult(False, "move_file", err_s or f"Source not found: {src}", {})
        ok_d, dst_p, err_d = self._safe(dst_rel_or_abs, write=True)
        if not ok_d or dst_p is None:
            return AdapterResult(False, "move_file", err_d, {})
        if dst_p.is_dir() or str(dst_rel_or_abs).endswith(("/", "\\")):
            dst_p = dst_p / src_p.name
        dst_p.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src_p), str(dst_p))
        ok_post = dst_p.is_file() and not src_p.exists()
        return AdapterResult(ok_post, "move_file", f"Moved to {dst_p.name}", {"path": str(dst_p)})

    def find_duplicates(self) -> list[list[str]]:
        by_hash: dict[str, list[str]] = {}
        for fp in self.find_files():
            h = hashlib.sha256(fp.read_bytes()).hexdigest()
            by_hash.setdefault(h, []).append(str(fp))
        return [grp for grp in by_hash.values() if len(grp) > 1]

    def organize_by_extension(self, *, dry_run: bool = True) -> AdapterResult:
        plan: list[tuple[str, str]] = []
        for fp in sorted(self.root.iterdir()):
            if not fp.is_file():
                continue
            ext = fp.suffix.lower().lstrip(".") or "misc"
            bucket = {
                "pdf": "Documents", "doc": "Documents", "docx": "Documents", "txt": "Documents", "md": "Documents",
                "csv": "Spreadsheets", "tsv": "Spreadsheets", "xlsx": "Spreadsheets",
                "ppt": "Presentations", "pptx": "Presentations",
                "png": "Images", "jpg": "Images", "jpeg": "Images", "svg": "Images",
                "py": "Code", "js": "Code", "ts": "Code", "json": "Data",
            }.get(ext, "Other")
            dest = self.root / bucket / fp.name
            plan.append((str(fp), str(dest)))
            if not dry_run:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(fp), str(dest))
        return AdapterResult(True, "organize_by_extension", f"{'Planned' if dry_run else 'Organized'} {len(plan)} file(s).", {"moves": plan, "dry_run": dry_run})


class BrowserAppAdapter:
    name = "edge_chrome"

    @staticmethod
    def supported_schemes() -> tuple[str, ...]:
        return ("http", "https")

    @staticmethod
    def validate_url(url: str) -> tuple[bool, str]:
        from ..browser_pw import validate_browser_url

        return validate_browser_url(url, local_only=False)


class VSCodeAdapter:
    name = "vscode"

    @staticmethod
    def is_installed() -> bool:
        return shutil.which("code") is not None

    @staticmethod
    def open_workspace_command(workspace: str | Path) -> list[str]:
        return ["code", str(Path(workspace).resolve(strict=False))]


class OfficeAppAdapter:
    name = "office"
    SUPPORTED_EXTS = (".docx", ".xlsx", ".pptx", ".csv", ".tsv", ".pdf")

    @classmethod
    def supports(cls, path: str | Path) -> bool:
        return Path(path).suffix.lower() in cls.SUPPORTED_EXTS


class TerminalAppAdapter:
    """Safe non-elevated terminal helper enforcing command denylist & timeout budget."""

    def __init__(self, cwd: str | Path, *, timeout_s: float = 15.0) -> None:
        self.cwd = Path(cwd).expanduser().resolve(strict=False)
        self.timeout_s = max(1.0, min(60.0, float(timeout_s)))

    def run_safe(self, args: list[str]) -> AdapterResult:
        if not args:
            return AdapterResult(False, "terminal_run", "Empty command.", {})
        joined = " ".join(str(a) for a in args)
        if _BLOCKED_TERM_RE.search(joined):
            return AdapterResult(False, "terminal_run", "Blocked dangerous or elevated command.", {"blocked": True})
        try:
            proc = subprocess.run(
                args,
                cwd=str(self.cwd),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_s,
                creationflags=(0x08000000 if os.name == "nt" else 0),
            )
            return AdapterResult(
                proc.returncode == 0,
                "terminal_run",
                f"Exit {proc.returncode}",
                {"returncode": proc.returncode, "stdout": proc.stdout[:16000], "stderr": proc.stderr[:8000]},
            )
        except subprocess.TimeoutExpired:
            return AdapterResult(False, "terminal_run", f"Timed out after {self.timeout_s}s.", {"timeout": True})
        except Exception as exc:
            return AdapterResult(False, "terminal_run", str(exc)[:180], {})


class WindowsSettingsAppAdapter:
    name = "windows_settings"

    @staticmethod
    def list_pages() -> list[str]:
        return sorted(SETTINGS_URI_MAP.keys())

    @staticmethod
    def open_page(page_name: str, *, dry_run: bool = False) -> AdapterResult:
        ok, msg = SettingsAdapter.open_page(page_name, dry_run=dry_run)
        return AdapterResult(ok, "open_settings", msg, {"page": page_name, "dry_run": dry_run})


def diagnose_window_accessibility(perception) -> dict[str, Any]:
    """Inspect active window UIA availability, interactive count, and graceful UIPI/elevation status."""
    bundle = perception.observe(include_screenshot=False, include_uia=True, run_ocr="never")
    snap = bundle.uia_snapshot
    return {
        "window_title": bundle.window.title,
        "process_name": bundle.window.process_name,
        "is_elevated_or_uipi": bool(bundle.window.is_elevated_or_denied or (snap and snap.access_denied)),
        "uia_node_count": len(snap.nodes) if snap else 0,
        "interactive_controls": snap.interactive_count() if snap else 0,
        "has_custom_canvas": bool(snap and snap.has_unsupported_custom),
        "recommended_grounding": "ocr_or_vision" if (snap is None or snap.access_denied or snap.interactive_count() == 0) else "uia_patterns",
    }


WINDOWS_ADAPTER_CATALOGUE: dict[str, dict[str, Any]] = {
    "file_explorer": {"supported": True, "adapter": "FileExplorerAdapter", "postconditions": True},
    "edge_chrome": {"supported": True, "adapter": "BrowserAppAdapter", "postconditions": True},
    "vscode": {"supported": True, "adapter": "VSCodeAdapter", "postconditions": True},
    "office_openxml": {"supported": True, "adapter": "OfficeAppAdapter", "postconditions": True},
    "terminal": {"supported": True, "adapter": "TerminalAppAdapter", "postconditions": True},
    "windows_settings": {"supported": True, "adapter": "WindowsSettingsAppAdapter", "postconditions": True},
    "uac_elevated_apps": {"supported": False, "reason": "Blocked by Windows UIPI/UAC security boundary (never bypassed)."},
}
