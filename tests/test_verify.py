import json
import subprocess
import sys

from artikeep import merge
from tests.helpers import ENTRY, TempArchive


class VerifyTest(TempArchive):
    def setUp(self):
        super().setUp()
        self.e, _ = self.store.save_item("x", {"index.html": b"page", "img/logo.png": b"logo"}, agent="codex")
        self.item = self.store.item_dir(self.e)
        self.v = self.e["versions"][0]
        self.root = self.item / self.v["dir"]

    def check(self, n=1):
        from artikeep.verify import verify
        return verify(self.store, self.e, n)

    def test_same_size_and_edits(self):
        before = self.store.manifest_path.read_bytes()
        (self.item / "index.html").write_bytes(b"edit")
        self.assertEqual(self.check()["working"]["changed"], ["index.html"])
        self.assertEqual(self.check()["status"], "verified")
        (self.root / "index.html").write_bytes(b"evil")
        report = self.check()
        self.assertEqual(report["status"], "problem")
        self.assertEqual(report["changed"], ["index.html"])
        self.assertEqual(self.store.manifest_path.read_bytes(), before)

    def test_legacy_rename_delete(self):
        self.v.pop("sources")
        self.v.pop("main", None)
        self.assertEqual(self.check()["status"], "unknown")
        (self.root / "img/logo.png").rename(self.root / "other")
        self.assertEqual(self.check()["missing"], ["img/logo.png"])
        self.v.pop("changed")
        self.assertEqual(self.check()["status"], "unknown")
        (self.root / "other").unlink()
        (self.root / "index.html").unlink()
        self.assertEqual(self.check()["status"], "problem")

    def test_viewers_and_renumbering(self):
        for name in ("canvas.json", "doc-page.md"):
            self.e, _ = self.store.save_item("x", {name: b"text"}, agent="codex")
            v = self.e["versions"][-1]
            d = self.item / v["dir"]
            (d / "index.html").write_text("<!-- artikeep doc viewer -->")
            (d / ".cache").mkdir()
            (d / ".cache/x").write_bytes(b"cache")
            (d / "_thumb.jpg").write_bytes(b"picture")
            self.assertEqual(set(v["sources"]), {name})
            self.assertEqual(self.check(v["n"])["status"], "verified")
        (self.root / "index.html").write_bytes(b"evil")
        other, _ = self.store.save_item("y", {"a": b"a"}, agent="codex", when="2020-01-01T00:00:00")
        merge.run(self.store, [self.e["dir"], other["dir"]])
        self.e = next(iter(self.store.load()["items"].values()))
        self.assertEqual(self.check(2)["changed"], ["index.html"])

    def test_unreadable_is_not_missing(self):
        from unittest.mock import patch
        with patch.object(self.store, "version_files", side_effect=PermissionError("denied")):
            r = self.check()
        self.assertEqual(r["status"], "problem")
        self.assertEqual(r["missing"], [])
        self.assertIn("unreadable", r["limitations"])

    def test_legacy_merged_omission(self):
        self.v.pop("sources")
        self.v.pop("main", None)
        self.store.save({"items": {"x": self.e}})
        (self.root / "img/logo.png").unlink()
        other, _ = self.store.save_item("y", {"a": b"a"}, agent="codex", when="2020-01-01T00:00:00")
        merge.run(self.store, [self.e["dir"], other["dir"]])
        self.e = next(iter(self.store.load()["items"].values()))
        self.assertEqual(self.check(2)["missing"], ["img/logo.png"])

    def test_snapshot_link_does_not_read_other_project(self):
        import shutil
        other, _ = self.store.save_item("private", {"private.md": b"private"}, agent="codex", project="/other")
        shutil.rmtree(self.root)
        self.root.symlink_to(self.store.item_dir(other), target_is_directory=True)
        report = self.check()
        self.assertNotIn("private", json.dumps(report))
        self.assertEqual(report["status"], "problem")

    def test_cli(self):
        def run(n, *opts):
            return subprocess.run([sys.executable, str(ENTRY), "verify", self.e["dir"], "--version", str(n), *opts],
                                  capture_output=True, text=True)
        self.assertEqual(run(1).returncode, 0)
        self.assertIn("verified", run(1).stdout)
        self.assertEqual(run(4).returncode, 2)
        self.v.pop("sources")
        self.v.pop("main", None)
        self.store.save({"items": {"x": self.e}})
        self.assertEqual(run(1).returncode, 3)
        (self.root / "index.html").unlink()
        result = run(1, "--json")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["missing"], ["index.html"])
