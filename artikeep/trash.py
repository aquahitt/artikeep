"""Local trash. The atomic manifest replacement is the commit point for a move."""
import json
import re
import shutil
import uuid

from artikeep import collections, replay
from artikeep.store import ManifestError, _validate_manifest
from artikeep.util import now_iso


class Conflict(ValueError):
    pass


def _validate(record, token):
    try:
        if not re.fullmatch("[a-f0-9]{32}", token) or record["token"] != token or not isinstance(record["key"], str):
            raise Conflict("Invalid trash identity")
        _validate_manifest({"items": {record["key"]: record["entry"]}})
        for members in record["groups"].values():
            if not isinstance(members, list) or record["entry"]["dir"] not in members:
                raise Conflict("Invalid trash membership")
    except (ManifestError, KeyError, TypeError, AttributeError) as exc:
        raise Conflict("Invalid trash record") from exc
    return record


def _record(store, token):
    if not isinstance(token, str) or not re.fullmatch("[a-f0-9]{32}", token):
        raise KeyError("trash item")
    path = store.trash / (token + ".json")
    if not path.is_file():
        raise KeyError("trash item")
    return _validate(json.loads(path.read_text(encoding="utf-8")), token)


def _write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _move(src, dst):
    if dst.exists() or dst.is_symlink():
        raise Conflict("Destination already exists")
    if not src.is_dir() or src.is_symlink():
        raise Conflict("Source directory unavailable")
    dst.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dst)


def recover(store):
    """Called under both locks before another mutation, including after a crash."""
    pending = store.trash / "pending.json"
    if not pending.exists():
        return
    tx = json.loads(pending.read_text(encoding="utf-8"))
    rec = _validate(tx["record"], tx["record"]["token"])
    token, entry = rec["token"], rec["entry"]
    active = store.load()["items"].get(rec["key"])
    if active is not None and active != entry:
        raise Conflict("Catalog changed during trash operation")
    item, saved = store.item_dir(entry), store.trash / token
    src, dst = (saved, item) if active else (item, saved)
    if src.exists():
        _move(src, dst)
    if rec["has_files"] and not dst.is_dir():
        raise Conflict("Missing recovery directory")
    collections._save(store, tx["active" if active else "deleted"])
    metadata = store.trash / (token + ".json")
    if active:
        metadata.unlink(missing_ok=True)
    else:
        _write(metadata, rec)
    replay.update(store, entry, not active)
    pending.unlink()


def _change(store, m, record, active, deleted, removing):
    folder = store.item_dir(record["entry"])
    saved = store.trash / record["token"]
    pending = store.trash / "pending.json"
    _write(pending, dict(record=record, active=active, deleted=deleted))
    try:
        if record["has_files"]:
            src, dst = (folder, saved) if removing else (saved, folder)
            _move(src, dst)
        collections._save(store, deleted if removing else active)
        store.save(m)
    except Exception:
        recover(store)
        raise
    metadata = store.trash / (record["token"] + ".json")
    if removing:
        _write(metadata, record)
    else:
        metadata.unlink()
    replay.update(store, record["entry"], removing)
    pending.unlink()


def delete(store, folder):
    store.ensure()
    with store.lock("manifest"), store.lock("collections"):
        m = store.load()
        key, e = store.find(m, folder)
        colls = collections.load(store, strict=True)
        groups = {k: ids for k, ids in colls.items() if folder in ids}
        remaining = {k: [x for x in ids if x != folder] for k, ids in colls.items() if any(x != folder for x in ids)}
        token = uuid.uuid4().hex
        store.trash.mkdir(exist_ok=True)
        record = dict(token=token, key=key, entry=e, deleted=now_iso(), groups=groups,
                      has_files=store.item_dir(e).exists())
        del m["items"][key]
        _change(store, m, record, colls, remaining, True)
        return token


def restore(store, token):
    with store.lock("manifest"), store.lock("collections"):
        rec = _record(store, token)
        e, key = rec["entry"], rec["key"]
        folder = e["dir"]
        m = store.load()
        if (key in m["items"] or any(x["dir"] == folder for x in m["items"].values())
                or store.item_dir(e).exists() or store.item_dir(e).is_symlink()):
            raise Conflict("Source or folder in use")
        current = collections.load(store, strict=True)
        for name, ids in rec["groups"].items():
            if current.get(name, []) != [x for x in ids if x != folder]:
                raise Conflict("Collection changed")
        m["items"][key] = e
        _change(store, m, rec, {**current, **rec["groups"]}, current, False)
        return folder


def list_items(store):
    with store.lock("manifest"):
        rows = []
        for path in store.trash.glob("*.json"):
            rec = _record(store, path.stem)
            e = rec["entry"]
            size = sum(p.stat().st_size for p in (store.trash / path.stem).rglob("*")
                       if not p.is_symlink() and p.is_file())
            rows.append(dict(token=path.stem, title=e.get("title") or e["dir"], project=e.get("project"),
                             deleted=rec["deleted"], bytes=size))
        return sorted(rows, key=lambda x: x["deleted"], reverse=True)


def purge(store, token, confirmed):
    if confirmed is not True:
        raise ValueError("Permanent removal requires confirmation")
    with store.lock("manifest"):
        _record(store, token)
        folder = store.trash / token
        if folder.exists():
            shutil.rmtree(folder)
        (store.trash / (token + ".json")).unlink()
