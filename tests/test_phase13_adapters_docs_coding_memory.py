"""CHIEF 5.0 Phases 9–12 tests: Windows Adapters, Documents, Coding Agent & Scoped Memory."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from chief.adapters.coding import (
    GitSafeWorkflow,
    SandboxedCommandRunner,
    map_repository,
    parse_test_failures,
    review_code_security,
    safe_edit_with_diff,
)
from chief.adapters.documents import (
    LocalSemanticIndex,
    UnifiedFileService,
    analyze_spreadsheet,
    detect_file_type,
    document_to_presentation,
    generate_bar_chart_png,
    read_docx,
    read_pdf_text,
    read_pptx,
    read_xlsx,
    write_docx,
    write_pptx,
    write_xlsx,
)
from chief.adapters.windows_apps import (
    FileExplorerAdapter,
    TerminalAppAdapter,
    diagnose_window_accessibility,
)
from chief.contracts import SandboxQuota
from chief.memory_engine import ScopedMemoryEngine
from chief.perception import PerceptionService, WindowInfo
from chief.uia_adapter import UIAAdapter, UIAElementNode, UITreeSnapshot


class TestPhase13AdaptersDocsCodingMemory(unittest.TestCase):
    def test_01_file_explorer_adapter_find_rename_move_duplicates_organize(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "alpha.txt").write_text("same-data", encoding="utf-8")
            (ws / "beta.txt").write_text("same-data", encoding="utf-8")
            (ws / "chart.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            fe = FileExplorerAdapter(ws)

            self.assertEqual(len(fe.find_files("alpha")), 1)
            dups = fe.find_duplicates()
            self.assertEqual(len(dups), 1)
            self.assertEqual(len(dups[0]), 2)

            r_ren = fe.rename_file("alpha.txt", "alpha_new.txt")
            self.assertTrue(r_ren.ok)
            r_mov = fe.move_file("alpha_new.txt", "sub/alpha_new.txt")
            self.assertTrue(r_mov.ok)
            self.assertTrue((ws / "sub" / "alpha_new.txt").is_file())

            dry = fe.organize_by_extension(dry_run=True)
            self.assertTrue(dry.ok)
            self.assertTrue((ws / "beta.txt").is_file())
            real = fe.organize_by_extension(dry_run=False)
            self.assertTrue(real.ok)
            self.assertFalse((ws / "beta.txt").exists())

    def test_02_terminal_guard_and_accessibility_diagnostic(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            term = TerminalAppAdapter(td)
            bad = term.run_safe(["powershell", "-Command", "Remove-Item", "C:\\Windows", "-Recurse", "-Force"])
            self.assertFalse(bad.ok)
            ok = term.run_safe(["cmd", "/c", "echo", "chief_safe"])
            self.assertTrue(ok.ok)

        w = WindowInfo(hwnd=1, title="Notepad", process_name="notepad.exe")
        node = UIAElementNode("#1", "Save", "button", "ButtonControl", (0, 0, 50, 20), patterns=("invoke",))
        perc = PerceptionService(
            uia_adapter=UIAAdapter(tree_provider=lambda _h: UITreeSnapshot(window_hwnd=1, window_title="Notepad", nodes=[node])),
            capture_fn=lambda: Image.new("RGB", (320, 200)),
            window_fn=lambda: w,
            ocr_fn=lambda _im: [],
        )
        diag = diagnose_window_accessibility(perc)
        self.assertEqual(diag["window_title"], "Notepad")
        self.assertGreaterEqual(diag["uia_node_count"], 1)

    def test_03_unified_file_service_atomic_versions_and_restore(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            svc = UnifiedFileService(ws)
            target = ws / "notes.md"
            self.assertEqual(detect_file_type(target), "markdown")
            w1 = svc.write_atomic(target, "version one")
            self.assertTrue(w1["ok"])
            preview = svc.preview_overwrite(target, "version two")
            self.assertIn("-version one", preview["diff"])
            self.assertIn("+version two", preview["diff"])
            w2 = svc.write_atomic(target, "version two")
            self.assertTrue(w2["ok"])
            versions = svc.list_versions(target)
            self.assertGreaterEqual(len(versions), 1)
            rst = svc.restore_version(target, versions[-1])
            self.assertTrue(rst["ok"])
            self.assertEqual(target.read_text(encoding="utf-8"), "version one")

    def test_04_ooxml_docx_xlsx_pptx_chart_and_pdf_text(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            docx = write_docx(root / "brief.docx", "CHIEF Report", ["Alpha paragraph", "Beta paragraph"])
            txt = read_docx(docx)
            self.assertIn("CHIEF Report", txt)
            self.assertIn("Alpha paragraph", txt)

            xlsx = write_xlsx(root / "data.xlsx", [["Item", "Score"], ["  A  ", 10], ["B", 30]])
            rows = read_xlsx(xlsx)
            self.assertEqual(rows[0], ["Item", "Score"])
            stats = analyze_spreadsheet(xlsx, clean_whitespace=True, out_cleaned_path=root / "clean.xlsx")
            self.assertEqual(stats["stats"]["Score"]["mean"], 20.0)
            self.assertTrue(Path(stats["cleaned_path"]).is_file())

            chart = generate_bar_chart_png(["A", "B"], [10, 30], "Scores", root / "chart.png")
            self.assertTrue(chart.is_file() and chart.stat().st_size > 100)

            pptx = write_pptx(root / "deck.pptx", [("Slide 1", ["Bullet A"]), ("Slide 2", ["Bullet B"])])
            slides = read_pptx(pptx)
            self.assertEqual(len(slides), 2)
            conv = document_to_presentation("# Intro\n- One\n# End\n- Two\n", root / "auto.pptx")
            self.assertEqual(conv["slide_count"], 2)

            fake_pdf = root / "sample.pdf"
            fake_pdf.write_bytes(b"%PDF-1.4\n(Hello CHIEF PDF) Tj\n%%EOF\n")
            pdf_txt = read_pdf_text(fake_pdf)
            self.assertIn("Hello CHIEF PDF", pdf_txt)

    def test_05_local_semantic_index_search_and_deletion_propagation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            f1 = root / "architecture.md"
            f2 = root / "groceries.txt"
            f1.write_text("Windows UI Automation safety gate and postcondition verifier", encoding="utf-8")
            f2.write_text("apples bananas milk bread", encoding="utf-8")
            idx = LocalSemanticIndex(root)
            count = idx.refresh()
            self.assertEqual(count, 2)
            hits = idx.search("UI Automation verifier")
            self.assertTrue(hits and hits[0].path.endswith("architecture.md"))
            idx.remove_file(f1)
            hits_after = idx.search("UI Automation verifier")
            self.assertFalse(any(h.path.endswith("architecture.md") for h in hits_after))

    def test_06_coding_repo_map_safe_diff_edit_and_security_review(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            src = repo / "calc.py"
            src.write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
            rmap = map_repository(repo)
            self.assertGreaterEqual(rmap["total_files_scanned"], 1)

            good_sha = hashlib.sha256(src.read_bytes()).hexdigest()
            stale = safe_edit_with_diff("calc.py", "return a - b", "return a + b", root=repo, expected_sha256="deadbeef")
            self.assertFalse(stale["ok"])

            dry = safe_edit_with_diff("calc.py", "return a - b", "return a + b", root=repo, expected_sha256=good_sha, dry_run=True)
            self.assertTrue(dry["ok"])
            self.assertIn("+    return a + b", dry["diff"])
            self.assertIn("return a - b", src.read_text(encoding="utf-8"))

            applied = safe_edit_with_diff("calc.py", "return a - b", "return a + b", root=repo, expected_sha256=good_sha, dry_run=False)
            self.assertTrue(applied["ok"])
            self.assertIn("return a + b", src.read_text(encoding="utf-8"))

            findings = review_code_security("result = eval(user_input)\nsubprocess.call(cmd, shell=True)")
            self.assertTrue(len(findings) >= 1)

    def test_07_sandboxed_runner_test_parser_and_git_push_gate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            runner = SandboxedCommandRunner(repo, quota=SandboxQuota(max_wall_s=5.0, max_output_bytes=16384, allow_network=False))
            self.assertFalse(runner.run("runas /user:Administrator cmd.exe")["ok"])
            self.assertFalse(runner.run("curl https://example.com")["ok"])
            ok = runner.run("python -c \"print('sandbox_ok')\"")
            self.assertTrue(ok["ok"])
            self.assertIn("sandbox_ok", ok["stdout"])

            fails = parse_test_failures('FAIL: test_demo\n  File "test_demo.py", line 12\nAssertionError: 2 != 4')
            self.assertEqual(len(fails), 1)

            git_res = GitSafeWorkflow(repo).push()
            self.assertFalse(git_res["ok"])
            self.assertTrue(git_res["requires_approval"])

    def test_08_scoped_memory_opt_in_dpapi_conflict_rotate_export_delete(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store_path = Path(td) / "memory.dpapi"
            eng_no = ScopedMemoryEngine(store_path, opt_in=False)
            ok_no, _ = eng_no.remember("theme", "violet", user_approved=True)
            self.assertFalse(ok_no)

            eng = ScopedMemoryEngine(store_path, opt_in=True)
            self.assertTrue(eng.remember("editor", "vscode", scope="profile", user_approved=True)[0])
            self.assertTrue(eng.remember("editor", "neovim", scope="project", project_id="p1", user_approved=True)[0])
            self.assertTrue(eng.remember("scratch", "temp", scope="task", ttl_s=0.01, user_approved=True)[0])

            # Ensure encrypted at rest (no plaintext secret/value)
            raw = store_path.read_bytes()
            self.assertNotIn(b"neovim", raw)

            self.assertEqual(eng.recall("editor", scope="profile").value, "vscode")
            self.assertEqual(eng.recall("editor", scope="project", project_id="p1").value, "neovim")
            conflicts = eng.detect_conflicts("editor")
            self.assertGreaterEqual(len(conflicts), 1)

            rotated = eng.rotate_encryption()
            self.assertGreaterEqual(rotated, 1)
            exported = json.loads(eng.export_json())
            self.assertIsInstance(exported, (dict, list))

            self.assertTrue(eng.delete_and_verify("editor", scope="project", project_id="p1"))
            self.assertIsNone(eng.recall("editor", scope="project", project_id="p1"))


if __name__ == "__main__":
    unittest.main()
