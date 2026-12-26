"""Last observed Codex capture per project. Local diagnostics only."""
from __future__ import annotations

import hashlib
import json
import shlex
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
        if previous.get("stamp", 0) > stamp:
            return  # a backfill of an older session
        if outcomes and previous.get("session") == sid and previous.get("files"):
            for src, status in previous["files"].items():
                if status == "saved" and outcomes.get(src) == "unchanged":
                    outcomes[src] = "saved"  # replay of a successful save in this session
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(session=sid, stamp=stamp, files=outcomes)), encoding="utf-8")
        tmp.replace(path)


def show(store, folder):
    project = project_arg(folder)
    report = _read(_path(store, project))
    if not report:
        print("No Codex summary for %s. Run a session with capture enabled." % project)
        return
    when = datetime.fromtimestamp(report["stamp"] / 1e9).isoformat(timespec="seconds")
    print("Codex %s  %s  %s" % (report["session"], when, project))
    files = report["files"]
    if files is None:
        print("Codex transcript unavailable. Capture could not be verified. Check artikeep doctor.")
        return
    if not files:
        print("No candidates observed. This does not confirm a save.")
    print("Only paths observed by the adapter are included.")
    counts = dict.fromkeys(("saved", "unchanged", "skipped", "failed"), 0)
    for status in files.values():
        counts[status.partition(":")[0]] += 1
    print(", ".join("%s %d" % pair for pair in counts.items()))
    for src, status in sorted(files.items()):
        if status in ("saved", "unchanged"):
            continue
        print("%s  %s" % (status, src))
        p = Path(src)
        if not p.is_file():
            print("  Locate or recreate the source before adding it.")
        elif status.endswith("archive path") or status.endswith("excluded folder"):
            print("  Review the exclusion and copy only the intended file outside this folder.")
        elif p.stat().st_size > ADD_LIMIT:
            print("  Reduce the file to 50 MiB or less before adding it.")
        else:
            print("  Review first. To keep manually: " + shlex.join(["artikeep", "add", "--project", project, str(p.resolve())]))
