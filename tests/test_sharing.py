import io
import subprocess
import sys
import zipfile

from artikeep import export
from tests.helpers import ENTRY, TempArchive


class SharingTest(TempArchive):
    def test_metadata_and_source(self):
        for data in (b"FIRST", b"SECOND"):
            e, _ = self.store.save_item("x", {"plan.md": data, "README.txt": b"user supplied"},
                                        agent="codex", main="plan.md", title="Plan", request="PRIVATE_REQUEST",
                                        origin="/PRIVATE_PATH", url="https://PRIVATE_URL", session="PRIVATE_SESSION",
                                        extra={"former_urls": ["https://PRIVATE_FORMER"]})
        from artikeep.viewers import make_doc_viewer
        item = self.store.item_dir(e)
        for folder in [item] + [item / v["dir"] for v in e["versions"]]:
            make_doc_viewer(folder, e)
            self.assertIn(b"PRIVATE_URL", (folder / "index.html").read_bytes())
        for n, expected in ((1, b"FIRST"), (2, b"SECOND"), (None, b"SECOND")):
            with self.subTest(n=n):
                name, buf, _ = export.build(self.store, e["dir"], "zip", n, sharing=True)
                with zipfile.ZipFile(io.BytesIO(buf)) as z:
                    self.assertEqual(len(set(z.namelist())), len(z.namelist()))
                    self.assertTrue(any(z.read(x) == expected for x in z.namelist()))
                    self.assertTrue(any(z.read(x) == b"user supplied" for x in z.namelist()))
                    for x in z.namelist():
                        self.assertNotIn(b"PRIVATE_", x.encode() + z.read(x))
                original = export.build(self.store, e["dir"], "zip", n)[1]
                with zipfile.ZipFile(io.BytesIO(original)) as z:
                    contents = b"".join(z.read(x) for x in z.namelist())
                    if n is None:
                        self.assertIn(b"Working files", contents)
                    self.assertIn(b"PRIVATE_REQUEST", contents)
                    self.assertIn(b"PRIVATE_URL", contents)
                    self.assertNotIn(b"PRIVATE_FORMER", contents)

    def test_cli(self):
        e, _ = self.store.save_item("x", {"plan.md": b"raw"}, agent="codex", origin="/PRIVATE_PATH")
        for flag in ([], ["--sharing"]):
            dest = self.work / ("share.zip" if flag else "context.zip")
            result = subprocess.run([sys.executable, str(ENTRY), "export", e["dir"], "--format", "zip",
                                     "-o", str(dest)] + flag, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            with zipfile.ZipFile(dest) as z:
                data = b"".join(z.read(x) for x in z.namelist())
                self.assertEqual(b"PRIVATE_PATH" in data, not flag)
