"""CHIEF 5.0 Phases 17–20 tests: Security Hardening, OSWorld Benchmarks, Soak Drill, SBOM & Release."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from chief import CHIEF_GENERATION, CHIEF_VERSION
from chief.evaluation.benchmarks import (
    run_e2e_latency_benchmark,
    run_osworld_benchmarks,
    run_proof_point_demo,
    run_soak_and_recovery_drill,
)
from chief.evaluation.release_readiness import (
    generate_cyclonedx_sbom,
    run_install_upgrade_rollback_uninstall_drill,
)
from chief.security_v5 import (
    LEAST_PRIVILEGE_PROFILES,
    NetworkAllowlistPolicy,
    TamperEvidentAuditLog,
    export_security_report,
    sign_update_manifest,
    verify_signed_update_manifest,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestPhase15SecurityBenchmarksReleaseV5(unittest.TestCase):
    def test_01_tamper_evident_audit_log_detects_edit_and_broken_chain(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            log_path = Path(td) / "audit.jsonl"
            log = TamperEvidentAuditLog(log_path)
            log.append("task_start", {"goal": "hello"})
            fake_tok = "sk-" + "abc1234567890abcdef"
            log.append("key_event", {"detail": f"redacted {fake_tok}"})
            ok, count, detail = log.verify_chain()
            self.assertTrue(ok, detail)
            self.assertEqual(count, 2)
            raw = log_path.read_text(encoding="utf-8")
            self.assertNotIn(fake_tok, raw)

            # Tamper payload of line 1
            lines = raw.splitlines()
            row = json.loads(lines[0])
            row["payload"]["goal"] = "EVIL"
            lines[0] = json.dumps(row, sort_keys=True)
            log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            ok_bad, _, msg_bad = log.verify_chain()
            self.assertFalse(ok_bad)
            self.assertIn("Tampered", msg_bad)

            # Break chain link on line 2
            lines2 = raw.splitlines()
            row2 = json.loads(lines2[1])
            row2["prev_hash"] = "f" * 64
            lines2[1] = json.dumps(row2, sort_keys=True)
            log_path.write_text("\n".join(lines2) + "\n", encoding="utf-8")
            ok_link, _, msg_link = log.verify_chain()
            self.assertFalse(ok_link)
            self.assertIn("Broken", msg_link)

    def test_02_least_privilege_profiles_network_allowlist_and_signed_update(self) -> None:
        self.assertIn("strict_readonly", LEAST_PRIVILEGE_PROFILES)
        self.assertIn("standard_desktop", LEAST_PRIVILEGE_PROFILES)

        net = NetworkAllowlistPolicy(frozenset({"api.deepseek.com"}))
        self.assertTrue(net.is_allowed("https://api.deepseek.com/v1/models")[0])
        self.assertTrue(net.is_allowed("http://127.0.0.1:8765/health")[0])
        self.assertFalse(net.is_allowed("https://evil.example/exfil")[0])
        self.assertFalse(net.is_allowed("ftp://api.deepseek.com/file")[0])

        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td)
            payload = pdir / "app.py"
            payload.write_text("print('v5')", encoding="utf-8")
            import hashlib

            manifest = sign_update_manifest(
                {"version": "5.0.0", "files": {"app.py": hashlib.sha256(payload.read_bytes()).hexdigest()}},
                b"release-signing-key",
            )
            self.assertTrue(verify_signed_update_manifest(manifest, pdir, b"release-signing-key")[0])
            payload.write_text("print('TAMPERED')", encoding="utf-8")
            self.assertFalse(verify_signed_update_manifest(manifest, pdir, b"release-signing-key")[0])

            rep = export_security_report(TamperEvidentAuditLog(pdir / "sec.jsonl"), out_path=pdir / "sec_report.json")
            self.assertTrue(rep["audit_chain_valid"])
            self.assertTrue((pdir / "sec_report.json").is_file())

    def test_03_osworld_benchmark_suite_8_of_8(self) -> None:
        results = run_osworld_benchmarks()
        self.assertEqual(len(results), 8)
        failed = [r for r in results if not r.passed]
        self.assertEqual(failed, [], f"Failed benchmarks: {failed}")

    def test_04_e2e_latency_and_stop_under_cpu_load(self) -> None:
        rep = run_e2e_latency_benchmark(iterations=6)
        self.assertLess(rep["stop_under_cpu_load"]["p95_ms"], 50.0)
        self.assertTrue(rep["ok"], f"E2E benchmark out of budget: {rep}")

    def test_05_soak_and_recovery_drill_no_duplicate_non_idempotent(self) -> None:
        rep = run_soak_and_recovery_drill(cycles=6)
        self.assertTrue(rep["ok"], f"Soak drill failed: {rep}")
        self.assertTrue(rep["duplicate_non_idempotent_blocked"])

    def test_06_proof_point_demo_succeeds(self) -> None:
        rep = run_proof_point_demo()
        self.assertTrue(rep["ok"], f"Proof point demo failed: {rep}")
        self.assertTrue(rep["changed_window_detected"])
        self.assertGreater(rep["stop_released_inputs"], 0)

    def test_07_cyclonedx_sbom_and_install_upgrade_rollback_uninstall_drill(self) -> None:
        sbom = generate_cyclonedx_sbom(REPO_ROOT)
        self.assertEqual(sbom.get("bomFormat"), "CycloneDX")
        self.assertEqual(sbom.get("specVersion"), "1.5")
        self.assertGreaterEqual(len(sbom.get("components") or []), 15)

        drill = run_install_upgrade_rollback_uninstall_drill(REPO_ROOT)
        self.assertTrue(drill["ok"], f"Install/rollback drill failed: {drill}")

    def test_08_generation_constants_and_cli_bench_demo(self) -> None:
        self.assertEqual(CHIEF_VERSION, "4.0.0")
        self.assertEqual(CHIEF_GENERATION, "5.0")

        p1 = subprocess.run([sys.executable, str(REPO_ROOT / "chief.py"), "bench", "--osworld"], capture_output=True, text=True, timeout=30)
        self.assertEqual(p1.returncode, 0, p1.stderr)
        p2 = subprocess.run([sys.executable, str(REPO_ROOT / "chief.py"), "demo"], capture_output=True, text=True, timeout=30)
        self.assertEqual(p2.returncode, 0, p2.stderr)


if __name__ == "__main__":
    unittest.main()
