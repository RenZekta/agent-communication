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
