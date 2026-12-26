"""The archive on disk: items, versions, manifest, locks, error log.

Layout (see FORMAT.md):
    manifest.json            one entry per item, keyed by origin (URL, file path, export id)
    items/<date>-<slug>/     the newest files of an item
        versions/NNN-<time>/ frozen copy of every distinct state
    drafts/                  unpublished pages mirrored from agent scratch folders
    index.html               the gallery
    .hooklog/                errors, payload log, locks (not committed)
    .cache/                  search index (not committed)
"""
from __future__ import annotations

from contextlib import contextmanager
import datetime as dt
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

from artikeep import config, provenance
from artikeep.verify import inventory, selected
from artikeep.util import now_iso, project_arg, slugify, title_of, write_bytes
from artikeep.viewers import CANVAS_MARKS, DOC_MARKS, REACT_MARKS

AGENTS = ("claude-code", "codex", "opencode", "claude-desktop", "chatgpt", "claude-ai", "import", "mcp")
GITIGNORE = ["/.trash/", ".hooklog/", ".cache/", "*.tmp", ".DS_Store"]
VERSION_SKIP_DIRS = {"versions", "_vendor", "server", ".cache"}
VERSION_SKIP_FILES = {"index.offline.html", "docs-ops.jsonl", "_thumb.jpg"}
RESTORE_MARK = ".artikeep-restore.json"
VIEWER_MARKS = CANVAS_MARKS + DOC_MARKS + REACT_MARKS


def web_links(key, entry):
    """Exact web links only. File paths and internal keys stay out of URL lookup."""
    values = [entry.get("url"), key, entry.get("origin"), *entry.get("former_urls", [])]
    return list(dict.fromkeys(v for v in values if isinstance(v, str) and v.lower().startswith(("https://", "http://"))))


class ManifestError(RuntimeError):
    """The catalog is unsafe to use. Never fall back to a fresh archive."""

    def __init__(self, reason):
        super().__init__("manifest.json: %s. Archive writes and sync paused. Preserve the archive, "
                         "restore a known-good manifest.json or correct its permissions, then run "
                         "artikeep doctor and retry the missed capture." % reason)


def _validate_manifest(m):
    if not isinstance(m, dict) or m.get("version", 1) != 1 or not isinstance(m.get("items"), dict):
        raise ManifestError("invalid catalog structure")
    folders = set()
    for entry in m["items"].values():
        name = entry.get("dir") if isinstance(entry, dict) else None
        if (not isinstance(name, str) or not name or "/" in name or name in (".", "..")
                or "\0" in name or name in folders):
            raise ManifestError("invalid or duplicate item folder")
        folders.add(name)
        for field, kind in (("publishes", dict), ("former_urls", str)):
            values = entry.get(field, [])
            if not isinstance(values, list) or not all(isinstance(x, kind) for x in values):
                raise ManifestError("invalid " + field)
        events = entry.get("capture_events", [])
        if not isinstance(events, list) or not all(
                isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) and len(x) == 64
                and all(c in "0123456789abcdef" for c in x) for x in pair) for pair in events):
            raise ManifestError("invalid capture events")
        versions = entry.get("versions", [])
        if not isinstance(versions, list):
            raise ManifestError("invalid version list")
        seen = set()
        for n, v in enumerate(versions, 1):
            path = v.get("dir") if isinstance(v, dict) else None
            if (not isinstance(path, str) or not path.startswith("versions/") or len(Path(path).parts) != 2
                    or path != str(Path(path)) or ".." in Path(path).parts or "\0" in path or path in seen or v.get("n") != n
                    or not isinstance(v.get("at"), str) or not isinstance(v.get("changed", []), list)
                    or not all(isinstance(x, str) for x in v.get("changed", []))):
                raise ManifestError("invalid version record")
            sources = v.get("sources", {})
            if not isinstance(sources, dict) or not all(
                    isinstance(x, dict) and type(x.get("size")) is int and isinstance(x.get("sha256"), str)
                    for x in sources.values()):
                raise ManifestError("invalid source inventory")
            if "main" in v and (not isinstance(v["main"], str) or v["main"] not in sources):
                raise ManifestError("invalid snapshot main file")
            legacy = v.get("legacy_paths", [])
            if not isinstance(legacy, list) or not all(isinstance(x, str) for x in legacy):
                raise ManifestError("invalid legacy paths")
            seen.add(path)


class RestoreIncomplete(ValueError):
    """A snapshot cannot be used as the current copy."""


class RestoreRollback(OSError):
    """Keep the staging area for manual recovery."""


class Lock:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(path, "w")

    def __enter__(self):
        fcntl.flock(self.f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *a):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


class Store:
    def __init__(self, root=None):
        self.root = Path(root) if root else config.home()
        self.manifest_path = self.root / "manifest.json"
        self.log = self.root / ".hooklog"
        self.cache = self.root / ".cache"
        self.items = self.root / "items"
        self.trash = self.root / ".trash"
        self.settings = config.settings(self.root)

    # ------------------------------------------------------------ housekeeping

    def ensure(self) -> "Store":
        self.load()
        self.root.mkdir(parents=True, exist_ok=True)
        self.log.mkdir(parents=True, exist_ok=True)
        if (self.trash / "pending.json").exists():
            with self.lock("manifest"):
                pass
        gi = self.root / ".gitignore"
        have = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
        missing = [x for x in GITIGNORE if x not in have]
        if missing:
            gi.write_text("\n".join(have + missing) + "\n", encoding="utf-8")
        return self

    @contextmanager
    def lock(self, name: str):
        with Lock(self.log / (name + ".lock")):
            if name == "manifest" and (self.trash / "pending.json").exists():
                from artikeep.trash import recover
                with self.lock("collections"):
                    recover(self)
            yield

    def error(self, where: str) -> None:
        try:
            self.log.mkdir(parents=True, exist_ok=True)
            with open(self.log / "errors.log", "a", encoding="utf-8") as f:
                f.write("--- %s %s\n%s\n" % (now_iso(), where, traceback.format_exc()))
        except Exception:
            pass

    def note(self, logname: str, msg: str) -> None:
        try:
            with open(self.log / logname, "a", encoding="utf-8") as f:
                f.write("%s %s\n" % (now_iso(), msg))
        except Exception:
            pass

    def log_payload(self, kind: str, payload) -> None:
        """Raw hook input, for debugging format changes of the host tools."""
        try:
            slim = json.loads(json.dumps(payload, default=str))
            ti = slim.get("tool_input") if isinstance(slim, dict) else None
            if isinstance(ti, dict) and isinstance(ti.get("content"), str) and len(ti["content"]) > 500:
                ti["content"] = ti["content"][:500] + "…"
            with open(self.log / "payloads.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"kind": kind, "at": now_iso(), "payload": slim}, ensure_ascii=False)[:200000] + "\n")
        except Exception:
            pass

    # ------------------------------------------------------------ manifest

    def load(self) -> dict:
        try:
            try:
                raw = self.manifest_path.read_text(encoding="utf-8")
            except FileNotFoundError:
                if self.manifest_path.is_symlink():
                    raise ManifestError("broken catalog link")
                try:
                    populated = any(p.is_dir() for p in self.items.iterdir())
                except FileNotFoundError:
                    populated = False
                if populated:
                    raise ManifestError("missing catalog with existing item folders")
                return {"version": 1, "items": {}}
            m = json.loads(raw)
            _validate_manifest(m)
            return m
        except (OSError, ValueError, ManifestError) as exc:
            # Keep the original in place. A damaged catalog is not a usable backup.
            self.error("load manifest")
            if isinstance(exc, ManifestError):
                raise
            raise ManifestError(str(exc)) from exc

    def save(self, m: dict) -> None:
        _validate_manifest(m)
        self.load()  # also guard direct writes and damage since the caller read the catalog
        tmp = self.manifest_path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(m, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
            tmp.replace(self.manifest_path)
        except OSError:
            tmp.unlink(missing_ok=True)
            raise

    def item_dir(self, entry: dict) -> Path:
        return self.items / entry["dir"]

    def entry_for(self, m: dict, key: str, title: str | None, when: str | None = None) -> dict:
        """The manifest entry for key, created with a fresh dated folder name if new."""
        entry = m["items"].get(key)
        if entry:
            return entry
        # Establish the catalog before creating the first item directory.
        if not m["items"] and not self.manifest_path.exists():
            self.save(m)
        when = when or now_iso()
        name = "%s-%s" % (when[:10], slugify(title or key.rsplit("/", 1)[-1]))
        taken = {e["dir"] for e in m["items"].values()}
        final, n = name, 2
        while final in taken or (self.items / final).exists():
            final, n = "%s-%d" % (name, n), n + 1
        entry = {"dir": final, "created": when, "publishes": []}
        m["items"][key] = entry
        return entry

    # ------------------------------------------------------------ versions

    @staticmethod
    def version_files(item: Path) -> dict:
        # Glob can silently omit inaccessible subdirectories, even in a nonempty snapshot.
        def fail(error):
            raise error

        out = {}
        for root, dirs, names in os.walk(item, onerror=fail):
            if Path(root) == item:
                dirs[:] = [name for name in dirs if name not in VERSION_SKIP_DIRS]
            for name in sorted(names):
                f = Path(root) / name
                rel = f.relative_to(item)
                if rel.parts[0] in VERSION_SKIP_DIRS or name in VERSION_SKIP_FILES:
                    continue
                if f.is_symlink() or not f.is_file():
                    raise OSError("Cannot read archive file: %s" % f)
                data = f.read_bytes()
                if name == "index.html":
                    head = data[:1200].decode("utf-8", errors="ignore")[:300]
                    if any(mark in head for mark in VIEWER_MARKS):
                        continue  # generated viewers are rebuilt per version
                out[str(rel)] = data
        return out

    def snapshot(self, item: Path, entry: dict, at: str, label: str | None = None,
                 prov: dict | None = None) -> str | None:
        """Freeze what the item holds now as the next version; skip if nothing changed.
        `prov` adds the request and session behind it (see provenance.py)."""
        files = self.version_files(item)
        if not files:
            return None
        versions = entry.setdefault("versions", [])
        before = {}
        if versions:
            prev = item / versions[-1]["dir"]
            before = self.version_files(prev) if prev.exists() else {}
            if before == files:
                return None
        return self._freeze(item, versions, files, before, at, label, prov, entry.get("main"))

    @staticmethod
    def _freeze(item, versions, files, before, at, label, prov, main):
        n = len(versions) + 1
        vdir = "versions/%03d-%s" % (n, at[:16].replace(":", "").replace("-", ""))
        for rel, data in files.items():
            dst = item / vdir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
        changed = sorted(k for k in files if before.get(k) != files[k]) + sorted("-" + k for k in before if k not in files)
        record = {"n": n, "at": at[:19], "label": label, "dir": vdir, "changed": changed,
                  "sources": inventory(files), **(prov or {})}
        if main in files:
            record["main"] = main
        versions.append(record)
        return vdir

    # ------------------------------------------------------------ generic save

    def save_item(self, key: str, files: dict, *, agent: str, title: str | None = None, main: str | None = None,
                  project: str | None = None, origin: str | None = None, url: str | None = None,
                  when: str | None = None, label: str | None = None, description: str | None = None,
                  session: str | None = None, replace: bool = True, extra: dict | None = None,
                  request: str | None = None, capture=None):
        """Store files {relative path: bytes} as the newest state of item `key`.

        Used by every source except the Claude Code Artifact hook, which keeps its own
        richer bookkeeping. Returns (entry, new version dir or None).
        """
        when = when or now_iso()
        with self.lock("manifest"):
            m = self.load()
            if capture is not None:
                from artikeep.replay import capture_key
                key, pair = capture_key(self, m["items"], key, project, origin, *capture)
                if key is None:
                    return None, None
                previous = m["items"].get(key)
                if previous and previous.get("sha256") == capture[1]:
                    if list(pair) not in previous.setdefault("capture_events", []):
                        previous["capture_events"].append(list(pair))
                        self.save(m)
                    return previous, None
            if not title and main and main in files:
                title = title_of(main, files[main])
            entry = self.entry_for(m, key, title, when)
            if capture is not None and list(pair) not in entry.setdefault("capture_events", []):
                entry["capture_events"].append(list(pair))
            item = self.item_dir(entry)
            if replace and item.exists():
                for f in item.iterdir():
                    if f.name in VERSION_SKIP_DIRS or f.name in VERSION_SKIP_FILES:
                        continue
                    shutil.rmtree(f) if f.is_dir() else f.unlink()
            for rel, data in files.items():
                write_bytes(item / rel, data)
            entry["agent"] = agent
            for k, v in (("title", title), ("main", main), ("project", project), ("origin", origin),
                         ("url", url), ("description", description)):
                if v:
                    entry[k] = v
            if extra:
                entry.update(extra)
            if when >= entry.get("updated", ""):
                entry["updated"] = when
            entry.setdefault("publishes", []).append({"at": when, "session": session, "source": origin, "copied": len(files)})
            vdir = self.snapshot(item, entry, when, label, provenance.for_version(self.settings, request, session))
            if vdir is None:
                entry["publishes"].pop()  # same content again: not a new publish
            self.save(m)
        return entry, vdir

    # ------------------------------------------------------------ edits from the gallery

    @staticmethod
    def find(m: dict, folder: str):
        for key, e in m["items"].items():
            if e["dir"] == folder:
                return key, e
        raise KeyError(folder)

    def edit(self, folder: str, title: str | None = None, description: str | None = None,
             project: str | None = None) -> dict:
        """Rename or describe an item; `project` moves it to another project folder ("" removes it)."""
        with self.lock("manifest"):
            m = self.load()
            _, e = self.find(m, folder)
            if title is not None and title.strip():
                e["title"] = title.strip()
            if description is not None:
                if description.strip():
                    e["description"] = description.strip()
                else:
                    e.pop("description", None)
            if project is not None:
                if project.strip():
                    e["project"] = project_arg(project.strip())
                else:
                    e.pop("project", None)
            self.save(m)
        return e

    MARKS = ("chosen", "rejected")

    def mark(self, folder: str, n: int, mark: str) -> None:
        """Mark version n as chosen or rejected ("" clears it). Several versions can be chosen."""
        if mark and mark not in self.MARKS:
            raise ValueError("mark is one of %s" % ", ".join(self.MARKS))
        with self.lock("manifest"):
            m = self.load()
            _, e = self.find(m, folder)
            v = next((v for v in e.get("versions") or [] if v["n"] == n), None)
            if not v:
                raise KeyError("version %s" % n)
            if mark:
                v["mark"] = mark
            else:
                v.pop("mark", None)
            self.save(m)

    def star(self, folder: str, on: bool) -> None:
        with self.lock("manifest"):
            m = self.load()
            _, e = self.find(m, folder)
            if on:
                e["star"] = True
            else:
                e.pop("star", None)
            self.save(m)

    def restore(self, folder: str, n: int) -> str | None:
        """Prepare both copies before replacing current files. Commit the manifest last."""
        with self.lock("manifest"):
            m = self.load()
            _, e = self.find(m, folder)
            versions = e.get("versions") or []
            item = self.item_dir(e)
            if not 1 <= n <= len(versions):
                raise KeyError("version %s" % n)
            try:
                _, files, _ = selected(self, e, n)
            except ValueError as exc:
                raise RestoreIncomplete(str(exc)) from exc
            try:
                if files == self.version_files(item):
                    return None
                previous = self.version_files(item / versions[-1]["dir"])
            except OSError as exc:
                raise RestoreIncomplete("Cannot read the files needed to restore this version.") from exc

            stage = Path(tempfile.mkdtemp(prefix="restore-", dir=self.log))
            moves = []
            preserve = False
            try:
                incoming, backup = stage / "current", stage / "previous"
                backup.mkdir()
                for rel, data in files.items():
                    dest = incoming / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(data)
                when = now_iso()
                main = versions[n - 1].get("main") or e.get("main")
                if main in files:
                    e["main"] = main
                vdir = self._freeze(stage, versions, files, previous, when, "restored v%d" % n, None, main)
                if (item / vdir).exists():
                    raise OSError("New version directory already exists")

                def move(src, dst):
                    src.replace(dst)
                    moves.append((dst, src))

                for f in list(item.iterdir()):
                    if f.name not in VERSION_SKIP_DIRS and f.name not in VERSION_SKIP_FILES:
                        move(f, backup / f.name)
                for f in list(incoming.iterdir()):
                    move(f, item / f.name)
                move(stage / vdir, item / vdir)
                e["updated"] = when
                self.save(m)
                return vdir
            except Exception:
                try:
                    for src, dst in reversed(moves):
                        src.replace(dst)
                except OSError as exc:
                    preserve = True
                    raise RestoreRollback("Rollback failed. Recovery files retained in %s" % stage) from exc
                raise
            finally:
                if not preserve:
                    shutil.rmtree(stage, ignore_errors=True)

    def restore_files(self, key: str, e: dict, n: int | None = None, dest=None, *, partial=False) -> dict:
        """Copy the files of version n (default the newest) into a folder an agent can publish from.

        The folder is `dest`, which must be new or empty, or a fresh folder in .cache/restore/. A marker file
        in it remembers the item, so publishing these files again continues the same item (the
        publish hook reads it). Returns what the caller needs to publish them."""
        versions = e.get("versions") or []
        item = self.item_dir(e)
        missing = []
        if partial and n is None:
            raise ValueError("--partial requires --version N")
        if versions or n is not None:
            n = versions[-1]["n"] if n is None else n
            _, files, report = selected(self, e, n, partial=partial)
            missing = report["missing"]
        else:
            n, files = 0, self.version_files(item)
        if not files:
            raise ValueError("item %s has no files to restore" % e["dir"])
        temporary = not dest
        if dest:
            dest = Path(dest).expanduser().resolve()
            if dest == self.items.resolve() or self.items.resolve() in dest.parents:
                raise ValueError("choose a destination outside the archived items")
            if missing and dest.exists():
                raise ValueError("partial copies require a new folder")
            if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
                raise ValueError("%s exists and is not empty: name a new folder" % dest)
        else:
            root = self.cache / "restore"
            root.mkdir(parents=True, exist_ok=True)
            dest = Path(tempfile.mkdtemp(prefix="%s-v%d-" % (e["dir"], n), dir=root))
        for rel, data in files.items():
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        marker = {"key": key, "dir": e["dir"], "version": n}
        if missing:
            marker["missing"] = missing
        (dest / RESTORE_MARK).write_text(json.dumps(marker), encoding="utf-8")
        main = versions[n - 1].get("main") if versions else None
        out = {"id": e["dir"], "title": e.get("title"), "version": n, "folder": str(dest),
               "files": sorted(files), "main": main or e.get("main") or "index.html"}
        if missing:
            out["missing"] = missing
            out["publish"] = "Partial copy. Missing: " + ", ".join(missing)
            return out
        names = sorted(files)
        if e.get("type_url"):
            entry = next((f for f in names if f.endswith("canvas.json")), names[0])
            out["type_url"] = e["type_url"]
            out["publish"] = ("Create a new artifact from type_url, then publish with the Artifact tool: root=%s, file_path=%s, "
                              "files = every other file of `files`, each mapped to its own relative path." % (dest, dest / entry))
        else:
            page = "index.html" if "index.html" in files else (out["main"] if out["main"] in files else names[0])
            out["publish"] = "Publish with the Artifact tool: file_path=%s (the page's own files sit beside it)." % (dest / page)
        out["publish"] += " It becomes a new artifact under the current account, and artikeep adds it as a new version of this item."
        if temporary:
            out["publish"] += " This copy is in a temporary cache directory. Keep lasting edits elsewhere."
        if e.get("url"):
            out["was_published_at"] = e["url"]
        return out

    def delete(self, folder: str) -> str:
        """Move an item to local trash and return its independent recovery token."""
        from artikeep import trash
        return trash.delete(self, folder)

    # ------------------------------------------------------------ background work

    def kick(self) -> None:
        """Start the background pass (viewers, gallery, index, git) detached from the hook."""
        try:
            pkg_parent = str(Path(__file__).resolve().parent.parent)
            env = dict(os.environ, ARTIKEEP_HOME=str(self.root))
            env["PYTHONPATH"] = pkg_parent + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            subprocess.Popen(
                [sys.executable, "-m", "artikeep", "worker"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=open(self.log / "worker.log", "a"), start_new_session=True, env=env,
            )
        except Exception:
            self.error("kick worker")


def agent_of(entry: dict) -> str:
    """Entries written before agents were recorded all came from Claude Code."""
    return entry.get("agent") or "claude-code"


def date_of(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).date().isoformat()
