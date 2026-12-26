import json
import subprocess
from unittest.mock import patch

from artikeep import worker
from tests.helpers import TempArchive
from tests.test_secretscan import git


class SyncStatusTest(TempArchive):
    def setUp(self):
        super().setUp()
        self.remote = self.tmp / "origin.git"
        git(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.remote))
        git(self.home, "init", "-q", "-b", "main")
        git(self.home, "config", "user.email", "t@example.com")
        git(self.home, "config", "user.name", "t")
        self.store.settings["git_push"] = True

    def state(self, check=False):
        from artikeep.sync_status import inspect
        return inspect(self.store, check)["state"]

    def connect(self):
        git(self.home, "remote", "add", "origin", str(self.remote))
        worker.sync(self.store, True)

    def test_lifecycle(self):
        self.assertEqual(self.state(), "local")
        self.connect()
        self.assertEqual(self.state(), "confirmed")
        head = git(self.home, "rev-parse", "HEAD").strip()
        record = self.store.log / "sync.json"
        self.assertEqual(json.loads(record.read_text())["confirmed"], head)
        with patch("artikeep.sync_status.time.time", return_value=4000000000):
            self.assertEqual(self.state(), "stale")
        self.assertEqual(self.state(True), "confirmed")
        self.store.save_item("x", {"a.md": b"new"}, agent="codex")
        self.assertEqual(self.state(), "dirty")
        worker.sync(self.store, False)
        self.assertEqual(self.state(), "outgoing")
        self.assertEqual(self.state(True), "outgoing")
        self.assertEqual(git(self.remote, "rev-parse", "main").strip(), head)
        worker.sync(self.store, True)
        record.unlink()
        self.assertEqual(self.state(), "unknown")
        self.assertEqual(self.state(True), "confirmed")
        self.assertFalse(record.exists())

    def test_failure_and_hold(self):
        self.connect()
        self.store.save_item("x", {"a.md": b"new"}, agent="codex")
        with patch("artikeep.secretscan.check_before_push", return_value=(False, [])):
            worker.sync(self.store, True)
        self.assertEqual(self.state(), "held")
        self.remote.rename(self.tmp / "offline")
        worker.sync(self.store, True)
        self.assertEqual(self.state(), "failed")
        self.assertEqual(self.state(True), "unknown")
        self.assertNotIn(str(self.tmp), (self.store.log / "sync.json").read_text())

    def test_divergence_and_no_leaks(self):
        self.connect()
        other = self.tmp / "other"
        git(self.tmp, "clone", "-q", str(self.remote), str(other))
        git(other, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "--allow-empty", "-m", "remote")
        git(other, "push", "origin", "main")
        git(self.home, "commit", "--allow-empty", "-m", "local")
        self.assertEqual(self.state(True), "unknown")
        git(self.home, "remote", "set-url", "origin", "https://PRIVATE:SECRET@example.invalid/repo")
        from artikeep.server import App
        with patch("artikeep.sync_status.subprocess.run", wraps=subprocess.run) as run:
            text = App(self.store, 9999).doctor()
            self.assertNotIn("SECRET", text)
            self.assertNotIn("example.invalid", text)
            self.assertNotIn("ls-remote", str(run.call_args_list))
