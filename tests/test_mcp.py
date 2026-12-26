import json
import os
import subprocess
import unittest

from tests.helpers import ENTRY, TempArchive


class McpTest(TempArchive):
    def setUp(self):
        super().setUp()
        self.repo = self.work / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.store.save_item("in", {"index.html": "<title>Кухня</title><p>Планировка кухни</p>".encode()}, agent="codex",
                             main="index.html", project=str(self.repo))
        self.store.save_item("in", {"index.html": "<title>Кухня</title><p>Планировка кухни и гостиной</p>".encode()},
                             agent="codex", main="index.html", project=str(self.repo))
        self.store.save_item("out", {"doc.md": "# Secret plan".encode()}, agent="import", main="doc.md", project="/elsewhere")

    def session(self, *calls, args=(), cwd=None):
        p = subprocess.Popen(["/usr/bin/env", "python3", str(ENTRY), "mcp", *args], cwd=str(cwd or self.repo),
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                             env=dict(os.environ, ARTIKEEP_HOME=str(self.home)))
        out = []
        msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"}]
        msgs += [{"jsonrpc": "2.0", "id": i + 1, "method": m, "params": prm} for i, (m, prm) in enumerate(calls)]
        stdout, _ = p.communicate("\n".join(json.dumps(x) for x in msgs) + "\n", timeout=60)
        for ln in stdout.splitlines():
            out.append(json.loads(ln))
        return out

    def tool(self, name, **a):
        return ("tools/call", {"name": name, "arguments": a})

    def text(self, reply):
        return reply["result"]["content"][0]["text"]

    def test_verify_workflow(self):
        e = self.manifest()["items"]["in"]
        q = self.session(self.tool("search_artifacts", query="Кухня", history=True))
        hit, = json.loads(self.text(q[1]).split("\n", 1)[1])
        args = dict(id=hit["id"], version=1)
        before = self.store.manifest_path.read_bytes()
        schema, check, read = self.session(("tools/list", {}), self.tool("verify_artifact", **args),
                                           self.tool("read_artifact", raw=True, **args))[1:]
        self.assertIn("verify_artifact", [t["name"] for t in schema["result"]["tools"]])
        self.assertEqual(check["result"]["structuredContent"]["status"], "verified")
        self.assertIn("Планировка", self.text(read))
        self.assertFalse((self.store.cache / "restore").exists())
        self.assertEqual(self.store.manifest_path.read_bytes(), before)
        m = self.manifest()
        v = m["items"]["in"]["versions"][0]
        v.pop("sources")
        v.pop("main", None)
        self.store.save(m)
        self.assertEqual(self.session(self.tool("verify_artifact", **args))[1]["result"]["structuredContent"]["status"], "unknown")
        (self.store.item_dir(e) / v["dir"] / "index.html").unlink()
        check, restore = self.session(self.tool("verify_artifact", **args), self.tool("restore_artifact", **args))[1:]
        self.assertEqual(check["result"]["structuredContent"]["missing"], ["index.html"])
        self.assertTrue(restore["result"]["isError"])

    def test_verify_private_merge(self):
        from artikeep import merge, mcp_server
        from unittest.mock import patch
        e, _ = self.store.save_item("https://old.invalid/private", {"private.md": b"secret"},
                                    project="/elsewhere", agent="codex", title="Confidential")
        dst = self.manifest()["items"]["out"]["dir"]
        merge.run(self.store, [dst, e["dir"]])
        server = mcp_server.Server(self.store, "project", False)
        server.scope = str(self.repo)
        with patch.object(self.store, "version_files", side_effect=AssertionError) as read:
            for ident in (dst, "https://old.invalid/private", "absent"):
                with self.assertRaisesRegex(ValueError, "^Item unavailable in this scope$"):
                    server.call("verify_artifact", {"id": ident, "version": 1})
            read.assert_not_called()

    def test_history_round_trip(self):
        from pathlib import Path
        for body, request in (("Pickup old", "Purple"), ("Delivery", "New")):
            self.store.save_item("plan", {"plan.md": body.encode()}, main="plan.md", project=str(self.repo),
                                 agent="codex", request=request, title="Plan")
        r = self.session(("tools/list", {}), self.tool("search_artifacts", query="Pickup", history=True),
                         self.tool("search_artifacts", query="Purple", history=True),
                         self.tool("search_artifacts", query="Delivery"))
        schema = next(t for t in r[1]["result"]["tools"] if t["name"] == "search_artifacts")["inputSchema"]
        self.assertEqual(schema["properties"]["history"]["type"], "boolean")
        self.assertNotIn('"matches"', self.text(r[4]))
        self.assertIn('"source": "request"', self.text(r[3]))
        hit, = json.loads(self.text(r[2]).split("\n", 1)[1])
        match, = hit["matches"]
        self.assertEqual((match["source"], match["version"], match["snippet"]), ("file", 1, "Pickup old"))
        args = dict(id=hit["id"], version=match["version"])
        self.assertFalse((self.store.cache / "restore").exists())
        r = self.session(self.tool("read_artifact", file=match["path"], **args),
                         self.tool("restore_artifact", **args), self.tool("read_artifact", id=hit["id"]))
        self.assertTrue(self.text(r[1]).endswith("Pickup old"))
        copy = json.loads(self.text(r[2]).split("\n", 1)[1])
        self.assertEqual((Path(copy["folder"]) / "plan.md").read_bytes(), b"Pickup old")
        self.assertTrue(self.text(r[3]).endswith("Delivery"))
        self.assertEqual(len(self.manifest()["items"]["plan"]["versions"]), 2)

    def test_history_isolation_after_merge(self):
        from artikeep import merge
        def save(key, project):
            e, _ = self.store.save_item(key, {"plan.md": ("Shared " + key).encode()}, title=key,
                                        agent="codex", main="plan.md", project=project)
            return e["dir"]
        a, b = [save(k, str(self.repo)) for k in ("first", "second")]
        other = save("confidential", "/elsewhere")
        for count in (2, 1):
            result = self.text(self.session(self.tool("search_artifacts", query="Shared", history=True))[1])
            self.assertNotIn("confidential", result)
            self.assertNotIn("elsewhere", result)
            hits = json.loads(result.split("\n", 1)[1])
            self.assertEqual(len(hits), count)
            self.assertEqual(sum(len(h["matches"]) for h in hits), 2)
            if count == 2:
                merge.run(self.store, [a, b])
        with self.assertRaises(merge.MergeError):
            merge.run(self.store, [a, other])

    def test_handshake_and_scope(self):
        r = self.session(("tools/list", {}), self.tool("search_artifacts", query="кухни"), self.tool("search_artifacts"))
        self.assertEqual(r[0]["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(len(r), 4)  # the notification gets no reply
        names = [t["name"] for t in r[1]["result"]["tools"]]
        self.assertNotIn("save_artifact", names)
        self.assertIn("Кухня", self.text(r[2]))
        self.assertNotIn("Secret", self.text(r[3]))  # other project stays hidden

    def test_read_versions_diff_and_guards(self):
        hits = json.loads(self.text(self.session(self.tool("search_artifacts", query="кухня"))[1]).split("\n", 1)[1])
        iid = hits[0]["id"]
        r = self.session(self.tool("read_artifact", id=iid), self.tool("list_versions", id=iid), self.tool("diff_versions", id=iid),
                         self.tool("read_artifact", id=iid, file="../../manifest.json"), self.tool("save_artifact", title="x", content="y"))
        self.assertIn("Планировка кухни и гостиной", self.text(r[1]))
        self.assertEqual(len(json.loads(self.text(r[2]))["versions"]), 2)
        self.assertIn("гостиной", self.text(r[3]))
        self.assertTrue(r[4]["result"]["isError"])
        self.assertTrue(r[5]["result"]["isError"])
        self.assertIn("--allow-save", self.text(r[5]))
        out_dir = [e["dir"] for k, e in self.manifest()["items"].items() if k == "out"][0]
        r = self.session(self.tool("read_artifact", id=out_dir))
        self.assertIn("outside", self.text(r[1]))

    def test_desktop_saves_as_claude_desktop_and_is_told_to(self):
        r = self.session(self.tool("save_artifact", title="Chat page", content="<!doctype html><title>Chat page</title>"),
                         args=("--scope", "all", "--allow-save", "--agent", "claude-desktop"), cwd="/")
        self.assertIn("save_artifact", r[0]["result"]["instructions"])
        self.assertIn("version 1", self.text(r[1]))
        e = [e for k, e in self.manifest()["items"].items() if k.startswith("mcp:")][0]
        self.assertEqual((e["agent"], e["main"], e.get("project")), ("claude-desktop", "index.html", None))
        plain = self.session(("tools/list", {}))
        self.assertNotIn("save_artifact", plain[0]["result"]["instructions"])

    def test_save_when_allowed(self):
        r = self.session(("tools/list", {}), self.tool("save_artifact", title="Notes", content="# Notes\n\nA", filename="notes.md"),
                         self.tool("save_artifact", title="Notes", content="# Notes\n\nB", filename="notes.md"), args=("--allow-save",))
        self.assertIn("save_artifact", [t["name"] for t in r[1]["result"]["tools"]])
        self.assertIn("version 1", self.text(r[2]))
        self.assertIn("version 2", self.text(r[3]))
        e = [e for k, e in self.manifest()["items"].items() if k.startswith("mcp:")][0]
        self.assertEqual((e["agent"], e["project"]), ("mcp", str(self.repo)))


if __name__ == "__main__":
    unittest.main()
