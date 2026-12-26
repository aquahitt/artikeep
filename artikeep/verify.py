"""Local source evidence. Never upgrade a legacy snapshot from its current contents."""
from __future__ import annotations

import hashlib


def inventory(files):
    return {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for name, data in files.items()}


def revision(entry, n):
    versions = entry.get("versions", [])
    if type(n) is not int or not 1 <= n <= len(versions):
        raise ValueError("versions are numbered 1..%d" % len(versions))
    return versions[n - 1]


def legacy_paths(entry, n):
    paths = set()
    for v in entry["versions"][:n]:
        if "sources" in v:
            paths = set(v["sources"])
        elif "legacy_paths" in v:
            paths = set(v["legacy_paths"])
        elif "changed" not in v:
            paths.clear()
        else:
            for change in v["changed"]:
                if change.startswith("-"):
                    paths.discard(change[1:])
                else:
                    paths.add(change)
    return sorted(paths)


def differences(before, after):
    return {"missing": sorted(before.keys() - after.keys()),
            "added": sorted(after.keys() - before.keys()),
            "changed": sorted(k for k in before.keys() & after.keys() if before[k] != after[k])}


def read_sources(store, root):
    # Never follow a redirected item or snapshot into another project.
    current = store.items
    for part in root.relative_to(store.items).parts:
        current = current / part
        if current.is_symlink():
            raise OSError("Linked archive folder")
    return store.version_files(root)


def inspect_snapshot(store, entry, n):
    v = revision(entry, n)
    expected = v.get("sources")
    limits = ["local_sources_only"]
    try:
        files = read_sources(store, store.item_dir(entry) / v["dir"])
    except FileNotFoundError:
        files = {}
        limits.append("snapshot_missing")
    except OSError:
        files = {}
        limits.append("unreadable")
    if expected is None:
        limits.append("no_original_checksums")
        diff = {"missing": sorted(set(legacy_paths(entry, n)) - files.keys()), "added": [], "changed": []}
    else:
        diff = differences(expected, inventory(files))
    if "unreadable" in limits:
        diff["missing"] = []  # unreadable does not establish absence
    status = "unknown" if expected is None else "verified"
    if not files or any(diff.values()):
        status = "problem"
    return {"id": entry["dir"], "version": n, "status": status,
            "scope": "paths" if expected is None else "paths_size_sha256",
            "available": sorted(files), "limitations": limits, **diff}, files


def verify(store, entry, n):
    report, files = inspect_snapshot(store, entry, n)
    latest = entry["versions"][-1]
    item = store.item_dir(entry)
    working = {"compared_to": latest["n"]}
    try:
        saved = files if n == latest["n"] else read_sources(store, item / latest["dir"])
        if not saved:
            working["unavailable"] = True
        else:
            working.update(differences(saved, read_sources(store, item)))
    except OSError:
        working["unavailable"] = True
    return dict(report, working=working)


def describe(report):
    lines = ["%s v%d: %s (%s)" % (report["id"], report["version"], report["status"], report["scope"])]
    for key in ("missing", "changed", "added", "available", "limitations"):
        if report[key]:
            lines.append("%s: %s" % (key, ", ".join(report[key])))
    if "working" in report:
        w = report["working"]
        lines.append("Working files vs v%d:" % w["compared_to"])
        for k in ("missing", "changed", "added"):
            if w.get(k):
                lines.append("  %s: %s" % (k, ", ".join(w[k])))
        if w.get("unavailable"):
            lines.append("  comparison unavailable")
        elif not any(w[k] for k in ("missing", "changed", "added")):
            lines.append("  identical")
    return "\n".join(lines)


def selected(store, entry, n, *, partial=False):
    """Resolve only the requested snapshot, even for the newest revision."""
    v = revision(entry, n)
    report, files = inspect_snapshot(store, entry, n)
    if report["status"] == "problem":
        if not (partial and files and report["missing"] and not report["changed"] and not report["added"]):
            raise ValueError(describe(report))
    return store.item_dir(entry) / v["dir"], files, report
