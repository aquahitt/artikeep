import json
import os
import subprocess
import sys
from unittest.mock import patch

from artikeep.adapters import codex
from tests.helpers import ENTRY, TempArchive
from tests.test_codex import line


class CaptureSummaryTest(TempArchive):
    def setUp(self):
        super().setUp()
        self.repo = self.work / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

    def rollout(self, sid, paths, project=None):
        changes = {str(path): {"type": "update"} for path in paths}
        return self.write(sid + ".jsonl", "".join([
            line("session_meta", {"session_id": sid, "cwd": str(project or self.repo)}),
            line("event_msg", {"item": {"type": "UserMessage", "content": [{"type": "text", "text": "PRIVATE ASK"}]}}),
            line("event_msg", {"item": {"type": "FileChange", "changes": changes}}),
            line("event_msg", {"type": "task_complete", "last_agent_message": " ".join(map(str, paths))}),
        ]))

    def summary(self, cwd=None, *args):
        return subprocess.check_output([sys.executable, str(ENTRY), "codex-summary", *args],
                                       cwd=cwd or self.repo, text=True)

    def test_outcomes_replay_and_privacy(self):
        report = self.write("report.md", "PRIVATE BODY")
        tracked = self.write("repo/tracked.md", "tracked")
        subprocess.run(["git", "-C", str(self.repo), "add", tracked.name], check=True)
        path = self.rollout("one", [report, tracked, self.work / "gone.pdf"])
        self.assertEqual(codex.archive_rollout(self.store, path), 1)
        first = self.summary()
        self.assertIn("saved 1, unchanged 0, skipped 2, failed 0", first)
        self.assertIn("tracked by git", first)
        self.assertIn("gone.pdf", first)
        self.assertIn("missing", first)
        self.assertIn("artikeep add", first)
        self.assertEqual(codex.archive_rollout(self.store, path), 0)
        self.assertEqual(self.summary(), first)
        self.assertEqual(len(self.manifest()["items"]), 1)
        codex.archive_rollout(self.store, self.rollout("two", [report]))
        self.assertIn("saved 0, unchanged 1", self.summary())
        for p in self.store.cache.rglob("*.json"):
            self.assertNotIn("PRIVATE", p.read_text())

    def test_failure_does_not_hide_later_save(self):
        bad = self.write("bad file.md", "PRIVATE BODY")
        good = self.write("good.md", "ok")
        save = self.store.save_item
        def fail_one(key, *args, **kwargs):
            if key.endswith("bad file.md"):
                raise OSError("PRIVATE ERROR")
            return save(key, *args, **kwargs)
        with patch.object(self.store, "save_item", side_effect=fail_one):
            codex.archive_rollout(self.store, self.rollout("broken", [bad, good]))
        out = self.summary()
        self.assertIn("saved 1", out)
        self.assertIn("failed 1", out)
        self.assertIn("write failed", out)
        self.assertIn("artikeep add", out)
        self.assertNotIn("PRIVATE", out)

    def test_stop_hook_and_manual_recovery(self):
        import shlex
        report = self.write("untracked.txt", "review before adding")
        path = self.rollout("excluded", [report])
        with patch("artikeep.notify.notify") as notify, patch("builtins.print"):
            codex.cmd_stop(self.store, {"transcript_path": str(path)})
            notify.assert_not_called()
        self.assertFalse(self.store.load()["items"])
        out = self.summary()
        self.assertIn("skipped: excluded extension", out)
        args = shlex.split(out[out.index("artikeep add"):].splitlines()[0])
        from artikeep import cli
        with patch("artikeep.store.Store.kick"), patch("builtins.print"):
            self.assertEqual(cli.main(args[1:]), 0)
        item, = self.manifest()["items"].values()
        self.assertEqual(item["project"], str(self.repo))

    def test_missing_rollout_cannot_show_a_previous_success(self):
        report = self.write("report.md", "ok")
        codex.archive_rollout(self.store, self.rollout("previous", [report]))
        with patch.object(codex, "SESSIONS", self.work / "no-sessions"), patch("builtins.print"):
            codex.cmd_stop(self.store, {"cwd": str(self.repo), "session_id": "new"})
        out = self.summary()
        self.assertIn("transcript unavailable", out)
        self.assertNotIn("saved 1", out)

    def test_empty_last_session_and_scope(self):
        self.assertIn("No Codex summary", self.summary())
        old = self.rollout("old", [self.work / "missing.pdf"])
        os.utime(old, (1000, 1000))
        codex.archive_rollout(self.store, self.rollout("empty", []))
        codex.archive_rollout(self.store, old)
        codex.archive_rollout(self.store, self.rollout("elsewhere", [self.work / "foreign.pdf"], self.work))
        self.assertIn("No candidates observed", self.summary())
        self.assertNotIn("foreign.pdf", self.summary())
        self.assertIn("foreign.pdf", self.summary(self.work))
        self.assertEqual(self.summary(), self.summary(self.work, "--project", str(self.repo)))
