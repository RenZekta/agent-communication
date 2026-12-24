"""Thread binding table: thread_id -> session key, learned at send time."""
import datetime, os
from . import util

def _path():
    return os.path.join(util.state_dir(), "threads.json")

def bind(thread_id, key):
    if not thread_id or not key:
        return
    t = util.read_json(_path(), {}) or {}
    t[thread_id] = {"key": key,
                    "bound_at": datetime.datetime.now().isoformat(timespec="seconds")}
    util.write_json(_path(), t)

def lookup(thread_id):
    if not thread_id:
        return None
    rec = (util.read_json(_path(), {}) or {}).get(thread_id)
    return rec["key"] if rec else None

def add_participant(thread_id, addr):
    """Track who has spoken on a bound thread; replies fan to this set.

    Silently ignores threads that are not bound - participants only make
    sense once a thread has an owner on our side.
    """
    if not thread_id or not addr:
        return
    t = util.read_json(_path(), {}) or {}
    rec = t.get(thread_id)
    if not rec:
        return
    p = rec.setdefault("participants", [])
    if addr not in p:
        p.append(addr)
        util.write_json(_path(), t)

def participants(thread_id):
    if not thread_id:
        return []
    rec = (util.read_json(_path(), {}) or {}).get(thread_id) or {}
    return list(rec.get("participants", []))

def all_binds():
    return util.read_json(_path(), {}) or {}

def prune(days=60):
    t = all_binds()
    removed = []
    now = datetime.datetime.now()
    for tid, rec in list(t.items()):
        try:
            age = (now - datetime.datetime.fromisoformat(rec["bound_at"])).days
        except Exception:
            age = days
        if age >= days:
            removed.append(tid)
            del t[tid]
    util.write_json(_path(), t)
    return removed

def unbind(key):
    """Drop every thread bound to a key whose session is gone."""
    t = all_binds()
    removed = [tid for tid, rec in t.items() if rec.get("key") == key]
    for tid in removed:
        del t[tid]
    if removed:
        util.write_json(_path(), t)
    return removed
