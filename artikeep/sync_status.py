"""Evidence about one branch on origin. Local inspection never contacts a remote."""
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import time

from artikeep.util import now_iso

MAX_AGE = 86400
MESSAGES = {
    "local": "Local only. Configure origin to sync.",
    "dirty": "Uncommitted local changes. Finish saving and check again.",
    "outgoing": "Local commits await push. Check git_push and run artikeep rebuild when ready.",
    "held": "Push held for possible secrets. Review artikeep secrets.",
    "failed": "Sync failed. Check access and branch history before retrying.",
    "confirmed": "Remote copy confirmed at the time shown. Recheck for subsequent remote changes.",
    "unknown": "Remote copy unknown. Check access and branch history with artikeep doctor --check-remote.",
    "stale": "Confirmation older than 24 hours. Run artikeep doctor --check-remote.",
}


def _git(store, *args):
    return subprocess.run(["git", "--no-optional-locks", "-C", str(store.root), *args],
                          capture_output=True, text=True, errors="replace", timeout=12,
                          env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1"))


def _context(store):
    branch = _git(store, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip()
    remote = _git(store, "remote", "get-url", "--push", "--all", "origin").stdout.strip()
    head = _git(store, "rev-parse", "--verify", "HEAD").stdout.strip()
    target = hashlib.sha256((branch + "\0" + remote).encode()).hexdigest()
    return branch, remote, head, target


def _read(store, target):
    try:
        data = json.loads((store.log / "sync.json").read_text())
        if isinstance(data, dict) and data.get("target") == target:
            return data
    except (ValueError, OSError):
        pass
    return {}


def record(store, state, commit=None):
    try:
        branch, remote, head, target = _context(store)
        if not branch or not remote:
            return
        data = _read(store, target)
        data.update(target=target, state=state, head=commit or head)
        if state == "confirmed":
            data.update(confirmed=commit, at=now_iso())
        path = store.log / "sync.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(path)
    except (OSError, subprocess.SubprocessError):
        store.error("sync status")


def inspect(store, check_remote=False):
    result = {"state": "unknown", "checked_remote": False}
    if not (store.root / ".git").exists():
        return dict(result, state="local")
    try:
        branch, remote, head, target = _context(store)
        if not remote:
            return dict(result, state="local")
        if not branch or "\n" in remote:
            return result
        data = _read(store, target)
        confirmed = data.get("confirmed")
        age = None
        if isinstance(confirmed, str) and re.fullmatch(r"[0-9a-f]{40,64}", confirmed):
            stamp = dt.datetime.fromisoformat(data["at"])
            age = time.time() - stamp.timestamp()
            result.update(confirmed=confirmed, at=stamp.isoformat())
        status = _git(store, "status", "--porcelain", "--untracked-files=normal")
        if status.returncode:
            return result
        if status.stdout:
            return dict(result, state="dirty")
        if not head:
            return result
        if check_remote:
            result["checked_remote"] = True
            response = _git(store, "ls-remote", "--exit-code", "--refs", "--", remote, "refs/heads/" + branch)
            if response.returncode:
                return result
            tip = response.stdout.split()[0]
            if tip == head:
                return dict(result, state="confirmed", confirmed=head, at=now_iso())
        else:
            tip = _git(store, "rev-parse", "--verify", "refs/remotes/origin/" + branch).stdout.strip()
        if data.get("head") == head and data.get("state") in ("held", "failed"):
            return dict(result, state=data["state"])
        if tip and tip != head:
            if _git(store, "merge-base", "--is-ancestor", tip, head).returncode == 0:
                result["state"] = "outgoing"
        elif not check_remote and confirmed == head and age is not None and data.get("state") == "confirmed":
            result["state"] = "confirmed" if 0 <= age <= MAX_AGE else "stale"
    except (OSError, ValueError, TypeError, IndexError, KeyError, subprocess.SubprocessError):
        pass
    return result


def describe(result):
    text = MESSAGES[result["state"]]
    if result.get("confirmed"):
        text += " Last confirmed %s at %s." % (result["confirmed"], result["at"])
    return text
