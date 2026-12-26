import io
import json
from contextlib import redirect_stdout
from functools import partial
from unittest.mock import patch

from artikeep import cli, collections, merge, search
from tests.helpers import TempArchive
from tests.test_search import PlainSQLite


class HistoryTest(TempArchive):
    def save(self, key, day, text, request=None, project=None):
        e, _ = self.store.save_item(key, {"plan.md": text.encode()}, title="Plan " + key, main="plan.md",
                                    agent="codex", project=project or str(self.work), request=request,
                                    when="2026-11-%02dT10:00:00" % day)
        return e["dir"]

    def setUp(self):
        super().setUp()
        self.a = self.save("a", 2, "Самовывоз pickup pickup", "Purple theme")
        self.save("a", 3, "Delivery pickup")

    def history(self, q, **filters):
        return search.search(self.store, q, history=True, **filters)

    def test_sources_and_grouping(self):
        self.assertEqual(search.search(self.store, "самовывоз"), [])
        self.assertNotIn("matches", search.search(self.store, "pickup")[0])
        self.assertEqual(self.history("самовывоз delivery"), [])
        self.assertEqual(self.history("purple pickup"), [])
        self.assertEqual(self.history("САМОВывоз")[0]["matches"], [
            dict(version=1, at="2026-11-02T10:00:00", source="file", path="plan.md", snippet="Самовывоз pickup pickup")])
        self.assertEqual(self.history("purple")[0]["matches"], [
            dict(version=1, at="2026-11-02T10:00:00", source="request", snippet="Purple theme")])
        self.assertEqual(self.history("Plan")[0]["matches"], [dict(source="title", snippet="Plan a")])
        self.save("b", 1, "pickup")
        hits = self.history("pickup", limit=1)
        self.assertEqual(len(hits), 1)
        self.assertEqual([m["version"] for m in hits[0]["matches"]], [2, 1])

    def test_long_excerpt_keeps_distant_terms(self):
        self.save("b", 4, "blue " + "middle " * 1000 + "red")
        match, = self.history("blue red")[0]["matches"]
        self.assertIn("blue", match["snippet"])
        self.assertIn("red", match["snippet"])
        self.assertLess(len(match["snippet"]), 300)

    def test_filters_merge_delete(self):
        b = self.save("b", 1, "pickup earlier")
        self.assertEqual(len(search.search(self.store, "pickup")), 2)
        collections.add(self.store, "Plans", [self.a])
        for options in (dict(scope="elsewhere"), dict(agent="import"), dict(kind="page"), dict(collection="other")):
            self.assertFalse(self.history("pickup", **options))
        hits = self.history("pickup", scope=str(self.work), agent="codex", kind="doc", collection="Plans")
        self.assertEqual([h["id"] for h in hits], [self.a])
        merge.run(self.store, [self.a, b])
        hit, = self.history("самовывоз")
        self.assertEqual((hit["id"], hit["matches"][0]["version"]), (self.a, 2))
        self.store.delete(self.a)
        self.assertFalse(self.history("pickup"))

    def test_without_fts(self):
        with patch("sqlite3.connect", partial(search.sqlite3.connect, factory=PlainSQLite)):
            self.test_filters_merge_delete()

    def test_cli(self):
        for args in ([], ["--json"]):
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["search", "--history", "самовывоз"] + args), 0)
            if args:
                self.assertEqual(json.loads(out.getvalue()), self.history("самовывоз"))
            else:
                for word in ("v1", "2026-11-02", "plan.md", "Самовывоз"):
                    self.assertIn(word, out.getvalue())
