import concurrent.futures
import json
import subprocess
import sys
from unittest.mock import patch

from artikeep import trash
from artikeep.adapters import codex
from artikeep.store import Store
from tests.helpers import ENTRY, TempArchive
from tests.test_codex import line


class ReplayTest(TempArchive):
    def setUp(self):
        super().setUp()
        self.src = self.write("private-name.md", "PRIVATE BODY")
        self.path = self.rollout("original")
        codex.archive_rollout(self.store, self.path)
        self.e, = self.manifest()["items"].values()

    def rollout(self, sid, project=None):
        return self.write("sessions/" + sid + ".jsonl",
                          line("session_meta", {"session_id": sid, "cwd": str(project or self.work)}) +
                          line("event_msg", {"item": {"type": "FileChange", "changes": {
                              str(self.src): {"type": "update"}}}}))

    def test_stop_check_scan_and_resume(self):
        token = self.store.delete(self.e["dir"])
        store = Store(self.home).ensure()
        store.kick = lambda: None
        with patch("builtins.print"), patch.object(codex, "SESSIONS", self.path.parent):
            codex.cmd_stop(store, {"transcript_path": str(self.path)})
            codex.cmd_check(store, {})
            codex.cmd_check(store, {}, days=36500)
        self.assertFalse(store.load()["items"])
        out = subprocess.check_output([sys.executable, str(ENTRY), "codex-summary", "--project", self.work], text=True)
        self.assertIn("skipped 1", out)
        self.assertIn("deleted capture", out)
        self.assertIn("codex-resume", out)
        trash.purge(store, token, True)
        self.assertEqual(codex.archive_rollout(store, self.path), 0)
        self.assertNotIn("private", str([p.relative_to(store.trash) for p in store.trash.rglob("*")]).lower())
        subprocess.run([sys.executable, str(ENTRY), "codex-resume", self.src, "--project", self.work],
                       check=True, capture_output=True)
        self.assertEqual(codex.archive_rollout(store, self.path), 1)

    def test_new_edit_and_undo(self):
        token = self.store.delete(self.e["dir"])
        trash.restore(self.store, token)
        self.assertEqual(codex.archive_rollout(self.store, self.path), 0)
        self.assertFalse(any(p.is_file() for p in self.store.trash.rglob("*")))
        self.store.delete(self.e["dir"])
        self.src.write_text("NEW")
        self.assertEqual(codex.archive_rollout(self.store, self.path), 1)

    def test_new_session_and_manual(self):
        from artikeep.importers.files import add_path
        self.store.delete(self.e["dir"])
        add_path(self.store, self.src, project=str(self.work))
        self.assertEqual(codex.archive_rollout(self.store, self.path), 0)
        self.assertEqual(codex.archive_rollout(self.store, self.rollout("new")), 1)
        self.assertEqual(len(self.manifest()["items"]), 2)

    def test_projects_and_concurrent_delivery(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            tasks = [pool.submit(codex.archive_rollout, self.store, self.path) for _ in range(6)]
            self.store.delete(self.e["dir"])
            self.assertFalse(any(t.result() for t in tasks))
        self.assertFalse(self.manifest()["items"])
        other = self.work / "other"
        other.mkdir()
        self.assertEqual(codex.archive_rollout(self.store, self.rollout("original", other)), 1)
        self.assertEqual(codex.archive_rollout(self.store, self.rollout("original")), 0)
        result, = self.manifest()["items"].values()
        self.assertEqual(result["project"], str(other))
