"""Claude Code: the Artifact tool, the Claude Docs connector, scratchpad drafts.

Hooks (installed by `artikeep install`, or by the Claude Code plugin):
  publish   PostToolUse on Artifact: copy the page and its files, snapshot a version.
  docs      PostToolUse on mcp__claude_ai_Claude_Docs__*: log writes; decode `export`
            results into doc-<tab>.<ext>; remember which docs are unexported.
  stop      Stop: mirror scratchpad pages into drafts/; once per edit series, ask
            Claude to export docs it changed (Docs has no other way to get the text).
  check     SessionStart: archive recent publishes the hook missed, from transcripts.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
from pathlib import Path

from artikeep import config, provenance
from artikeep.store import RESTORE_MARK, Store
from artikeep.util import (
    copy_file, html_title, now_iso, project_root, resolve, text_blob, with_charset,
)

URL_RE = re.compile(r"https://claude\.ai/(?:code/)?artifact/[0-9A-Za-z-]+")
ABS_PATH_RE = re.compile(r"(/(?:private/)?(?:tmp|var|Users|home)/[^\s\"'`<>|]+)")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
DOC_WRITE_TOOLS = ("__batch", "__update", "__create", "__delete")
EXPORT_EXT = {"markdown": "md", "notion": "notion.md", "text": "txt", "html": "html", "docx": "docx", "pdf": "pdf"}
TMP_ROOT = Path("/private/tmp") if Path("/private/tmp").exists() else Path("/tmp")
TRANSCRIPTS = Path.home() / ".claude" / "projects"
DRAFT_EXT = {".html", ".htm", ".css", ".js", ".mjs", ".svg", ".json"}
DRAFT_SKIP_DIRS = {"node_modules", "__pycache__", ".git", "Default", "GPUPersistentCache"}
DRAFT_MAX_BYTES = 5 * 1024 * 1024
DRAFT_MAX_DEPTH = 3  # page sources sit shallow; deeper trees are tool output


def _t(store: Store, ru: str, en: str) -> str:
    return ru if config.lang(store.settings) == "ru" else en


def _say(msg: str) -> None:
    print(json.dumps({"systemMessage": msg}, ensure_ascii=False))


def _alarm(store: Store, kind: str, msg: str) -> None:
    """Say it in the session and on the desktop: a failed capture must be seen."""
    from artikeep.notify import notify
    _say(msg)
    notify(store, kind, msg)


def _provenance(store: Store, payload: dict) -> dict:
    """The request and session behind a version made by this tool call."""
    if not provenance.enabled(store.settings):
        return {}
    request = provenance.claude_code_request(payload.get("transcript_path"), payload.get("tool_use_id"))
    return provenance.for_version(store.settings, request, payload.get("session_id"))


# ---------------------------------------------------------------- Artifact tool


def _continue_restored(store: Store, m: dict, url, sources) -> str | None:
    """Files that `restore` copied out and an agent publishes again under a new link belong to
    the same item: it takes the new url as its key (the old one is kept in former_urls) and the
    next version is labelled "republished from vN". Returns that label."""
    if not url or url in m["items"]:
        return None
    for src in sources:
        if not src:
            continue
        for folder in list(Path(src).parents)[:4]:
            mark = folder / RESTORE_MARK
            if not mark.is_file():
                continue
            try:
                info = json.loads(mark.read_text(encoding="utf-8"))
                # Another restored copy may already have moved this item to a new URL.
                key, old = store.find(m, info["dir"])
                if key != info["key"] and info["key"] not in old.get("former_urls", []):
                    return None
            except Exception:
                return None
            m["items"][url] = m["items"].pop(key)
            old["former_urls"] = [u for u in old.get("former_urls", []) if u != url] + [key]
            old.pop("deleted", None)
            return "republished from v%d" % info["version"]
    return None


def _same_file(a, b) -> bool:
    return bool(a and b) and os.path.normpath(str(a)) == os.path.normpath(str(b))


def _continue_known(store: Store, m: dict, url, ti: dict, source, session) -> str | None:
    """A hosted artifact belongs to one account. After the account changes (clauth, a re-login)
    the agent cannot update the old one and publishes the same work again as a new artifact, with a
    new link. Left alone that makes a second item. Instead the item continues under the new link
    when one of the same session published the same source file (or, for a canvas made from a type,
    the same type and title). The old link goes to former_urls, and publishing to it again later
    finds the item too. Off with "continue_republished": false."""
    if not url or not store.settings.get("continue_republished", True):
        return None
    fresh = m["items"].get(url)
    if fresh is not None and (fresh.get("versions") or fresh.get("former_urls")):
        return None  # a link that already has history is its own item
    for key, e in m["items"].items():
        if fresh is None and url in e.get("former_urls", []):  # an earlier link of an item: back to it
            m["items"][url] = m["items"].pop(key)
            e.setdefault("former_urls", []).append(key)
            e["former_urls"] = [u for u in e["former_urls"] if u != url]
            return "continued on another link"
    if not session:
        return None
    best = None
    for key, e in m["items"].items():
        if key == url or e.get("deleted") or e.get("agent", "claude-code") != "claude-code" or not key.startswith("http"):
            continue
        mine = [p for p in e.get("publishes", []) if p.get("session") == session]
        if not mine:
            continue
        if ti.get("file_path") and not ti.get("asset"):
            hit = any(_same_file(p.get("source"), ti["file_path"]) for p in mine)
        elif ti.get("type_url") and ti.get("title"):
            hit = e.get("type_url") == ti["type_url"] and (e.get("title") or "").strip() == ti["title"].strip()
        else:
            hit = False
        if hit and (best is None or (e.get("updated") or "") > (m["items"][best].get("updated") or "")):
            best = key
    if best is None:
        return None
    e = m["items"].pop(best)
    e.setdefault("former_urls", []).append(best)
    if fresh is not None:
        # the new link was only created so far (an empty canvas from its type): fold it in
        e["publishes"] = e.get("publishes", []) + fresh.get("publishes", [])
        folder = store.items / fresh["dir"]
        if fresh["dir"] != e["dir"] and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    m["items"][url] = e
    return "continued on a new link"


def handle_artifact(store: Store, payload: dict):
    ti = payload.get("tool_input") or {}
    action = ti.get("action") or "publish"
    if action not in ("publish", "read", "delete"):
        return None
    resp_text = json.dumps(payload.get("tool_response"), ensure_ascii=False, default=str)
    resp_urls = URL_RE.findall(resp_text)
    url = ti.get("url") or (resp_urls[0] if resp_urls else None)
    cwd = payload.get("cwd") or os.getcwd()
    root = resolve(ti["root"], cwd) if ti.get("root") else Path(cwd)
    when = payload.get("timestamp") or now_iso()

    with store.lock("manifest"):
        m = store.load()
        if action == "delete":
            if url and url in m["items"] and not ti.get("path"):
                m["items"][url]["deleted"] = now_iso()
                store.save(m)
            return "deleted"
        if action == "read":
            # A read of our own artifact saves the server's page to a file: keep it as a snapshot.
            if not url or ti.get("path") or ti.get("paths"):
                return None
            saved = [p for p in ABS_PATH_RE.findall(resp_text) if p.endswith((".html", ".htm")) and Path(p).is_file()]
            if not saved:
                return None
            entry = store.entry_for(m, url, ti.get("title") or html_title(saved[0]))
            entry.setdefault("url", url)
            entry.setdefault("agent", "claude-code")
            copy_file(saved[0], store.item_dir(entry) / "server" / "index.html")
            entry["server_snapshot"] = now_iso()
            store.save(m)
            return "read"

        key = url or ("local:" + str(ti.get("file_path") or ti.get("type_url") or now_iso()))
        source = resolve(ti["file_path"], cwd) if ti.get("file_path") and not ti.get("asset") else None
        title_guess = ti.get("title") or (html_title(source) if source else None) or (source.stem if source else None)
        relabel = _continue_restored(store, m, url, [source] + [
            resolve(s["from"] if isinstance(s, dict) else s, root) for s in (
                ti["files"].values() if isinstance(ti.get("files"), dict) else [])
            if isinstance(s, str) or (isinstance(s, dict) and "from" in s)])
        relabel = relabel or _continue_known(store, m, url, ti, source, payload.get("session_id"))
        entry = store.entry_for(m, key, title_guess, when)
        fresh = not entry["publishes"]
        entry["agent"] = "claude-code"
        if url:
            entry["url"] = url
        d = store.item_dir(entry)
        d.mkdir(parents=True, exist_ok=True)
        copied, missing = [], []
        if ti.get("type_url"):
            entry["type_url"] = ti["type_url"]
        typed = bool(entry.get("type_url"))
        if typed and fresh:
            entry["layout"] = SERVED_LAYOUT  # nothing under data/ to merge, ever

        def take(src, rel):
            (copied if copy_file(src, d / rel) else missing).append(str(src))

        if ti.get("asset"):
            for p in ti.get("file_paths") or ([ti["file_path"]] if ti.get("file_path") else []):
                take(resolve(p, cwd), Path("assets") / Path(p).name)
        elif ti.get("file_path"):
            src = resolve(ti["file_path"], root if ti.get("root") else cwd)
            rel = os.path.relpath(src, root) if ti.get("root") else Path(src).name
            if str(rel).startswith(".."):
                missing.append(str(src))  # outside root: it has no published path inside the item
            elif typed:
                # served at its path relative to root, like the files map: one tree per artifact
                take(src, rel)
            elif Path(src).suffix.lower() in (".html", ".htm"):
                take(src, "index.html")
                entry["source_name"] = Path(src).name
            else:
                # e.g. a Design canvas: canvas.json is the entry; the viewer becomes index.html
                take(src, rel)
                entry["source_name"] = str(rel)
        files = ti.get("files")
        if isinstance(files, dict):
            for pub, spec in files.items():
                if spec is None:
                    continue
                if isinstance(spec, dict) and "artifact" in spec:
                    entry.setdefault("foreign_files", {})[pub] = spec
                    continue
                src = spec["from"] if isinstance(spec, dict) else spec
                take(resolve(src, root), pub)
        elif isinstance(files, list):
            for spec in files:
                take(resolve(spec["path"], root), spec["path"])

        title = ti.get("title") or html_title(d / "index.html") or entry.get("title") or title_guess
        if title:
            entry["title"] = title
        if ti.get("description"):
            entry["description"] = ti["description"]
        entry["project"] = project_root(cwd)
        if when >= entry.get("updated", ""):
            entry["updated"] = when
        entry["publishes"].append({
            "at": when, "session": payload.get("session_id"), "tool_use_id": payload.get("tool_use_id"),
            "source": ti.get("file_path"), "asset": bool(ti.get("asset")), "copied": len(copied), "missing": missing,
        })
        if not url:
            entry["url_unknown"] = True
        if copied and not ti.get("asset"):
            store.snapshot(d, entry, when, ti.get("label") or relabel, _provenance(store, payload))
        store.save(m)
    if missing or not url:
        return "partial: missing=%s url=%s" % (missing, url)
    return "ok"


SERVED_LAYOUT = 2


def merge_typed_data(store: Store, m: dict) -> bool:
    """Heal typed artifacts archived by 0.2.0 or earlier, whose file_path copies went to
    data/<path> while the files map went to <path> (issue #6). In the item and in every
    version folder, data/<path> moves to <path>; where both exist, the copy a later version
    changed wins. Only files a file_path brought are moved: whatever the files map put under
    data/ is really served there. Returns whether the manifest changed; each entry is
    handled once (layout: 2)."""
    changed = False
    for e in m["items"].values():
        if not e.get("type_url") or e.get("layout") == SERVED_LAYOUT:
            continue
        names = {Path(p["source"]).name for p in e.get("publishes", []) if p.get("source") and not p.get("asset")}
        item = store.item_dir(e)
        versions = e.get("versions") or []
        last = {}  # path -> last version number that changed it, up to the version at hand
        for v in versions:
            for c in v.get("changed", []):
                if not c.startswith("-"):
                    last[c] = v["n"]
            _merge_data_dir(item / v["dir"], dict(last), names)
        _merge_data_dir(item, last, names)
        # the history names files where they are now; the diffs that named them are recomputed
        gone = lambda v, c: c.startswith("data/") and Path(c).name in names and not (item / v["dir"] / c).exists()
        for v in versions:
            fixed = sorted({c[len("data/"):] if gone(v, c) else c for c in v.get("changed", [])})
            if fixed != sorted(v.get("changed", [])):
                v["changed"] = fixed
                v.pop("diff", None)
                e.pop("diff_first_last", None)
        e["layout"] = SERVED_LAYOUT
        changed = True
    return changed


def _merge_data_dir(root: Path, last: dict, names: set) -> None:
    """Move data/<path> to <path> under root for the files named in names."""
    data = root / "data"
    if not data.is_dir():
        return
    done = False
    for f in sorted(p for p in data.rglob("*") if p.is_file() and p.name in names):
        rel = f.relative_to(data)
        dst = root / rel
        # the files map wins a tie, as on the host
        if not dst.exists() or last.get("data/%s" % rel, 0) > last.get(str(rel), 0):
            dst.parent.mkdir(parents=True, exist_ok=True)
            f.replace(dst)
        else:
            f.unlink()
        done = True
    for d in sorted((p for p in data.rglob("*") if p.is_dir()), reverse=True) + [data]:
        if not any(d.iterdir()):
            d.rmdir()
    if done:
        for c in (root / "project" / "canvas.json", root / "canvas.json"):
            if c.exists():
                os.utime(c)  # newer than the viewer and thumbnail, so both are rebuilt


def cmd_publish(store: Store, payload: dict) -> None:
    store.log_payload("publish", payload)
    if payload.get("tool_name") != "Artifact":
        return
    try:
        result = handle_artifact(store, payload)
    except Exception:
        store.error("publish")
        _alarm(store, "publish", _t(store, "artikeep: копия не сохранена, см. %s/errors.log", "artikeep: copy not saved, see %s/errors.log") % store.log)
        return
    if result is None:
        return
    store.kick()
    if result.startswith("partial"):
        _alarm(store, "partial", _t(store, "artikeep: сохранено не всё (%s)", "artikeep: not everything was saved (%s)") % result)


# ---------------------------------------------------------------- Claude Docs


def doc_id_of(ti: dict, resp: str):
    c = ti.get("container") or {}
    if c.get("kind") == "project" and c.get("id"):
        return c["id"]
    ref = ti.get("ref") or {}
    if ref.get("object") == "project" and ref.get("id"):
        return ref["id"]
    m = re.search(r"claude\.ai/(?:code/)?artifact/(?:[^/\s\"]*-)?(%s)" % UUID_RE.pattern, resp)
    if m:
        return m.group(1)
    m = re.search(r'"project"\s*:\s*\{[^}]*"id"\s*:\s*"(%s)"' % UUID_RE.pattern, resp)
    return m.group(1) if m else None


def decode_export(resp_obj, resp: str):
    """The export tool returns the tab inline as base64; find and decode it."""
    import base64

    cands = []

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if isinstance(v, str) and (k.lower() in ("base64", "bytes_b64", "b64")
                                           or (k.lower() in ("data", "content", "bytes", "file") and len(v) > 16)):
                    cands.append(v)
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
        elif isinstance(o, str) and o.lstrip().startswith("{"):
            try:
                walk(json.loads(o))
            except Exception:
                pass

    walk(resp_obj)
    cands += sorted(re.findall(r"[A-Za-z0-9+/=\r\n]{200,}", resp), key=len, reverse=True)[:3]
    for c in cands:
        s = re.sub(r"\s+", "", c.split(",", 1)[1] if c.startswith("data:") else c)
        try:
            data = base64.b64decode(s, validate=True)
        except Exception:
            continue
        if data:
            return data
    return None


def _docs_state_path(store: Store) -> Path:
    return store.log / "docs_state.json"


def _load_docs_state(store: Store) -> dict:
    try:
        return json.loads(_docs_state_path(store).read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_docs_state(store: Store, st: dict) -> None:
    p = _docs_state_path(store)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def cmd_docs(store: Store, payload: dict) -> None:
    name = payload.get("tool_name") or ""
    if "Claude_Docs__" not in name:
        return
    is_write = name.endswith(DOC_WRITE_TOOLS)
    is_export = name.endswith("__export")
    if not (is_write or is_export):
        return
    ti = payload.get("tool_input") or {}
    resp_obj = payload.get("tool_response")
    resp = text_blob(resp_obj)
    doc = doc_id_of(ti, resp)
    if not doc:
        store.log_payload("docs-unknown", payload)
        return
    url = "https://claude.ai/code/artifact/" + doc
    now = now_iso()
    with store.lock("manifest"):
        m = store.load()
        # A doc made from the Docs artifact type may already be filed under its short artifact url.
        key = next((k for k, e in m["items"].items() if doc in k or doc in " ".join(e.get("aliases", []))), url)
        create = (ti.get("container") or {}).get("create") or {}
        title = create.get("name")
        entry = store.entry_for(m, key, title or ("doc " + doc[:8]))
        entry.setdefault("url", url)
        entry["kind"] = "claude-doc"
        entry["agent"] = "claude-code"
        entry.setdefault("project", project_root(payload.get("cwd") or os.getcwd()))
        if title:
            entry["title"] = title
        d = store.item_dir(entry)
        d.mkdir(parents=True, exist_ok=True)
        rec = {"at": now, "session": payload.get("session_id"), "tool": name.split("__")[-1], "input": ti, "response": resp[:20000]}
        with open(d / "docs-ops.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        saved = None
        if is_export:
            data = decode_export(resp_obj, resp)
            fmt = ti.get("format") or "markdown"
            if data:
                saved = "doc-%s.%s" % (re.sub(r"[^\w-]", "_", ti.get("file") or "tab"), EXPORT_EXT.get(fmt, fmt))
                (d / saved).write_bytes(with_charset(data) if fmt == "html" else data)
                entry["exported"] = now
                store.snapshot(d, entry, now, None, _provenance(store, payload))
            else:
                store.log_payload("docs-export-undecoded", payload)
        entry["updated"] = now
        store.save(m)
    with store.lock("docs"):
        st = _load_docs_state(store)
        s = st.setdefault(doc, {"tabs": []})
        s["title"] = entry.get("title")
        tabs = set(s.get("tabs", []))
        tabs |= set(re.findall(r'"f\d*"\s*:\s*"([0-9a-f]{8}-[0-9a-f]{4})"', resp))
        for t in re.findall(r'"files"\s*:\s*\[(.*?)\]', resp, re.S):
            tabs |= set(re.findall(r'"id"\s*:\s*"([0-9a-f]{8}-[0-9a-f]{4})"', t))
        if ti.get("file"):
            tabs.add(ti["file"])
        s["tabs"] = sorted(tabs)
        tick = time.time()
        if is_write:
            s["last_write"] = tick
            s["session"] = payload.get("session_id")
        if is_export and saved:
            s.setdefault("exported_tabs", {})[ti.get("file") or "tab"] = now
            s["last_export"] = tick
        _save_docs_state(store, st)
    store.kick()
    if is_export and not saved:
        _alarm(store, "docs", _t(store, "artikeep: экспорт документа не удалось раскодировать, см. .hooklog/payloads.jsonl",
                                 "artikeep: could not decode the document export, see .hooklog/payloads.jsonl"))


def docs_reminder(store: Store, payload: dict):
    """Block the stop once per edit series if a doc changed after its last export."""
    sess = payload.get("session_id")
    with store.lock("docs"):
        st = _load_docs_state(store)
        due = []
        for doc, s in st.items():
            if s.get("session") != sess or not s.get("last_write"):
                continue
            if s.get("last_export", 0) >= s["last_write"] or s.get("reminded_for") == s["last_write"]:
                continue
            s["reminded_for"] = s["last_write"]
            due.append((doc, s))
        if due:
            _save_docs_state(store, st)
    if not due:
        return None
    ru = config.lang(store.settings) == "ru"
    lines = []
    for doc, s in due:
        tabs = ", ".join(s.get("tabs") or []) or ("id вкладок возьми из read документа" if ru else "take tab ids from a read of the doc")
        lines.append(("«%s» (doc %s; вкладки: %s)" if ru else "\"%s\" (doc %s; tabs: %s)") % (s.get("title") or doc, doc, tabs))
    if ru:
        return ("artikeep: документы Claude Docs правились после последнего экспорта — " + "; ".join(lines)
                + '. Экспортируй каждую вкладку: mcp__claude_ai_Claude_Docs__export с container {"kind":"project","id":"<doc>"}, '
                'file = id вкладки, format = "markdown" — hook сохранит копию в %s. '
                "Если экспорт недоступен, скажи об этом пользователю одной строкой и заканчивай." % store.root)
    return ("artikeep: Claude Docs documents changed after their last export — " + "; ".join(lines)
            + '. Export every tab: mcp__claude_ai_Claude_Docs__export with container {"kind":"project","id":"<doc>"}, '
            'file = the tab id, format = "markdown"; the hook keeps a copy in %s. '
            "If export is unavailable, tell the user in one line and finish." % store.root)


# ---------------------------------------------------------------- drafts


def scratchpads(session_id):
    if not session_id:
        return []
    return [p for p in TMP_ROOT.glob("claude-*/*/%s/scratchpad" % session_id) if p.is_dir()]


def mirror_drafts(store: Store, session_id, cwd=None) -> int:
    changed = 0
    droot = store.root / "drafts"
    for sp in scratchpads(session_id):
        html_dirs = set()
        for dirpath, dirnames, filenames in os.walk(sp):
            depth = len(Path(dirpath).relative_to(sp).parts)
            dirnames[:] = [] if depth >= DRAFT_MAX_DEPTH else [
                x for x in dirnames if x not in DRAFT_SKIP_DIRS and not x.endswith((".xcarchive", ".app"))]
            if any(f.endswith((".html", ".htm")) for f in filenames):
                html_dirs.add(Path(dirpath))
        if not html_dirs:
            continue
        existing = list(droot.glob("*-%s" % session_id[:8])) if droot.exists() else []
        stamp = dt.datetime.fromtimestamp(sp.stat().st_mtime).date().isoformat()
        dest_root = existing[0] if existing else droot / ("%s-%s" % (stamp, session_id[:8]))
        meta = dest_root / "_meta.json"
        if not meta.exists():
            dest_root.mkdir(parents=True, exist_ok=True)
            meta.write_text(json.dumps({"session": session_id, "agent": "claude-code", "project": project_root(cwd)},
                                       ensure_ascii=False), encoding="utf-8")
        for hd in html_dirs:
            for f in hd.iterdir():
                if not f.is_file() or f.suffix.lower() not in DRAFT_EXT or f.stat().st_size > DRAFT_MAX_BYTES:
                    continue
                dst = dest_root / f.relative_to(sp)
                if dst.exists() and dst.stat().st_mtime >= f.stat().st_mtime:
                    continue
                copy_file(f, dst)
                changed += 1
    return changed


def cmd_stop(store: Store, payload: dict) -> None:
    try:
        if mirror_drafts(store, payload.get("session_id"), payload.get("cwd")):
            store.kick()
    except Exception:
        store.error("drafts")
    try:
        reason = docs_reminder(store, payload)
        if reason:
            print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
    except Exception:
        store.error("docs reminder")


# ---------------------------------------------------------------- self-check


def recent_publishes(store: Store, days: int) -> list:
    cutoff = time.time() - days * 86400
    found = []
    for f in TRANSCRIPTS.rglob("*.jsonl") if TRANSCRIPTS.exists() else []:
        try:
            if f.stat().st_mtime < cutoff:
                continue
            results, uses = {}, []
            with open(f, encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if '"Artifact"' not in line and "tool_result" not in line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    content = (rec.get("message") or {}).get("content")
                    if not isinstance(content, list):
                        continue
                    for c in content:
                        if not isinstance(c, dict):
                            continue
                        if c.get("type") == "tool_use" and c.get("name") == "Artifact":
                            uses.append((c, rec))
                        elif c.get("type") == "tool_result":
                            results[c.get("tool_use_id")] = c
            for c, rec in uses:
                inp = c.get("input") or {}
                if (inp.get("action") or "publish") != "publish":
                    continue
                r = results.get(c["id"])
                if r is None or r.get("is_error"):
                    continue
                if "refused" in json.dumps(r.get("content"), ensure_ascii=False)[:300].lower():
                    continue
                found.append({
                    "tool_use_id": c["id"], "tool_name": "Artifact", "tool_input": inp,
                    "tool_response": r.get("content"), "session_id": rec.get("sessionId") or f.stem,
                    "cwd": rec.get("cwd"), "timestamp": rec.get("timestamp"), "transcript_path": str(f),
                })
        except Exception:
            store.error("recent_publishes %s" % f)
    return found


def cmd_check(store: Store, payload: dict, days: int = 3) -> None:
    m = store.load()
    known = {p.get("tool_use_id") for e in m["items"].values() for p in e.get("publishes", [])}
    lost, backfilled = [], 0
    for p in recent_publishes(store, days):
        if p["tool_use_id"] in known:
            continue
        r = handle_artifact(store, p)
        if r and r.startswith("partial"):
            lost.append(p["tool_input"].get("file_path") or p["tool_use_id"])
        backfilled += 1
    store.kick()  # also pulls what other machines pushed
    if backfilled or lost:
        msg = _t(store, "artikeep: hook пропустил %d публикаций, дописаны задним числом.",
                 "artikeep: the hook missed %d publishes; archived them now.") % backfilled
        if lost:
            msg += _t(store, " Без исходника: %s.", " Source gone: %s.") % ", ".join(lost[:5])
        msg += _t(store, " Проверьте, что hook artikeep подключён (artikeep doctor).",
                  " Check that the artikeep hook is installed (artikeep doctor).")
        _alarm(store, "missed", msg)


COMMANDS = {"publish": cmd_publish, "docs": cmd_docs, "stop": cmd_stop, "drafts": cmd_stop, "check": cmd_check}
