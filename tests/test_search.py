import io
import json
import os
import sqlite3
from contextlib import redirect_stdout
from functools import partial
from unittest.mock import patch

from artikeep import cli, collections, mcp_server, search
from tests.helpers import TempArchive


class PlainSQLite(sqlite3.Connection):
    """Exercise the real plain-table path even on builds with FTS5."""

    def execute(self, sql, *args):
        if "using fts5" in sql.lower():
            raise sqlite3.OperationalError("no such module: fts5")
        return super().execute(sql, *args)


class FilteredSearchTest(TempArchive):
    def setUp(self):
        super().setUp()
        # All 501 title matches outrank the eligible body matches.
        items = {}
        for i in range(501):
            key = "private-%03d" % i
            items[key] = {"dir": key, "title": "Delivery private", "project": "/private",
                          "agent": "claude-code", "main": "index.html"}
        private = self.store.items / "private-000"
        private.mkdir(parents=True)
        (private / "index.html").write_text("<p>Delivery confidential</p>")
        self.store.save({"items": items})
        self.project = str(self.work)
        for key, body in (("target-a", b"Delivery today"), ("target-b", b"Delivery delivery")):
            self.store.save_item(key, {"plan.md": body}, main="plan.md", title=key,
                                 agent="codex", project=self.project)
        self.ids = sorted(e["dir"] for e in self.store.load()["items"].values() if e["agent"] == "codex")
        collections.add(self.store, "Plans", self.ids)

    def test_fts(self):
        db, fts = search._connect(self.store)
        db.close()
        if not fts:
            self.skipTest("SQLite lacks FTS5")
        self.check_filters(self.ids[::-1])

    def test_plain_scan(self):
        with patch.object(sqlite3, "connect", partial(sqlite3.connect, factory=PlainSQLite)):
            self.check_filters(self.ids)

    def check_filters(self, expected):
        filters = dict(scope=self.project, kind="doc", agent="codex", collection="Plans")
        for options in [{k: v} for k, v in filters.items()] + [filters]:
            with self.subTest(options=options):
                for limit in (1, 2):
                    hits = search.search(self.store, "Delivery", limit=limit, **options)
                    self.assertEqual([h["id"] for h in hits], expected[:limit])
        self.assertEqual(search.search(self.store, "Delivery", scope=self.project, agent="claude-code"), [])
        self.assertCountEqual([h["id"] for h in search.search(self.store, "", **filters)], self.ids)

        with self.subTest(client="CLI"), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(["search", "Delivery", "--project", self.project, "--limit", "1", "--json"]), 0)
            self.assertEqual([h["id"] for h in json.loads(output.getvalue())], expected[:1])

        with patch.dict(os.environ, CLAUDE_PROJECT_DIR=self.project):
            server = mcp_server.Server(self.store, scope="project", allow_save=False)
        for query in ("Delivery", ""):
            with self.subTest(client="MCP", query=query):
                result = server.call("search_artifacts", {"query": query})
                self.assertNotIn("Delivery private", result)
                self.assertNotIn("private-", result)
                self.assertNotIn("confidential", result)
                self.assertIn(mcp_server.DATA_NOTE, result)
                hits = json.loads(result.split("\n", 1)[1])
                self.assertCountEqual([h["id"] for h in hits], self.ids)
                self.assertTrue(all(h["project"] == self.project for h in hits))
        self.assertIn("No archived items match", server.call("search_artifacts", {"query": "private"}))
