"""CHIEF 4.0 Phase 9 Verification Suite — p50/p95 Stage Profiler, Packaging/Rollback & Full A01-A18 Acceptance Matrix."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from chief import CHIEF_VERSION
from chief.cli import main as cli_main
from chief.profiler import (
    compute_percentiles,
    evaluate_acceptance_gates,
    format_benchmark_table,
    run_latency_benchmark,
    verify_packaging_and_rollback,
)


class TestPhase9ProfilerPackagingRelease(unittest.TestCase):
    def test_01_version_alignment_across_runtime_and_docs(self) -> None:
        self.assertEqual(CHIEF_VERSION, "4.0.0")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        roadmap = (ROOT / "ROADMAP.md").read_text(encoding="utf-8")
        arch = (ROOT / "docs" / "ARCHITECTURE_CHIEF4.md").read_text(encoding="utf-8")
        self.assertIn("CHIEF 4.0", readme)
        self.assertIn("CHIEF 4.0.0", roadmap)
        self.assertIn("Phase 9", arch)

    def test_02_percentile_math_and_stage_latency_budgets(self) -> None:
        p = compute_percentiles([1.0, 2.0, 3.0, 4.0, 20.0], stage="unit", budget_p95_ms=25.0)
        self.assertEqual(p.p50_ms, 3.0)
        self.assertEqual(p.p95_ms, 20.0)
        self.assertTrue(p.within_budget)

        stats = run_latency_benchmark(iterations=12)
        self.assertEqual(len(stats), 7)
        for name, st in stats.items():
            self.assertTrue(st.within_budget, f"Stage '{name}' exceeded p95 budget: {st.p95_ms}ms > {st.budget_p95_ms}ms")
        table = format_benchmark_table(stats)
        self.assertIn("stop_abort", table)
        self.assertIn("PASS", table)

    def test_03_cli_bench_profile_subcommand(self) -> None:
        rc = cli_main(["bench", "--profile", "--frames", "6"])
        self.assertEqual(rc, 0)

    def test_04_wix_schema_portable_staging_manifest_and_atomic_rollback(self) -> None:
        res = verify_packaging_and_rollback(ROOT)
        self.assertTrue(res.get("ok"), f"Packaging/rollback check failed: {res}")
        self.assertEqual(res["wix_version"], "4.0.0.0")
        self.assertEqual(res["scope"], "perUser")
        self.assertTrue(res["rollback_verified"])
        self.assertGreaterEqual(res["staged_file_count"], 18)

    def test_05_full_a01_through_a18_release_acceptance_gates(self) -> None:
        gates = evaluate_acceptance_gates()
        self.assertEqual(len(gates), 18)
        expected_ids = [f"A{i:02d}" for i in range(1, 19)]
        self.assertEqual([g.gate_id for g in gates], expected_ids)
        failed = [f"{g.gate_id} ({g.title}): {g.evidence}" for g in gates if not g.passed]
        self.assertEqual(failed, [])

    def test_06_ci_workflow_covers_all_phase_suites(self) -> None:
        ci_yml = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn('unittest discover -s tests -p "test_*.py"', ci_yml)
        self.assertIn("compileall", ci_yml)


if __name__ == "__main__":
    unittest.main()
