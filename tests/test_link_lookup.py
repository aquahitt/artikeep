import io
import zipfile

from artikeep import export, gallery, merge
from tests.helpers import TempArchive

OLD = 'https://example.org/old?a=%2F&b="<test>"#part'
NEW = "https://example.org/new"
ORIGIN = "https://example.org/original"


class LinkTest(TempArchive):
    def test_merge_preserves_all_web_links_without_exporting_them(self):
        def save(key, day, **kw):
            e, _ = self.store.save_item(key, {"index.html": b"<p>test content</p>"}, agent="codex",
                                        main="index.html", when="2026-11-%02dT10:00:00" % day, **kw)
            return e["dir"]
        a = save("file:/tmp/report", 1, origin="/tmp/report")
        b = save("other", 2, url=OLD, origin=ORIGIN)
        c = save(NEW, 3, url=NEW)
        merge.run(self.store, [a, b, c])
        item, = gallery.build(self.store, self.store.load())["items"]
        self.assertCountEqual(item["links"], [NEW, OLD, ORIGIN])
        self.assertEqual(item["dir"], a)
        self.assertEqual(item["url"], NEW)
        for fmt in ("html", "zip"):
            data = export.build(self.store, a, fmt)[1]
            if fmt == "zip":
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    data = b"".join(z.read(name) for name in z.namelist())
            for link in (OLD, ORIGIN):
                self.assertNotIn(link.encode(), data)
