import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

from artikeep import export, mcp_server
from tests.helpers import ENTRY, TempArchive


class SelectionTest(TempArchive):
    def setUp(self):
        super().setUp()
        for content in (b"draft", b"approved"):
            self.e, _ = self.store.save_item("x", {"plan.md": content, "img/logo.png": b"logo"},
                                             main="plan.md", agent="codex")
        self.id = self.e["dir"]
        self.item = self.store.item_dir(self.e)
        self.latest = self.item / self.e["versions"][-1]["dir"]
        (self.item / "plan.md").write_bytes(b"unsaved edit")
        self.server = mcp_server.Server(self.store, "all", False)

    def zipped(self, n=None):
        data = export.build(self.store, self.id, "zip", n)[1]
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return z.read(next(f for f in z.namelist() if f.endswith("/plan.md")))

    def test_all_consumers(self):
        for n, content in enumerate((b"draft", b"approved"), 1):
            self.assertEqual(self.zipped(n), content)
            args = dict(id=self.id, version=n)
            self.assertTrue(self.server.call("read_artifact", dict(args, raw=True)).endswith(content.decode()))
            copy = json.loads(self.server.call("restore_artifact", args).split("\n", 1)[1])
            self.assertEqual((Path(copy["folder"]) / "plan.md").read_bytes(), content)
        self.assertEqual(self.zipped(), b"unsaved edit")
        self.assertIn("unsaved edit", self.server.call("read_artifact", dict(id=self.id)))
        self.assertEqual((self.item / "plan.md").read_bytes(), b"unsaved edit")

    def test_original_main_after_rename(self):
        self.store.save_item("x", {"renamed.md": b"other"}, agent="codex", main="renamed.md")
        text = self.server.call("read_artifact", dict(id=self.id, version=2, raw=True))
        self.assertTrue(text.endswith("approved"))

    def test_exact_only(self):
        self.latest.rename(self.item / "lost")
        for n in (0, 2, 3):
            with self.assertRaises(export.ExportError):
                self.zipped(n)
            for name in ("read_artifact", "restore_artifact"):
                with self.assertRaises(ValueError):
                    self.server.call(name, dict(id=self.id, version=n))

    def test_partial_requires_opt_in(self):
        (self.latest / "img/logo.png").unlink()
        before = self.store.manifest_path.read_bytes()
        with self.assertRaisesRegex(export.ExportError, "logo.png"):
            self.zipped(2)
        for name in ("read_artifact", "restore_artifact"):
            with self.assertRaisesRegex(ValueError, "logo.png"):
                self.server.call(name, dict(id=self.id, version=2))
        dest = self.work / "partial"
        args = [sys.executable, str(ENTRY), "restore", self.id, "--version", "2", "--to", str(dest)]
        self.assertNotEqual(subprocess.run(args, capture_output=True).returncode, 0)
        self.assertFalse(dest.exists())
        with self.assertRaises(ValueError):
            self.store.restore_files("x", self.e, 2, self.item / "new", partial=True)
        result = subprocess.run(args + ["--partial"], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"img/logo.png", result.stdout)
        self.assertEqual((dest / "plan.md").read_bytes(), b"approved")
        self.assertEqual(json.loads((dest / ".artikeep-restore.json").read_text())["missing"], ["img/logo.png"])
        self.assertEqual(self.store.manifest_path.read_bytes(), before)
        self.assertEqual((self.item / "plan.md").read_bytes(), b"unsaved edit")
