"""Match priority + Tier-0 dispatch (paste lines + logs). No model, no harness."""
import datetime
import json
import os
from . import envelope, trust, util, wake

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

def handle_message(m, cfg, quiet=False):
    m = dict(m)
    m["msg_id"] = envelope.msg_id(m.get("subject", ""), m.get("body", ""), m.get("from_addr", ""))
    if is_processed(m["msg_id"]):
        return None
    action, detail = trust.classify(m, cfg)
    rec = {"msg_id": m["msg_id"], "ts": datetime.datetime.now().isoformat(timespec="seconds"),
           "action": action, "detail": detail,
           "thread_id": m.get("thread_id"), "from": m.get("from_addr"),
           "subject": m.get("subject", "")}
    if action == "dispatch":
        reason, key = detail.split(":", 1)
        text = envelope.dispatch_text({"key": key, "reason": reason,
            "msg_id": m["msg_id"], "thread_id": m.get("thread_id"),
            "from_addr": m.get("from_addr", ""), "subject": m.get("subject", ""),
            "body": m.get("body", "")})
        wres = wake.maybe_wake(key, text, cfg, rec)
        if wres is not None:
            rec["wake"] = wres
        util.jsonl_append(_state("dispatch_log.jsonl"), rec)
        util.jsonl_append(_state("outbox_paste.jsonl"), {"msg_id": m["msg_id"], "dispatch": text})
        if not quiet:
            print(text)
            if wres is not None:
                print("  [wake %s]" % ("ok" if wres.get("ok") else "FAILED: %s" % (wres.get("error") or wres.get("skipped") or "exit %s" % wres.get("exit"))))
    else:
        util.jsonl_append(_state("quarantine.jsonl"), rec)
        if not quiet:
            print("[quarantine] %s :: %s (%s)" % (m.get("from_addr"), m.get("subject", "")[:80], detail))
    mark_processed(m["msg_id"])
    return rec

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