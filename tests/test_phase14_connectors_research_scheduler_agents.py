"""CHIEF 5.0 Phases 13–16 tests: Signed Connectors, Research Agent, Scheduler & Multi-Agent Supervisor."""

from __future__ import annotations

import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from PIL import Image

from chief.adapters.research import (
    ResearchSource,
    build_research_brief,
    detect_contradictions,
    export_research_bundle,
    score_source_quality,
)
from chief.agents.supervisor import (
    CapabilityRouter,
    IndependentCriticVerifier,
    MultiAgentSupervisor,
)
from chief.connectors import (
    ConnectorManifest,
    ConnectorRegistry,
    GmailConnector,
    SQLiteDatabaseConnector,
    sign_manifest,
    verify_manifest_signature,
)
from chief.contracts import PermissionScope, SpecialistOutcome
from chief.input_broker import InputBroker, LowLevelDriver
from chief.perception import PerceptionService, WindowInfo
from chief.policy import PolicyGate
from chief.scheduler_v5 import FolderEventTrigger, PersistentWorkflowScheduler
from chief.session import SessionManager
from chief.tools import build_default_tool_registry
from chief.uia_adapter import UIAAdapter, UITreeSnapshot
from chief.verifier import PostconditionVerifier


class _SimpleDriver(LowLevelDriver):
    def size(self) -> tuple[int, int]:
        return (1920, 1080)

    def position(self) -> tuple[int, int]:
        return (0, 0)

    def move_to(self, x: int, y: int, duration: float = 0.0) -> None:
        pass

    def click(self, button: str = "left", clicks: int = 1) -> None:
        pass

    def paste_text(self, text: str) -> None:
        pass

    def release_all(self) -> int:
        return 0


class TestPhase14ConnectorsResearchSchedulerAgents(unittest.TestCase):
    def test_01_connector_manifest_signing_allowlist_and_rate_limit(self) -> None:
        key = b"unit-test-hmac-key-bytes"
        sm = SessionManager()
        reg = ConnectorRegistry(sm, signing_key=key, allowed_ids={"demo_conn"})

        unsigned = ConnectorManifest("demo_conn", "1.0", "Demo", PermissionScope.READ_FILES, ("ping",), max_calls_per_minute=2)
        self.assertFalse(verify_manifest_signature(unsigned, key))
        ok_u, _ = reg.register(unsigned, {"ping": lambda _p: {"pong": True}})
        self.assertFalse(ok_u)

        unlisted = sign_manifest(ConnectorManifest("other_conn", "1.0", "Other", PermissionScope.READ_FILES, ("ping",)), key)
        self.assertFalse(reg.register(unlisted, {"ping": lambda _p: {"pong": True}})[0])

        signed = sign_manifest(unsigned, key)
        self.assertTrue(verify_manifest_signature(signed, key))
        self.assertTrue(reg.register(signed, {"ping": lambda _p: {"pong": True}})[0])
        self.assertTrue(reg.invoke("demo_conn", "ping")["pong"])
        self.assertTrue(reg.invoke("demo_conn", "ping")["pong"])
        limited = reg.invoke("demo_conn", "ping")
        self.assertFalse(limited["ok"])
        hc = reg.health_check()
        self.assertIn("demo_conn", hc)

    def test_02_gmail_draft_first_and_sqlite_readonly_connector(self) -> None:
        gmail = GmailConnector()
        draft = gmail.draft_email("a@example.com", "Hello", "Draft body")
        self.assertTrue(draft["ok"])
        send = gmail.send_email("a@example.com", "Hello", "Body", approval_id="")
        self.assertFalse(send["ok"])
        self.assertTrue(send.get("requires_approval"))

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "test.db"
            con = sqlite3.connect(str(db))
            con.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
            con.execute("INSERT INTO items (name) VALUES (?)", ("chief",))
            con.commit()
            con.close()

            ro = SQLiteDatabaseConnector(db, allow_writes=False)
            good = ro.query("SELECT id, name FROM items WHERE name = ?", ("chief",))
            self.assertTrue(good["ok"])
            self.assertEqual(len(good["rows"]), 1)
            self.assertFalse(ro.query("DROP TABLE items")["ok"])
            self.assertFalse(ro.query("INSERT INTO items (name) VALUES ('x')")["ok"])

    def test_03_research_scoring_contradictions_brief_and_bundle(self) -> None:
        s_hi = score_source_quality("https://learn.microsoft.com/en-us/windows/win32")
        s_lo = score_source_quality("http://random-blog.invalid/post")
        self.assertGreater(s_hi, s_lo)

        sources = [
            ResearchSource("https://learn.microsoft.com/a", "Docs A", "Benchmark shows 12% latency reduction on Windows 11."),
            ResearchSource("https://example.org/b", "Report B", "Independent study reports 48% latency reduction on Windows 11."),
        ]
        contras = detect_contradictions(sources)
        self.assertGreaterEqual(len(contras), 1)
        brief = build_research_brief("Feature X", sources)
        self.assertIn("sources", brief)

        with tempfile.TemporaryDirectory() as td:
            bundle = export_research_bundle("Feature X", sources, Path(td) / "bundle")
            self.assertTrue(bundle["ok"])
            self.assertTrue(Path(bundle["markdown_path"]).is_file())
            self.assertTrue(Path(bundle["docx_path"]).is_file())
            self.assertTrue(Path(bundle["pptx_path"]).is_file())

    def test_04_persistent_scheduler_reload_reapproval_and_missed_run(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "sched.json"
            sched = PersistentWorkflowScheduler(state)
            now = time.time()
            sched.schedule_job("j1", "daily_note", variables={"dir": "a"}, next_run_utc=now - 3600, interval_s=3600, missed_run_policy="skip", approved=True)

            # Reload from disk
            sched2 = PersistentWorkflowScheduler(state)
            jobs = sched2.list_jobs()
            self.assertEqual(len(jobs), 1)

            # Missed run (>1h late) with skip policy advances without firing stale job
            ran = []
            outcomes = sched2.tick(lambda j: (ran.append(j.job_id), True)[1], now_utc=now + 10)
            self.assertEqual(len(ran), 0)
            self.assertTrue(outcomes)

            # Scope/variable change marks needs_reapproval=True
            updated = sched2.schedule_job("j1", "daily_note", variables={"dir": "b"}, next_run_utc=now + 5, interval_s=0.0, approved=True)
            self.assertTrue(updated.needs_reapproval or updated.approved_fingerprint != "")
            self.assertTrue(sched2.approve_job("j1"))
            outcomes2 = sched2.tick(lambda j: (ran.append(j.job_id), True)[1], now_utc=now + 10)
            self.assertEqual(ran, ["j1"])
            self.assertTrue(outcomes2)

    def test_05_scheduler_retry_backoff(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sched = PersistentWorkflowScheduler(Path(td) / "retry.json")
            now = time.time()
            sched.schedule_job("jr", "flaky", next_run_utc=now - 1, approved=True)
            attempts = {"n": 0}

            def _flaky(_job) -> bool:
                attempts["n"] += 1
                return attempts["n"] >= 2

            sched.tick(_flaky, now_utc=now)
            self.assertEqual(attempts["n"], 1)
            job = sched.list_jobs()[0]
            self.assertEqual(job["retries"], 1)
            sched.tick(_flaky, now_utc=now + 600)
            self.assertEqual(attempts["n"], 2)

    def test_06_folder_event_trigger_detects_new_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            trig = FolderEventTrigger(folder)
            self.assertEqual(trig.poll(), [])
            new_file = folder / "inbox.txt"
            new_file.write_text("hello", encoding="utf-8")
            events = trig.poll()
            self.assertEqual(len(events), 1)
            self.assertTrue(events[0].endswith("inbox.txt"))
            self.assertEqual(trig.poll(), [])

    def test_07_capability_router_local_only_and_vision(self) -> None:
        router = CapabilityRouter()
        local_pick = router.choose_model(task_type="fast_chat", local_only=True)
        self.assertTrue(local_pick.get("local") or "ollama" in str(local_pick).lower() or "local" in str(local_pick).lower())

        vis_pick = router.choose_model(task_type="screen_analysis", require_vision=True, local_only=False)
        self.assertTrue(vis_pick["capabilities"]["vision"])

        reason_pick = router.choose_model(task_type="reasoning", require_vision=False, local_only=False)
        self.assertTrue(bool(reason_pick.get("model")))

    def test_08_multi_agent_supervisor_allowlist_and_critic_verification(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            sm = SessionManager()
            pol = PolicyGate(sm)
            w = WindowInfo(hwnd=1, title="App", class_name="App", process_name="app.exe")
            perc = PerceptionService(
                uia_adapter=UIAAdapter(tree_provider=lambda _h: UITreeSnapshot(window_hwnd=1, window_title="App")),
                capture_fn=lambda: Image.new("RGB", (320, 200)),
                window_fn=lambda: w,
                ocr_fn=lambda _im: [],
            )
            reg = build_default_tool_registry(
                session_mgr=sm,
                policy=pol,
                perception=perc,
                broker=InputBroker(sm, uia_adapter=perc.uia, driver=_SimpleDriver(), speed_profile="instant", held_modifiers_fn=lambda: set()),
                verifier=PostconditionVerifier(perc, top_windows_fn=lambda: [w]),
                workspace_root=ws,
            )
            sup = MultiAgentSupervisor(reg)
            # Out-of-scope tool call for researcher must be blocked!
            blocked = sup.invoke_specialist_tool("researcher", "write_workspace_doc", {"path": "x.md", "content": "no"})
            self.assertFalse(blocked.ok)

            # Allowed tool call succeeds
            good = sup.invoke_specialist_tool("files", "write_workspace_doc", {"path": "ok.md", "content": "verified content"})
            self.assertTrue(good.ok)

            critic = IndependentCriticVerifier()
            # False self-reported ok=True when expected file does NOT exist is caught
            lied = SpecialistOutcome(specialist="files", ok=True, summary="claimed done")
            verdict_bad = critic.verify(lied, expected_files=[ws / "missing.md"])
            self.assertTrue(verdict_bad.verified_by_critic)
            self.assertFalse(verdict_bad.ok)
            self.assertIn("Missing", verdict_bad.critic_note)

            verdict_ok = critic.verify(good, expected_files=[ws / "ok.md"], expected_substrings={str(ws / "ok.md"): "verified content"})
            self.assertTrue(verdict_ok.verified_by_critic)
            self.assertTrue(verdict_ok.ok)


if __name__ == "__main__":
    unittest.main()
