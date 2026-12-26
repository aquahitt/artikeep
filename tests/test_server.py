import json
import socket
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from tests.helpers import TempArchive


def free_pair() -> int:
    """A port p with p and p + 1 free."""
    for _ in range(50):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        t = socket.socket()
        try:
            t.bind(("127.0.0.1", p + 1))
            return p
        except OSError:
            continue
        finally:
            t.close()
    raise RuntimeError("no free port pair")


class ServerTest(TempArchive):
    def setUp(self):
        super().setUp()
        from artikeep import server
        self.e1, _ = self.store.save_item("a", {"index.html": "<title>Кухня</title><p>планировка кухни</p>".encode()},
                                          agent="codex", main="index.html")
        self.store.save_item("a", {"index.html": "<title>Кухня</title><p>планировка кухни и гостиной</p>".encode()},
                             agent="codex", main="index.html")
        port = free_pair()
        self.app = server.App(self.store, port)
        self.api = ThreadingHTTPServer(("127.0.0.1", port), server.app_handler(self.app))
        self.content = ThreadingHTTPServer(("127.0.0.1", port + 1), server.content_handler(self.app))
        for s in (self.api, self.content):
            threading.Thread(target=s.serve_forever, daemon=True).start()
        self.B, self.C = "http://127.0.0.1:%d" % port, "http://127.0.0.1:%d" % (port + 1)
        self.H = {"X-Artikeep-Token": self.app.token}

    def tearDown(self):
        for s in (self.api, self.content):
            s.shutdown()
            s.server_close()
        super().tearDown()

    def req(self, url, method="GET", data=None, headers=None):
        r = urllib.request.Request(url, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(r, timeout=20) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def post(self, path, body):
        return self.req(self.B + path, "POST", json.dumps(body).encode(), dict(self.H, **{"Content-Type": "application/json"}))

    def test_api_needs_token_and_local_host(self):
        self.assertEqual(self.req(self.B + "/api/data")[0], 403)
        self.assertEqual(self.req(self.B + "/api/data", headers={"X-Artikeep-Token": "x"})[0], 403)
        self.assertEqual(self.req(self.B + "/api/data", headers=dict(self.H, Host="attacker.example"))[0], 403)
        self.assertEqual(self.req(self.B + "/api/data", "OPTIONS")[0], 403)
        st, body = self.req(self.B + "/api/data", headers=self.H)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["items"][0]["title"], "Кухня")
        st, page = self.req(self.B + "/")
        self.assertIn(self.app.token.encode(), page)  # the page carries the token; other origins cannot read it

    def test_content_origin_serves_items_only(self):
        d = self.e1["dir"]
        self.assertEqual(self.req(self.C + "/items/%s/index.html" % d)[0], 200)
        for bad in ("/manifest.json", "/.hooklog/errors.log", "/items/../manifest.json", "/api/data"):
            self.assertEqual(self.req(self.C + bad, headers=self.H)[0], 404, bad)
        self.assertEqual(self.req(self.B + "/items/%s/index.html" % d)[0], 404)  # artifacts never on the app origin

    def test_history_matches_and_version_copy(self):
        import io
        import zipfile
        from artikeep import gallery
        for text, request in (("pickup shared", "purple"), ("delivery shared", "blue")):
            e, _ = self.store.save_item("plan", {"plan.md": text.encode()}, main="plan.md",
                                        agent="codex", request=request)
        gallery.build(self.store, self.store.load())
        self.assertNotIn("pickup shared", (self.home / "index.html").read_text())
        def hits(q, suffix="&history=1"):
            status, body = self.req(self.B + "/api/search?q=" + q + suffix, headers=self.H)
            self.assertEqual(status, 200)
            return json.loads(body)["hits"]
        self.assertFalse(hits("pickup", ""))
        self.assertEqual(hits("pickup")[0]["matches"][0]["version"], 1)
        self.assertEqual(hits("purple")[0]["matches"][0]["source"], "request")
        self.assertEqual([m["version"] for m in hits("shared")[0]["matches"]], [2, 1])
        self.assertFalse(hits("absent"))
        url = self.B + "/api/export/" + e["dir"] + "?format=zip&version=1"
        status, data = self.req(url, headers=self.H)
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(z.read(next(f for f in z.namelist() if f.endswith("/plan.md"))), b"pickup shared")
        self.assertEqual((self.store.item_dir(e) / "plan.md").read_text(), "delivery shared")
        self.assertEqual(len(self.manifest()["items"]["plan"]["versions"]), 2)

    def test_full_text_search(self):
        st, body = self.req(self.B + "/api/search?q=%D0%B3%D0%BE%D1%81%D1%82%D0%B8%D0%BD%D0%BE%D0%B9", headers=self.H)  # гостиной
        hits = json.loads(body)["hits"]
        self.assertEqual([h["id"] for h in hits], [self.e1["dir"]])
        self.assertIn("[гостиной]", hits[0]["snippet"])

    def test_failed_restore_api(self):
        item = self.store.item_dir(self.e1)
        url = "/api/item/%s/restore" % self.e1["dir"]
        self.assertEqual(json.loads(self.post(url, {"n": 2})[1])["note"], "unchanged")
        before = self.manifest()
        original = (item / "index.html").read_bytes()
        rename = Path.replace

        def fail_install(path, target):
            if path.parent.name == "current" and target.parent == item:
                raise OSError("interrupted")
            return rename(path, target)

        for fault in (mock.patch.object(Path, "write_bytes", side_effect=OSError("full")),
                      mock.patch.object(Path, "replace", fail_install),
                      mock.patch.object(self.store, "save", side_effect=OSError("full"))):
            with fault:
                code, body = self.post(url, {"n": 1})
            self.assertEqual((code, json.loads(body)["code"]), (500, "restoreWrite"))
            self.assertEqual((item / "index.html").read_bytes(), original)
            self.assertEqual(self.manifest(), before)
        first = item / self.e1["versions"][0]["dir"]
        (first / "index.html").unlink()
        for partial in (False, True):
            if partial:
                (first / "logo.png").write_bytes(b"image")
            code, body = self.post(url, {"n": 1})
            self.assertEqual((code, json.loads(body)["code"]), (409, "restoreIncomplete"))
            self.assertEqual((item / "index.html").read_bytes(), original)
            self.assertEqual(self.manifest(), before)

    def test_edit_restore_delete(self):
        d = self.e1["dir"]
        sig = json.loads(self.req(self.B + "/api/version", headers=self.H)[1])["sig"]
        self.assertEqual(self.post("/api/item/%s/edit" % d, {"title": "Кухня 2", "description": "заметка"})[0], 200)
        self.assertNotEqual(json.loads(self.req(self.B + "/api/version", headers=self.H)[1])["sig"], sig)
        self.assertEqual(self.post("/api/item/%s/restore" % d, {"n": 1})[0], 200)
        e = self.manifest()["items"]["a"]
        self.assertEqual((e["title"], e["description"]), ("Кухня 2", "заметка"))
        self.assertEqual([v["label"] for v in e["versions"]], [None, None, "restored v1"])
        self.assertNotIn("гостиной", (self.home / "items" / d / "index.html").read_text())
        self.assertEqual(self.post("/api/item/%s/restore" % d, {"n": 9})[0], 404)
        self.assertEqual(self.post("/api/item/%s/delete" % d, {})[0], 200)
        self.assertNotIn("a", self.manifest()["items"])
        self.assertFalse((self.home / "items" / d).exists())

    def test_upload_detects_exports(self):
        conv = [{"uuid": "c", "name": "n", "chat_messages": [{"content": [{"type": "tool_use", "name": "artifacts",
                 "input": {"id": "x", "type": "text/markdown", "title": "Notes", "command": "create", "content": "# N"}}]}]}]
        st, body = self.req(self.B + "/api/upload?name=conversations.json", "POST", json.dumps(conv).encode(), self.H)
        self.assertEqual((st, json.loads(body)["kind"]), (200, "claude-ai"))
        st, body = self.req(self.B + "/api/upload?name=report.md", "POST", b"# Report", self.H)
        self.assertEqual(json.loads(body)["kind"], "file")
        agents = sorted(e["agent"] for e in self.manifest()["items"].values())
        self.assertEqual(agents, ["claude-ai", "codex", "import"])

    def test_verify_and_invalid_selectors(self):
        for action in ("verify", "export"):
            url = "%s/api/%s/%s?format=zip&version=" % (self.B, action, self.e1["dir"])
            self.assertEqual(self.req(url + "2")[0], 403)
            for bad in ("", "0", "-1", "1&version=2", "abc", "99"):
                with self.subTest(action=action, version=bad):
                    self.assertEqual(self.req(url + bad, headers=self.H)[0], 400)
        code, body = self.req(self.B + "/api/verify/" + self.e1["dir"] + "?version=2", headers=self.H)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["status"], "verified")

    def test_summary_api(self):
        import subprocess
        import sys
        import time
        import urllib.parse
        from artikeep import export, gallery
        from artikeep.adapters import codex_summary as summary
        from tests.helpers import ENTRY

        a, b = [str(self.work / d / "project") for d in ("a", "b")]
        for project in (a, b):
            Path(project).mkdir(parents=True)
            e, _ = self.store.save_item(project, {"plan.md": b"plan"}, project=project, agent="codex")
        url = self.B + "/api/codex-summary"
        def get(*projects):
            return self.req(url + "?" + urllib.parse.urlencode({"project": projects}, doseq=True), headers=self.H)
        self.assertEqual(self.req(url)[0], 403)
        for args in ((), ("",), (a, b), (str(self.work),)):
            self.assertEqual(get(*args)[0], 400)
        self.assertEqual(json.loads(get(a)[1])["state"], "none")
        summary.record(self.store, b, "PRIVATE_SESSION", time.time_ns(), {"PRIVATE_PATH": "saved"})
        for n, (files, state) in enumerate(((None, "unavailable"), ({}, "empty"),
                                          ({"ok": "saved", "old": "unchanged", "a": "skipped: empty file",
                                            "b": "failed: archive write failed"}, "saved"))):
            summary.record(self.store, a, "sid", (n + 1) * 1000000000, files)
            with mock.patch("artikeep.notify.notify") as notify:
                code, body = get(a)
                notify.assert_not_called()
            self.assertEqual(code, 200)
            self.assertNotIn(b"PRIVATE", body)
            report = json.loads(body)
            self.assertEqual(report["state"], state)
            self.assertTrue(report["stale"])
        self.assertEqual(report["counts"], dict(saved=1, unchanged=1, skipped=1, failed=1))
        out = subprocess.check_output([sys.executable, str(ENTRY), "codex-summary", "--project", a], text=True)
        self.assertIn("saved 1, unchanged 1, skipped 1, failed 1", out)
        gallery.build(self.store, self.store.load())
        self.assertNotIn(b"PRIVATE_SESSION", (self.home / "index.html").read_bytes())
        self.assertNotIn(b"PRIVATE_SESSION", export.build(self.store, e["dir"], "zip")[1])
        for bad in ("{", "[]", '{"stamp":1,"session":"x","files":{"a":"bad"}}',
                    summary._path(self.store, b).read_text()):
            summary._path(self.store, a).write_text(bad)
            self.assertEqual(json.loads(get(a)[1])["state"], "broken")

    def test_numbered_zip(self):
        import io
        import zipfile
        item = self.store.item_dir(self.e1)
        approved = (item / "index.html").read_bytes()
        (item / "index.html").write_bytes(b"local")
        url = "%s/api/export/%s?format=zip&version=2" % (self.B, self.e1["dir"])
        code, data = self.req(url, headers=self.H)
        self.assertEqual(code, 200)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(z.read(next(x for x in z.namelist() if x.endswith("/index.html"))), approved)
        self.assertEqual((item / "index.html").read_bytes(), b"local")

    def test_export_download(self):
        d = self.e1["dir"]
        code, _ = self.req("%s/api/export/%s" % (self.B, d))
        self.assertEqual(code, 403)  # the token is required, like every /api/ call
        code, body = self.req("%s/api/export/%s?format=html&version=1" % (self.B, d), headers=self.H)
        self.assertEqual(code, 200)
        self.assertIn("планировка кухни", body.decode())
        self.assertNotIn("гостиной", body.decode())
        code, body = self.req("%s/api/export/%s?format=zip" % (self.B, d), headers=self.H)
        self.assertEqual((code, body[:2]), (200, b"PK"))
        code, body = self.req("%s/api/export/%s?format=docx" % (self.B, d), headers=self.H)
        self.assertEqual(code, 400)
        self.assertEqual(self.req("%s/api/export/nope" % self.B, headers=self.H)[0], 400)

    def test_marks_and_star(self):
        d = self.e1["dir"]
        post = lambda action, body: self.req("%s/api/item/%s/%s" % (self.B, d, action), "POST", json.dumps(body).encode(), self.H)
        self.assertEqual(post("mark", {"n": 2, "mark": "chosen"})[0], 200)
        self.assertEqual(post("mark", {"n": 1, "mark": "rejected"})[0], 200)
        self.assertEqual(post("star", {"on": True})[0], 200)
        e = self.manifest()["items"]["a"]
        self.assertEqual([v.get("mark") for v in e["versions"]], ["rejected", "chosen"])
        self.assertTrue(e["star"])
        from artikeep import gallery
        data = gallery.gallery_data(self.store, self.store.load())["items"][0]
        self.assertEqual(([v["mark"] for v in data["versions"]], data["star"]), (["rejected", "chosen"], True))
        post("mark", {"n": 2, "mark": ""})
        post("star", {"on": False})
        e = self.manifest()["items"]["a"]
        self.assertNotIn("mark", e["versions"][1])
        self.assertNotIn("star", e)
        self.assertEqual(post("mark", {"n": 1, "mark": "great"})[0], 500)  # only chosen / rejected
        self.assertEqual(post("mark", {"n": 9, "mark": "chosen"})[0], 404)

    def test_collect(self):
        d = self.e1["dir"]
        post = lambda body: self.req("%s/api/item/%s/collect" % (self.B, d), "POST", json.dumps(body).encode(), self.H)
        self.assertEqual(post({"name": "Portal", "on": True})[0], 200)
        from artikeep import gallery
        self.assertEqual(gallery.gallery_data(self.store, self.store.load())["items"][0]["collections"], ["Portal"])
        self.assertEqual(post({"name": "Portal", "on": False})[0], 200)
        self.assertEqual(post({"name": "Portal", "on": False})[0], 404)
        self.assertEqual(post({"name": "  ", "on": True})[0], 500)


class NotifyTest(TempArchive):
    def test_rate_limited_and_text_passed_as_argument(self):
        from artikeep import notify
        self.store.settings["notify"] = True
        calls = []
        with mock.patch.object(notify.subprocess, "Popen", lambda cmd, **kw: calls.append(cmd)), \
                mock.patch.object(notify.shutil, "which", lambda name: "/usr/bin/" + name), \
                mock.patch.object(notify.sys, "platform", "darwin"):
            self.assertTrue(notify.notify(self.store, "publish", 'copy "not" saved'))
            self.assertFalse(notify.notify(self.store, "publish", "again"))  # within the hour
            self.assertTrue(notify.notify(self.store, "push", "other kind"))
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], "osascript")
        self.assertIn('copy "not" saved', calls[0])  # an argv item, never spliced into AppleScript
        self.assertFalse(any('copy "not" saved' in part for part in calls[0][1:-2]))

    def test_off_switch(self):
        from artikeep import notify
        self.store.settings["notify"] = False
        self.assertFalse(notify.notify(self.store, "x", "y"))


if __name__ == "__main__":
    unittest.main()
