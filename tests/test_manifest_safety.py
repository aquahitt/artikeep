import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from artikeep import collections, gallery, search, worker
from tests.helpers import ENTRY, TempArchive


class ManifestSafety(TempArchive):
    def setUp(self):
        super().setUp()
        self.path = self.store.manifest_path
        self.assertEqual(self.store.load()["items"], {})
        self.e, _ = self.store.save_item("old", {"plan.md": b"keep"}, agent="codex")
        self.good = self.path.read_bytes()
        self.data = self.store.item_dir(self.e) / "plan.md"

    def test_bad_catalog_never_becomes_a_new_archive(self):
        for bad in (None, b"{", b"[]", b"{}", b'{"items":[]}', b'{"items":{"x":{}}}',
                    b'{"items":{"x":{"dir":"../a"}}}', b'{"items":{"x":{"dir":"a","versions":[{}]}}}',
                    b'{"items":{"x":{"dir":"a","publishes":{}}}}',
                    b'{"items":{"x":{"dir":"a","former_urls":42}}}',
                    b'{"items":{"x":{"dir":"a"},"y":{"dir":"a"}}}'):
            with self.subTest(bad=bad):
                if bad is None:
                    self.path.unlink()
                else:
                    self.path.write_bytes(bad)
                with self.assertRaisesRegex(RuntimeError, "manifest.json"):
                    self.store.save_item("new", {"new.md": b"later"}, agent="codex")
                with self.assertRaisesRegex(RuntimeError, "manifest.json"):
                    self.store.save({"version": 1, "items": {}})
                self.assertEqual(self.path.read_bytes() if self.path.exists() else None, bad)
                self.assertEqual(self.data.read_bytes(), b"keep")
        self.path.write_bytes(self.good)
        self.store.save_item("new", {"new.md": b"later"}, agent="codex")
        self.assertEqual(set(self.manifest()["items"]), {"old", "new"})

    def test_unreadable(self):
        with patch.object(Path, "read_text", side_effect=PermissionError("denied")):
            with self.assertRaisesRegex(RuntimeError, "manifest.json"):
                self.store.delete(self.e["dir"])
        self.assertEqual(self.path.read_bytes(), self.good)
        self.assertEqual(self.data.read_bytes(), b"keep")

    def test_worker_sync_and_collection_guard(self):
        (self.home / ".git").mkdir()
        collections.add(self.store, "Plans", [self.e["dir"]])
        gallery.build(self.store, self.store.load())
        search.update_index(self.store)
        paths = [self.home / "index.html", self.store.cache / "index.sqlite", self.home / "collections.json"]
        before = [p.read_bytes() for p in paths]
        self.path.write_bytes(b"{")
        with patch.object(worker, "git") as git:
            for fn in (worker.run, worker.one_pass, worker.sync):
                with self.assertRaisesRegex(RuntimeError, "manifest.json"):
                    fn(self.store, True)
            git.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, "manifest.json"):
            collections.delete(self.store, "Plans")
        self.assertEqual([p.read_bytes() for p in paths], before)

    def test_bad_catalog_after_pull_stops_push(self):
        (self.home / ".git").mkdir()
        self.store.settings["git_push"] = True
        commands = []

        def simulate(store, command, *args, **kwargs):
            commands.append(command)
            if command == "pull":
                self.path.write_bytes(b"{")
            return subprocess.CompletedProcess(command, 0, stdout="origin")

        with patch.object(worker, "git", simulate), self.assertRaisesRegex(RuntimeError, "manifest.json"):
            worker.sync(self.store, True)
        self.assertEqual(commands[-1], "pull")
        self.assertEqual(self.path.read_bytes(), b"{")

    def test_cli_doctor_hook_and_retry(self):
        self.path.write_bytes(b"{")
        source = self.write("new.md", "fresh")
        def run(*args, payload=""):
            return subprocess.run([sys.executable, str(ENTRY), *args], input=payload, capture_output=True, text=True)
        for args in (("add", str(source)), ("doctor",), ("rebuild",), ("scan", "codex", "--days", "0")):
            result = run(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("manifest.json", result.stdout + result.stderr)
            self.assertIn("restore", (result.stdout + result.stderr).lower())
            self.assertNotIn("Traceback", result.stderr)
        result = run("hook", "codex", "stop", payload="{}")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {})
        self.assertIn("artikeep scan codex", result.stderr)
        self.assertIn("capture", (self.store.log / "errors.log").read_text())
        self.assertEqual(self.path.read_bytes(), b"{")
        self.path.write_bytes(self.good)
        self.assertEqual(run("search", "--json").returncode, 0)
