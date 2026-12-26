"""Last observed Codex capture per project. Local diagnostics only."""
from __future__ import annotations

import hashlib
import json
import shlex
import time
from datetime import datetime
from pathlib import Path

from artikeep.importers.files import MAX_BYTES as ADD_LIMIT
from artikeep.util import project_arg


def _path(store, project):
    return store.cache / "codex-summary" / (hashlib.sha256(project.encode()).hexdigest() + ".json")


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def record(store, project, sid, stamp, outcomes):
    if not project:
        return
    path = _path(store, project)
    with store.lock("codex-summary"):
        previous = _read(path)
        if (not isinstance(previous, dict) or not isinstance(previous.get("stamp"), int)
                or previous.get("project_id", path.stem) != path.stem):
            previous = {}
        if previous.get("stamp", 0) > stamp:
            return  # a backfill of an older session
        if outcomes and previous.get("session") == sid and isinstance(previous.get("files"), dict):
            for src, status in previous["files"].items():
                if status == "saved" and outcomes.get(src) == "unchanged":
                    outcomes[src] = "saved"  # replay of a successful save in this session
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(project_id=path.stem, session=sid, stamp=stamp, files=outcomes)), encoding="utf-8")
        tmp.replace(path)


REASONS = {
    "skipped: deleted capture": "deleted",
    "skipped: excluded folder": "folder",
    "skipped: excluded extension": "extension",
    "skipped: archive path": "archive",
    "skipped: tracked by git": "tracked",
    "skipped: over 20 MiB": "large",
    "skipped: missing source": "missing",
    "skipped: empty file": "empty",
    "failed: archive write failed": "write",
    "failed: source read failed": "read",
}


def guidance(project, src, reason):
    p = Path(src)
    if reason == "deleted":
        return "resume", shlex.join(["artikeep", "codex-resume", "--project", project, src])
    if reason in ("archive", "folder"):
        return "review", ""
    try:
        if not p.is_absolute() or not p.is_file():
            return "locate", ""
        if p.stat().st_size > ADD_LIMIT:
            return "reduce", ""
    except OSError:
        return "locate", ""
    return "add", shlex.join(["artikeep", "add", "--project", project, str(p)])


def report(store, project):
    """Read just this project's local evidence, with no capture or notification."""
    path = _path(store, project)
    result = {"project": project, "state": "broken"}
    try:
        if path.is_symlink():
            return result
        data = json.loads(path.read_text(encoding="utf-8"))
        stamp, sid, files = data["stamp"], data["session"], data["files"]
        if (data.get("project_id", path.stem) != path.stem or not isinstance(sid, str)
                or type(stamp) is not int or (files is not None and not isinstance(files, dict))):
            return result
        when = datetime.fromtimestamp(stamp / 1e9).astimezone().isoformat(timespec="seconds")
        counts = dict.fromkeys(("saved", "unchanged", "skipped", "failed"), 0)
        problems = []
        for src, status in sorted((files or {}).items()):
            if status not in ("saved", "unchanged"):
                reason = REASONS[status]
                action, command = guidance(project, src, reason)
                problems.append(dict(path=src, status=status, reason=reason, action=action, command=command))
            counts[status.partition(":")[0]] += 1
    except FileNotFoundError:
        return dict(result, state="none")
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return result
    state = "unavailable" if files is None else "empty" if not files else "saved" if counts["saved"] else "observed"
    return dict(result, state=state, session=sid, when=when, stale=not 0 <= time.time() - stamp / 1e9 <= 86400,
                counts=counts, problems=problems)


def show(store, folder):
    project = project_arg(folder)
    data = report(store, project)
    if data["state"] == "none":
        print("No Codex summary for %s. Run a session with capture enabled." % project)
        return
    if data["state"] == "broken":
        print("Unreadable Codex summary. Check artikeep doctor.")
        return
    print("Codex %s  %s  %s" % (data["session"], data["when"], project))
    if data["stale"]:
        print("Stale summary. Check the session time.")
    if data["state"] == "unavailable":
        print("Codex transcript unavailable. Capture could not be verified. Check artikeep doctor.")
        return
    if data["state"] == "empty":
        print("No candidates observed. This does not confirm a save.")
    print("Only paths observed by the adapter are included.")
    print(", ".join("%s %d" % pair for pair in data["counts"].items()))
    hints = {"resume": "To resume: ", "review": "Review the exclusion and copy only the intended file outside this folder.",
             "reduce": "Reduce the file to 50 MiB or less before adding it.",
             "locate": "Locate or recreate the source before adding it.", "add": "Review first. To keep manually: "}
    for problem in data["problems"]:
        print("%s  %s" % (problem["status"], problem["path"]))
        print("  " + hints[problem["action"]] + problem["command"])
