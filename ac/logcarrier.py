"""Log plane: one shared repo as the network's board.

Routing wants narrow scopes (identity is an edge property - that is what the
pairwise repos and tailnet peers give). The board wants one scope: every node
appends its own ROUTING EVENTS under logs/<node>/, and anyone can pull the
whole view without it going stale. Ground truth by reporting: a remote event
is node X saying how X routed msg Y - display material, never an input to
trust.classify.

Events are REDACTED projections of the local ledgers (no bodies; from-masked
by default; session keys and wake output tails off by default) and are named
by content hash, so the disjoint-add rule keeps writers non-conflicting.
"""
import glob
import json
import os
import re
import socket

from . import gitcarrier, util

LEDGERS = (("dispatch_log.jsonl", "dispatch"), ("quarantine.jsonl", "quarantine"))

def _state(name):
    return os.path.join(util.state_dir(), name)

def _node(cfg):
    return (cfg.get("log_repo", {}) or {}).get("node") or socket.gethostname().split(".")[0]

def mask_addr(addr):
    a = (addr or "").strip()
    # display-name form "Name <a@b>" -> keep only the address part
    m = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+", a)
    if m:
        a = m.group(0)
    if "@" not in a:
        return "***"
    name, _, domain = a.partition("@")
    return (name[:1] + "***@" + domain) if name else "***@" + domain

def reduce_event(e, kind, cfg):
    lr = cfg.get("log_repo", {}) or {}
    detail = e.get("detail", "") or ""
    if not lr.get("detail_keys", False) and ":" in detail:
        detail = detail.split(":", 1)[0]
    wake = e.get("wake")
    out = {"kind": kind, "msg_id": e.get("msg_id", ""),
           "action": e.get("action", ""), "detail": detail,
           "thread": (e.get("thread_id") or "")[:8],
           "ts": e.get("ts", "")}
    if lr.get("from", "mask") == "mask":
        out["from"] = mask_addr(e.get("from"))
    elif lr.get("from") == "full":
        out["from"] = e.get("from", "")
    if lr.get("subject", True):
        out["subject"] = (e.get("subject", "") or "")[:60]
    if wake is not None:
        out["wake"] = "ok" if wake.get("ok") else (wake.get("skipped") or "failed")
    return out

def new_events(cfg):
    cursors = util.read_json(_state("log_cursor.json"), {}) or {}
    out, new_cursors = [], dict(cursors)
    for name, kind in LEDGERS:
        try:
            with open(_state(name)) as fh:
                lines = [l for l in fh.read().splitlines() if l.strip()]
        except FileNotFoundError:
            continue
        for line in lines[cursors.get(name, 0):]:
            try:
                out.append(reduce_event(json.loads(line), kind, cfg))
            except ValueError:
                continue
        new_cursors[name] = len(lines)
    return out, new_cursors

def publish(cfg, quiet=False):
    lr = cfg.get("log_repo", {}) or {}
    if not lr.get("remote"):
        return {"error": "log_repo.remote not configured"}
    events, new_cursors = new_events(cfg)
    if not events:
        return {"published": 0}
    node = _node(cfg)
    ch = gitcarrier.GitChannel(lr["remote"], lr.get("local", "~/.routing/ac/logrepo"))
    ch.ensure()
    try:
        ch._sync()
    except RuntimeError:
        pass
    wrote = 0
    paths = []
    for e in events:
        rel = "logs/%s/%s.json" % (node, e["msg_id"])
        full = os.path.join(ch.local, rel)
        if not os.path.isfile(full):
            os.makedirs(os.path.dirname(full), exist_ok=True)
            util.write_json(full, e)
            gitcarrier._run(ch.local, "add", "--", rel)
            gitcarrier._run(ch.local, "commit", "-m", "ac log: %s %s" % (kind_of(e), e["msg_id"][:8]), "--", rel)
            paths.append(rel)
            wrote += 1
    if paths and not ch._push_cas():
        return {"error": "push rejected after retries", "published": 0}
    util.write_json(_state("log_cursor.json"), new_cursors)
    if not quiet:
        print("log plane: published %d event(s) as %s" % (wrote, node))
    return {"published": wrote, "node": node}

def kind_of(e):
    return e.get("kind", "event")

def remote_events(cfg):
    lr = cfg.get("log_repo", {}) or {}
    ch = gitcarrier.GitChannel(lr["remote"], lr.get("local", "~/.routing/ac/logrepo"))
    ch.ensure()
    try:
        ch._sync()
    except RuntimeError:
        pass
    out = []
    for p in glob.glob(os.path.join(ch.local, "logs", "*", "*.json")):
        e = util.read_json(p)
        if e and "msg_id" in e:
            e["node"] = os.path.basename(os.path.dirname(p))
            out.append(e)
    return out
