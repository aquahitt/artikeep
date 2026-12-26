import os
import shutil
from pathlib import Path
from unittest.mock import patch

from artikeep.store import RestoreRollback
from tests.helpers import TempArchive


class RestoreSafety(TempArchive):
    def setUp(self):
        super().setUp()
        for body in (b"draft", b"approved"):
            self.entry, _ = self.store.save_item("plan", {"plan.md": body, "images/a.png": b"logo"},
                                                 main="plan.md", agent="codex")
        self.folder = self.entry["dir"]
        self.store.mark(self.folder, 1, "chosen")
        self.item = self.store.item_dir(self.entry)
        self.first, self.last = [self.item / v["dir"] for v in self.entry["versions"]]

    def state(self):
        return (self.store.manifest_path.read_bytes(),
                {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.item.rglob("*") if p.is_file()})

    def reject(self, n=1):
        before = self.state()
        with self.assertRaises((ValueError, OSError)):
            self.store.restore(self.folder, n)
        self.assertEqual(before, self.state())
        self.assertFalse(list(self.store.log.glob("restore-*")))

    def test_missing_partial_empty_and_absent(self):
        (self.first / "plan.md").unlink()
        self.reject()
        shutil.rmtree(self.first / "images")
        self.reject()
        self.first.rmdir()
        self.reject()

    def test_missing_unchanged_asset(self):
        (self.last / "images/a.png").unlink()
        self.reject(2)

    def test_unreadable_source(self):
        read = Path.read_bytes
        def fail(path):
            if path == self.first / "plan.md":
                raise PermissionError("unreadable")
            return read(path)
        before = self.state()
        with patch.object(Path, "read_bytes", fail), self.assertRaises((ValueError, OSError)):
            self.store.restore(self.folder, 1)
        self.assertEqual(self.state(), before)

    def test_unreadable_unlisted_subdirectory(self):
        hidden = self.first / "other"
        hidden.mkdir()
        (hidden / "unlisted.md").write_bytes(b"unknown")
        scan = os.scandir

        def fail(path):
            if not isinstance(path, int) and Path(path) == hidden:
                raise PermissionError("unreadable")
            return scan(path)

        before = self.state()
        with patch("os.scandir", fail), self.assertRaises(ValueError):
            self.store.restore(self.folder, 1)
        self.assertEqual(before, self.state())

    def test_staging_failure(self):
        with patch.object(Path, "write_bytes", side_effect=OSError("full")):
            self.reject()

    def test_replacement_failure(self):
        rename = Path.replace
        calls = []
        def fail(path, target):
            if target.parent == self.item:
                calls.append(path)
                if len(calls) == 2:
                    raise OSError("interrupted")
            return rename(path, target)
        with patch.object(Path, "replace", fail):
            self.reject()
        self.assertGreaterEqual(len(calls), 2)

    def test_failed_rollback_retains_only_working_copy(self):
        (self.item / "plan.md").write_bytes(b"local edits")
        rename = Path.replace

        def fail(path, target):
            if target.parent == self.item:
                raise OSError("destination unavailable")
            return rename(path, target)

        with patch.object(Path, "replace", fail), self.assertRaises(RestoreRollback):
            self.store.restore(self.folder, 1)
        saved, = self.store.log.glob("restore-*/previous/plan.md")
        self.assertEqual(saved.read_bytes(), b"local edits")
        self.assertEqual(len(self.manifest()["items"]["plan"]["versions"]), 2)

    def test_manifest_failure(self):
        with patch.object(self.store, "save", side_effect=OSError("full")):
            self.reject()

    def test_identical_then_restore(self):
        copy = Path(self.store.restore_files("plan", self.entry, 2)["folder"])
        before = self.state()
        self.assertIsNone(self.store.restore(self.folder, 2))
        self.assertEqual(before, self.state())
        v3 = self.store.restore(self.folder, 1)
        self.assertEqual(self.store.version_files(self.item / v3), self.store.version_files(self.first))
        self.assertEqual((copy / "plan.md").read_bytes(), b"approved")
        self.assertEqual((self.last / "plan.md").read_bytes(), b"approved")
        self.assertEqual(self.manifest()["items"]["plan"]["versions"][0]["mark"], "chosen")

    def test_working_files_differ_from_latest(self):
        (self.item / "plan.md").write_bytes(b"edited")
        self.assertTrue(self.store.restore(self.folder, 2))
        self.assertEqual((self.item / "plan.md").read_bytes(), b"approved")
