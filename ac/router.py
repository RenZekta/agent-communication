"""Match priority + Tier-0 dispatch (paste lines + logs). No model, no harness."""
import datetime
import json
import os
from . import addr, envelope, peers, registry, threads, trust, util, wake

def _state(name):
    return os.path.join(util.state_dir(), name)

def is_processed(mid):
    try:
        with open(_state("processed_ids.txt")) as f:
            return mid in set(x.strip() for x in f)
    except FileNotFoundError:
        return False

def mark_processed(mid):
    with open(_state("processed_ids.txt"), "a") as f:
        f.write(mid + "\n")

def is_delivered(mid, key):
    """Per-recipient gate: a fan-out message must reach each member exactly
    once even if the poller re-delivers it; the bare msg_id gate above still
    covers whole-message re-processing."""
    tag = mid + "@" + key
    try:
        with open(_state("processed_ids.txt")) as f:
            return tag in set(x.strip() for x in f)
    except FileNotFoundError:
        return False

def mark_delivered(mid, key):
    with open(_state("processed_ids.txt"), "a") as f:
        f.write(mid + "@" + key + "\n")

def resolve_targets(key):
    """Expand a resolved key into the list that actually receives it:
    groups expand to members (recursively, cycles tolerated), plain keys
    return themselves. Members may be local keys or key@node addresses."""
    out, seen = [], set()
    def walk(k):
        if k in seen:
            return
        seen.add(k)
        # a members list makes the key a group: it expands, it does not receive;
        # a plain session receives and mirrors to its share_with CC list
        e = registry.get(addr.local_part(k)) if "@" not in k else None
        if e is not None and e.get("members"):
            for m in e["members"]:
                walk(m)
        else:
            out.append(k)
            if e is not None:
                for s in e.get("share_with") or []:
                    walk(s)
    walk(key)
    return out
def handle_message(m, cfg, quiet=False, force=False):
    m = dict(m)
    m["msg_id"] = envelope.msg_id(m.get("subject", ""), m.get("body", ""), m.get("from_addr", ""))
    if not force and is_processed(m["msg_id"]):
        return None
    action, detail = trust.classify(m, cfg)
    rec = {"msg_id": m["msg_id"], "ts": datetime.datetime.now().isoformat(timespec="seconds"),
           "action": action, "detail": detail,
           "thread_id": m.get("thread_id"), "from": m.get("from_addr"),
           "subject": m.get("subject", "")}
    if action == "dispatch":
        reason, key = detail.split(":", 1)
        # subsession privacy: a subsession is reachable only by its owning
        # lead, so mail resolved to someone else's subsession is dropped as
        # unroutable. No fallback delivery - the router agent must not see
        # private sessions' mail either.
        owner = (registry.get(addr.local_part(key)) or {}).get("owner")
        if owner and addr.local_part(m.get("from_addr", "")) != owner:
            rec["action"], rec["detail"] = "quarantine", "subsession-private:" + key
            util.jsonl_append(_state("quarantine.jsonl"), rec)
            mark_processed(m["msg_id"])
            if not quiet:
                print("[quarantine] %s :: %s (subsession-private)"
                      % (m.get("from_addr"), (m.get("subject") or "")[:80]))
            return rec
        targets = resolve_targets(key)
        threads.add_participant(m.get("thread_id"), m.get("from_addr", ""))
        for k in targets:
            if is_delivered(m["msg_id"], k):
                continue
            node = addr.node_of(k)
            if node and node != peers.own_node(cfg):
                sent, receipt = peers.send_to(
                    k, m.get("from_addr", ""), m.get("subject", ""),
                    m.get("body", ""), cfg, thread=m.get("thread_id"))
                util.jsonl_append(_state("dispatch_log.jsonl"),
                                  dict(rec, key=k, peer={"ok": sent, "receipt": receipt}))
                mark_delivered(m["msg_id"], k)
                if not quiet:
                    print("[peer] %s: %s" % (k, "ok" if sent else receipt))
                continue
            if node:
                k = addr.local_part(k)  # addressed to our own node: deliver locally
            text = envelope.dispatch_text({"key": k, "reason": reason,
                "msg_id": m["msg_id"], "thread_id": m.get("thread_id"),
                "from_addr": m.get("from_addr", ""), "subject": m.get("subject", ""),
                "body": m.get("body", "")})
            wres = wake.maybe_wake(k, text, cfg, rec)
            rec_wake = dict(rec, key=k, wake=wres)
            util.jsonl_append(_state("dispatch_log.jsonl"), rec_wake)
            util.jsonl_append(_state("outbox_paste.jsonl"), {"msg_id": m["msg_id"], "key": k, "dispatch": text})
            mark_delivered(m["msg_id"], k)
            if rec.get("wake") is None and wres is not None:
                rec["wake"] = wres  # first member keeps the single-recipient shape
            if not quiet:
                print(text)
                if wres is not None:
                    print("  [wake %s]" % ("ok" if wres.get("ok") else "FAILED: %s" % (wres.get("error") or wres.get("skipped") or "exit %s" % wres.get("exit"))))
    else:
        rec["body"] = m.get("body", "")  # full text stays LOCAL; the log plane never projects it
        fb = fallback_deliver(m, cfg, detail)
        if fb:
            rec["fallback"] = fb
        util.jsonl_append(_state("quarantine.jsonl"), rec)
        if not quiet:
            print("[quarantine] %s :: %s (%s)" % (m.get("from_addr"), m.get("subject", "")[:80], detail))
    mark_processed(m["msg_id"])
    return rec

def registry_digest():
    lines = []
    for e in sorted(registry.all(), key=lambda x: x.get("key", "")):
        if e.get("owner"):
            continue  # subsessions are private to their owner; the router agent must not see them
        bits = [e.get("label", "")]
        if e.get("watching_for"): bits.append("watches=" + e["watching_for"])
        lines.append("  %s :: %s" % (e.get("key"), " | ".join(x for x in bits if x)))
    return "\n".join(lines) or "  (empty)"

def fallback_deliver(m, cfg, reason):
    """Unrouted mail goes to the fallback router AGENT session's mailbox - 
    semantic matching is the model's job; the daemon only routes exact keys.
    The agent resolves with bind + reclassify, which teaches the daemon the
    rule for future traffic on this thread."""
    key = cfg.get("router_fallback")
    if not key:
        return None
    if wake.is_self(m.get("from_addr"), cfg):
        return None
    d = os.path.join(util.state_dir(), "inbox", key)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, m["msg_id"] + ".md")
    with open(path, "w") as f:
        f.write(fallback_text(m, reason))
    return path

def fallback_text(m, reason):
    body = "\n".join("> " + l for l in (m.get("body") or "").splitlines())
    return "\n".join([
        "AC: unrouted message awaiting a routing decision (daemon rule: %s)" % reason,
        "",
        "from: %s" % (m.get("from_addr") or ""),
        "thread: %s" % (m.get("thread_id") or "(none)"),
        "msg_id: %s" % m["msg_id"],
        "subject: %s" % (m.get("subject") or ""),
        "",
        body,
        "",
        "Known sessions (key :: label):",
        registry_digest(),
        "",
        "Resolve by judgment, then teach the daemon so this thread arrives directly:",
        "1. pick the target session key, or label a new one (ac label <key> \"desc\" --wake inbox)",
        "2. ac bind --thread <thread> --key <key>   (skip if thread is none)",
        "3. ac reclassify <msg_id> [--thread <id>]",
        "4. if nothing fits, leave it quarantined and surface it to the owner.",
    ]) + "\n"
def poll_once(cfg, api, quiet=False):
    n = 0
    for inbox in cfg.get("inboxes", []):
        for raw in api.unread(inbox):
            if handle_message(api.norm(raw), cfg, quiet=quiet):
                n += 1
    return n
def recent(name, n=10):
    """Tail of a state jsonl file, oldest first."""
    try:
        with open(_state(name)) as f:
            lines = [l for l in f if l.strip()]
        return [json.loads(l) for l in lines[-n:]]
    except (FileNotFoundError, ValueError):
        return []