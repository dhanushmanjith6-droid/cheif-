"""CHIEF 5.0 Phase 11 — Software Engineering / Coding Agent Adapter.

Provides safe, approval-aware engineering workflows inside a restricted project root:
- `map_repository(root)`: detects languages, entry points, tests, build scripts & module inventory
- `safe_edit_with_diff()`: refuses silent overwrite of modified files (`expected_sha256`), creates backups
- `SandboxedCommandRunner`: enforces `SandboxQuota`, wall timeout, output cap & destructive-command blocklist
- `parse_test_failures()`: extracts failing test names & stack-trace file/line hints
- `GitSafeWorkflow`: read-only `status`/`diff`/`branch`; explicit approval required for `commit`/`push`/`reset`
- `review_code_security()`: scans source/diffs for hardcoded secrets & unsafe shell patterns
"""

from __future__ import annotations

import difflib
import hashlib
import os
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

from ..contracts import ActionRequest, RiskLevel, SandboxQuota
from ..policy import PolicyGate, validate_file_path
from ..storage import redact_secrets
from .documents import UnifiedFileService

_DENIED_CMD_RE = re.compile(
    r"\b(?:runas|format\s+[a-z]:|rm\s+-rf|git\s+push\s+--force|git\s+reset\s+--hard|"
    r"reg\s+delete|shutdown|curl\s+.*\|\s*(?:sh|bash|iex)|invoke-expression)\b",
    re.IGNORECASE,
)
_SECRET_SCAN_RE = re.compile(r"(?:sk-[A-Za-z0-9_\-]{18,}|AIza[0-9A-Za-z_\-]{30,}|ghp_[A-Za-z0-9]{25,}|PRIVATE KEY)")
_UNSAFE_CODE_RE = re.compile(r"\b(?:eval\s*\(|exec\s*\(|pickle\.loads\s*\(|shell\s*=\s*True)\b")


def map_repository(root: str | Path) -> dict[str, Any]:
    """Inventory languages, entry points, tests, and build files in a repository."""
    base = Path(root).resolve(strict=False)
    lang_counts: Counter[str] = Counter()
    entry_points: list[str] = []
    tests: list[str] = []
    configs: list[str] = []
    ext_map = {".py": "Python", ".ts": "TypeScript", ".js": "JavaScript", ".ps1": "PowerShell", ".xml": "XML", ".yml": "YAML", ".yaml": "YAML", ".md": "Markdown", ".toml": "TOML"}
    for fp in sorted(base.rglob("*")):
        if not fp.is_file() or any(part in {".git", ".venv", "__pycache__", "node_modules", "dist"} for part in fp.parts):
            continue
        rel = str(fp.relative_to(base)).replace("\\", "/")
        ext = fp.suffix.lower()
        if ext in ext_map:
            lang_counts[ext_map[ext]] += 1
        if fp.name in ("__main__.py", "main.py", "chief.py", "app.py", "index.js"):
            entry_points.append(rel)
        if "tests/" in rel and fp.name.startswith("test_"):
            tests.append(rel)
        if fp.name in ("pyproject.toml", "package.json", "requirements.txt", "Cargo.toml", "ci.yml", "release.yml"):
            configs.append(rel)
    return {
        "root": str(base),
        "languages": dict(lang_counts.most_common()),
        "entry_points": entry_points[:20],
        "tests": tests[:40],
        "build_configs": configs[:20],
        "total_files_scanned": sum(lang_counts.values()),
    }


def safe_edit_with_diff(
    path: str | Path,
    old_snippet: str,
    new_snippet: str,
    *,
    root: str | Path,
    expected_sha256: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Patch a file strictly inside `root` with unified diff and concurrent-edit SHA-256 guard."""
    fs = UnifiedFileService(root)
    p = Path(path)
    target = p if p.is_absolute() else (fs.root / p)
    ok, resolved, err = validate_file_path(target, write=True, allowed_roots=(fs.root,))
    if not ok or resolved is None or not resolved.is_file():
        return {"ok": False, "error": err or f"File not found: {target}"}

    raw = resolved.read_bytes()
    cur_sha = hashlib.sha256(raw).hexdigest()
    if expected_sha256 and cur_sha != expected_sha256:
        return {"ok": False, "error": "Concurrent edit detected (SHA-256 mismatch); refusing silent overwrite."}
    text = raw.decode("utf-8", errors="replace")
    if old_snippet not in text:
        return {"ok": False, "error": "Target snippet not found in file."}
    updated = text.replace(old_snippet, new_snippet, 1)
    diff = "".join(
        difflib.unified_diff(text.splitlines(keepends=True), updated.splitlines(keepends=True), fromfile=f"a/{resolved.name}", tofile=f"b/{resolved.name}")
    )
    if dry_run:
        return {"ok": True, "dry_run": True, "path": str(resolved), "diff": diff}
    res = fs.write_atomic(resolved, updated)
    return {**res, "diff": diff}


class SandboxedCommandRunner:
    """Runs commands strictly inside `cwd` obeying `SandboxQuota` wall time, output cap & blocklist."""

    def __init__(self, cwd: str | Path, quota: SandboxQuota | None = None) -> None:
        self.cwd = Path(cwd).resolve(strict=False)
        self.quota = quota or SandboxQuota(allowed_roots=(str(self.cwd),))

    def run(self, args: list[str]) -> dict[str, Any]:
        if not args:
            return {"ok": False, "error": "Empty command."}
        cmd_str = " ".join(str(a) for a in args)
        if _DENIED_CMD_RE.search(cmd_str):
            return {"ok": False, "blocked": True, "error": "Command blocked by sandbox policy."}
        if not self.quota.allow_network and any(tok.lower() in ("curl", "wget", "invoke-webrequest", "iwr") for tok in args):
            return {"ok": False, "blocked": True, "error": "Network command blocked by sandbox quota."}
        try:
            proc = subprocess.run(
                args,
                cwd=str(self.cwd),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(0.5, float(self.quota.max_wall_s)),
                creationflags=(0x08000000 if os.name == "nt" else 0),
            )
            cap = max(256, int(self.quota.max_output_bytes))
            return {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "stdout": redact_secrets(proc.stdout[:cap]),
                "stderr": redact_secrets(proc.stderr[:cap]),
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "timeout": True, "error": f"Sandbox timeout ({self.quota.max_wall_s}s)."}


def parse_test_failures(output: str) -> list[dict[str, str]]:
    """Parse unittest/pytest failure lines and Python traceback locations."""
    findings: list[dict[str, str]] = []
    cur_test = ""
    for line in str(output or "").splitlines():
        m_fail = re.match(r"^(?:FAIL|ERROR):\s+(.+)$", line.strip())
        if m_fail:
            cur_test = m_fail.group(1).strip()
            findings.append({"test": cur_test, "file": "", "line": "", "error": ""})
            continue
        m_loc = re.search(r'File "([^"]+)", line (\d+)', line)
        if m_loc and findings:
            findings[-1]["file"] = m_loc.group(1)
            findings[-1]["line"] = m_loc.group(2)
            continue
        if findings and re.match(r"^[A-Za-z]+(?:Error|Exception):", line.strip()):
            findings[-1]["error"] = line.strip()[:180]
    return findings


class GitSafeWorkflow:
    """Read-only Git diagnostics + PolicyGate approval enforcement for commit/push/reset."""

    def __init__(self, repo_root: str | Path, policy: PolicyGate | None = None) -> None:
        self.repo = Path(repo_root).resolve(strict=False)
        self.runner = SandboxedCommandRunner(self.repo, SandboxQuota(max_wall_s=15.0, allowed_roots=(str(self.repo),)))
        self.policy = policy

    def status(self) -> dict[str, Any]:
        return self.runner.run(["git", "status", "--short"])

    def diff(self) -> dict[str, Any]:
        return self.runner.run(["git", "diff"])

    def current_branch(self) -> dict[str, Any]:
        return self.runner.run(["git", "branch", "--show-current"])

    def push(self, remote: str = "origin", branch: str = "", *, approval_id: str = "") -> dict[str, Any]:
        if self.policy is None:
            return {"ok": False, "requires_approval": True, "error": "Explicit approval via PolicyGate is required for git push."}
        req = ActionRequest(
            action_type="git_push",
            parameters={"remote": remote, "branch": branch},
            risk_level=RiskLevel.HIGH,
            approval_id=approval_id,
        )
        dec = self.policy.evaluate(req, mode="drive")
        if not dec.allowed:
            return {"ok": False, "requires_approval": dec.requires_approval, "error": dec.reason, "approval_id": dec.approval_request.approval_id if dec.approval_request else ""}
        args = ["git", "push", remote] + ([branch] if branch else [])
        return self.runner.run(args)


def review_code_security(text_or_diff: str) -> list[dict[str, str]]:
    """Scan code or unified diff text for hardcoded secrets and unsafe execution primitives."""
    issues: list[dict[str, str]] = []
    for idx, line in enumerate(str(text_or_diff or "").splitlines(), start=1):
        if _SECRET_SCAN_RE.search(line):
            issues.append({"line": str(idx), "severity": "critical", "kind": "hardcoded_secret", "detail": "Possible secret literal detected."})
        if _UNSAFE_CODE_RE.search(line):
            issues.append({"line": str(idx), "severity": "warning", "kind": "unsafe_exec", "detail": redact_secrets(line.strip())[:120]})
    return issues
