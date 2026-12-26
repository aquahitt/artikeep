import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from artikeep import collections, export, gallery, mcp_server, search
from artikeep.store import Store
from tests.helpers import TempArchive


class TrashTest(TempArchive):
    def setUp(self):
        super().setUp()
        for data in (b"first", b"private"):
            e, _ = self.store.save_item("key", {"plan.md": data}, agent="import", main="plan.md",
                                        project="/project", request="ask", extra={"former_urls": ["https://old"]})
        self.folder = e["dir"]
        self.store.star(self.folder, True)
        self.store.mark(self.folder, 1, "chosen")
        collections.add(self.store, "Plans", [self.folder])
        self.before = self.store.load()
        self.item = self.store.item_dir(e)

    def test_roundtrip(self):
        from artikeep import trash
        for state in ("none", "init", "committed"):
            def git(*args):
                return subprocess.check_output(["git", "-C", str(self.home), "-c", "core.hooksPath=/dev/null",
                                                "-c", "user.name=Test", "-c", "user.email=test@example.org", *args])
            if state == "init":
                git("init", "-q")
            if state == "committed":
                git("add", "-A")
                git("commit", "--no-gpg-sign", "-qm", "seed")
            search.update_index(self.store)
            token = self.store.delete(self.folder)
            self.assertFalse(self.item.exists())
            self.assertFalse(search.search(self.store, "private"))
            self.assertFalse(gallery.gallery_data(self.store, self.store.load())["items"])
            with self.assertRaises(export.ExportError):
                export.build(self.store, self.folder, "zip")
            with self.assertRaises(ValueError):
                mcp_server.Server(self.store, "all", False).call("read_artifact", {"id": self.folder})
            if state != "none":
                self.assertNotIn(b".trash", git("status", "--porcelain"))
            row, = trash.list_items(Store(self.home))
            self.assertEqual(row["token"], token)
            self.assertTrue(row["deleted"])
            self.assertGreater(row["bytes"], 10)
            trash.restore(Store(self.home), token)
            self.assertEqual(self.store.load(), self.before)
            self.assertEqual(collections.load(self.store), {"Plans": [self.folder]})
            self.assertEqual((self.item / "plan.md").read_bytes(), b"private")

    def test_failures_and_restart(self):
        from artikeep import trash
        with patch.object(Path, "rename", side_effect=OSError("disk")), self.assertRaises(OSError):
            self.store.delete(self.folder)
        self.assertTrue(self.item.exists())
        with patch.object(self.store, "save", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.store.delete(self.folder)
        self.assertFalse(trash.list_items(Store(self.home).ensure()))
        self.assertEqual(self.store.load(), self.before)
        token = self.store.delete(self.folder)
        with patch.object(self.store, "save", side_effect=OSError("full")), self.assertRaises(OSError):
            trash.restore(self.store, token)
        self.assertFalse(self.item.exists())
        self.assertFalse(collections.load(self.store))
        trash.restore(self.store, token)
        self.assertEqual(self.store.load(), self.before)

    def test_interrupt_after_manifest_commit(self):
        from artikeep import trash
        save = self.store.save

        def interrupted(m):
            save(m)
            raise KeyboardInterrupt

        with patch.object(self.store, "save", interrupted), self.assertRaises(KeyboardInterrupt):
            self.store.delete(self.folder)
        row, = trash.list_items(Store(self.home).ensure())
        self.assertFalse(self.item.exists())
        with patch.object(self.store, "save", interrupted), self.assertRaises(KeyboardInterrupt):
            trash.restore(self.store, row["token"])
        self.assertEqual(trash.list_items(Store(self.home).ensure()), [])
        self.assertEqual(self.store.load(), self.before)
        self.assertEqual((self.item / "plan.md").read_bytes(), b"private")
        self.assertEqual(collections.load(self.store), {"Plans": [self.folder]})

    def test_reject_corrupt_record_before_move(self):
        from artikeep import trash
        token = self.store.delete(self.folder)
        path = self.store.trash / (token + ".json")
        record = json.loads(path.read_text())
        record["entry"]["dir"] = "../outside"
        record["groups"] = {}
        path.write_text(json.dumps(record))
        with patch.object(trash, "_move") as move, self.assertRaises(trash.Conflict):
            trash.restore(self.store, token)
        move.assert_not_called()
        self.assertEqual((self.store.trash / token / "plan.md").read_bytes(), b"private")

    def test_conflicts_and_purge(self):
        from artikeep import trash
        token = self.store.delete(self.folder)
        self.item.mkdir()
        with self.assertRaises(trash.Conflict):
            trash.restore(self.store, token)
        self.item.rmdir()
        other, _ = self.store.save_item("other", {"b": b"other"}, title="different", agent="import")
        collections.add(self.store, "Plans", [other["dir"]])
        with self.assertRaises(trash.Conflict):
            trash.restore(self.store, token)
        collections.delete(self.store, "Plans")
        self.store.save_item("key", {"b": b"new"}, title="new", agent="import")
        with self.assertRaises(trash.Conflict):
            trash.restore(self.store, token)
        with self.assertRaises(ValueError):
            trash.purge(self.store, token, False)
        trash.purge(self.store, token, True)
        self.assertFalse(trash.list_items(self.store))
        self.assertEqual(len(self.manifest()["items"]), 2)
