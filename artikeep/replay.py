"""Codex replay decisions, serialized with deletion by the manifest lock."""
import hashlib
import json
from pathlib import Path


def fingerprint(*values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def scope(project, src):
    return fingerprint("codex", project, str(Path(src).expanduser().resolve()))


def capture_key(store, items, key, project, origin, sid, digest):
    group = scope(project, origin)
    event = fingerprint(sid, digest)
    if (store.trash / "replay" / group / event).exists():
        return None, None
    alternate = key + ":" + group
    if alternate in items or (key in items and items[key].get("project") != project):
        key = alternate
    return key, (group, event)


def update(store, entry, deleted):
    events = entry.get("capture_events", [])
    if not events and entry.get("agent") == "codex" and entry.get("origin") and entry.get("sha256"):
        # Before 0.10 only the latest digest and publish session were recorded.
        last = (entry.get("publishes") or [{}])[-1]
        events = [[scope(entry.get("project"), entry["origin"]), fingerprint(last.get("session"), entry["sha256"])]]
    for group, event in events:
        marker = store.trash / "replay" / group / event
        if deleted:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
        else:
            marker.unlink(missing_ok=True)


def resume(store, project, src):
    with store.lock("manifest"):
        folder = store.trash / "replay" / scope(project, src)
        for marker in folder.glob("*"):
            marker.unlink()
