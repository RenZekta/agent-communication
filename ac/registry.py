"""Session registry: one JSON file per session.

A key is a session's address: infra-minted (random fallback) or operator-assigned,
never self-chosen by agents. label is mutable self-description; members are
group membership; share_with is automatic CC (mail to this session is mirrored
to those addresses)."""
import datetime, json, os, re
from . import util

def _dir():
    d = os.path.join(util.state_dir(), "sessions")
    os.makedirs(d, exist_ok=True)
    return d

def _p(key):
    return os.path.join(_dir(), key + ".json")

def valid_key(key):
    return re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", key or "") is not None

def label(key, text, watch=None, notes=None, share_with=None, wake=None, members=None,
          subscriptions=None, owner=None, model=None):
    if not valid_key(key):
        raise ValueError("bad session key: %r" % key)
    e = util.read_json(_p(key), {}) or {}
    e.update({"key": key,
              "updated": datetime.datetime.now().isoformat(timespec="seconds"),
              "label": text})
    if wake: e["wake"] = wake
    if watch is not None: e["watching_for"] = watch
    if notes is not None: e["notes"] = notes
    if subscriptions is not None: e["subscriptions"] = subscriptions
    # owner marks a subsession: a private session its owning lead alone can see
    # and reach. model is metadata the owning harness acts on; the router never
    # runs a model itself.
    if owner is not None: e["owner"] = owner
    if model is not None: e["model"] = model
    if members is not None:
        # a group fans out: traffic routed to this key is delivered to every
        # member (local key or key@node), recursively, cycles tolerated
        e["members"] = [m.strip() for m in members if m and m.strip() and m.strip() != key]
    if share_with:
        sw = list(e.get("share_with", []))
        for s in share_with:
            if s.lower() not in [x.lower() for x in sw]:
                sw.append(s)
        e["share_with"] = sw
    util.write_json(_p(key), e)
    return e

def get(key):
    return util.read_json(_p(key)) if key and valid_key(key) else None

def all():
    out = []
    for f in sorted(os.listdir(_dir())):
        if f.endswith(".json"):
            e = util.read_json(os.path.join(_dir(), f))
            if e and "key" in e:
                out.append(e)
    return out


def find(since_days=None, match=None, key=None, cap=40):
    import time
    rows = []
    now = time.time()
    for e in all():
        if key and e.get("key") != key:
            continue
        if since_days is not None and now - os.path.getmtime(_p(e["key"])) > since_days * 86400:
            continue
        if match and match.lower() not in json.dumps(e).lower():
            continue
        rows.append(e)
    rows.sort(key=lambda e: e.get("updated", ""), reverse=True)
    return rows[:cap]

def prune(days=30):
    import time
    cut = time.time() - days * 86400
    removed = []
    for f in os.listdir(_dir()):
        p = os.path.join(_dir(), f)
        if f.endswith(".json") and os.path.getmtime(p) < cut:
            removed.append(f[:-5])
            os.remove(p)
    return removed

def forget(key):
    """Drop a session's address outright (session deleted, not pruned for age)."""
    p = _p(key)
    if not os.path.exists(p):
        return False
    os.remove(p)
    return True

def subsessions(owner_key):
    """The subsessions a key owns: entries whose owner matches. An empty
    owner_key matches nothing (every plain session has no owner)."""
    if not owner_key:
        return []
    return [e for e in all() if (e.get("owner") or "") == owner_key]
