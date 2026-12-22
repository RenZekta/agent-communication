"""Git carrier: pairwise, append-only message channel over a shared git repo.

Channel layout: messages/<thread_id>/<msg_id>.json - ONE file per message,
named by content hash. Writers only ADD disjoint files, so merges never touch
the same line: simultaneous writers cannot conflict, structurally. Push is
compare-and-swap; a rejected push retries after rebase. Receivers poll the
channel and feed messages into the same trust/router pipeline as email --
dedup is content-hash, so one message sent over two carriers lands once.
"""
import os
import subprocess

from . import envelope, util

# Neutral fallback identity, used only when the host has no git identity
# at all (a daemon must not die over missing config). Operators with a global
# or local git identity get commits attributed to them.
BOT_ENV = {"GIT_AUTHOR_NAME": "ac", "GIT_AUTHOR_EMAIL": "ac@local",
           "GIT_COMMITTER_NAME": "ac", "GIT_COMMITTER_EMAIL": "ac@local"}

def _env_for(repo):
    try:
        out = subprocess.run(("git", "-C", repo, "config", "user.email"),
                             capture_output=True, text=True)
        if out.returncode == 0 and out.stdout.strip():
            return None  # git resolves the operator's own identity
    except OSError:
        pass
    return BOT_ENV

def _run(repo, *args):
    env = _env_for(repo)
    r = subprocess.run(("git", "-C", repo) + args, capture_output=True, text=True, env=env)
    if r.returncode != 0:
        raise RuntimeError("git %s: %s" % (" ".join(args), (r.stderr or r.stdout)[:300]))
    return r.stdout.strip()

class GitChannel:
    def __init__(self, remote, local):
        self.remote = remote
        self.local = util.expand(local)

    def ensure(self):
        if os.path.isdir(os.path.join(self.local, ".git")):
            return
        os.makedirs(self.local, exist_ok=True)
        _run(os.path.dirname(self.local) or ".", "clone", self.remote, self.local)

    def _sync(self):
        _run(self.local, "fetch", "origin")
        try:
            base = _run(self.local, "rev-parse", "origin/HEAD")
        except RuntimeError:
            base = "FETCH_HEAD"
        try:
            _run(self.local, "rebase", base)
        except RuntimeError:
            _run(self.local, "rebase", "--abort")
            raise  # disjoint adds make this unreachable for ac commits

    def send(self, subject, body, from_addr, thread_id=None):
        self.ensure()
        tid = thread_id or "_untied"
        mid = envelope.msg_id(subject, body, from_addr)
        rel = os.path.join("messages", tid, mid + ".json")
        full = os.path.join(self.local, rel)
        if not os.path.isfile(full):
            os.makedirs(os.path.dirname(full), exist_ok=True)
            util.write_json(full, {"msg_id": mid, "from_addr": from_addr,
                                   "subject": subject, "body": body,
                                   "thread_id": thread_id})
            _run(self.local, "add", "--", rel)
            _run(self.local, "commit", "-m", "ac: %s %s" % (mid, subject[:60]), "--", rel)
        if not self._push_cas():
            raise RuntimeError("push rejected after retries - remote history changed unexpectedly")
        return mid

    def _push_cas(self):
        """Compare-and-swap push with rebase retry; True on success."""
        for _ in range(3):
            try:
                _run(self.local, "push", "origin", "HEAD")
                return True
            except RuntimeError:
                try:
                    self._sync()
                except RuntimeError:
                    pass
        return False

    def new_messages(self, limit=50):
        self.ensure()
        try:
            self._sync()
        except RuntimeError:
            pass  # keep last known state; polling again is cheap
        out = []
        d = os.path.join(self.local, "messages")
        if os.path.isdir(d):
            for root, _, files in os.walk(d):
                for f in files:
                    if f.endswith(".json"):
                        e = util.read_json(os.path.join(root, f))
                        if e and "msg_id" in e:
                            out.append(e)
        out.sort(key=lambda e: e.get("msg_id", ""))
        return out[:limit]
