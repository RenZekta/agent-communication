"""Match priority + Tier-0 dispatch (paste lines + logs). No model, no harness."""
import os
from . import envelope, trust, util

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
    rec = {"msg_id": m["msg_id"], "action": action, "detail": detail,
           "thread_id": m.get("thread_id"), "from": m.get("from_addr"),
           "subject": m.get("subject", "")}
    if action == "dispatch":
        reason, key = detail.split(":", 1)
        text = envelope.dispatch_text({"key": key, "reason": reason,
            "msg_id": m["msg_id"], "thread_id": m.get("thread_id"),
            "from_addr": m.get("from_addr", ""), "subject": m.get("subject", ""),
            "body": m.get("body", "")})
        util.jsonl_append(_state("dispatch_log.jsonl"), rec)
        util.jsonl_append(_state("outbox_paste.jsonl"), {"msg_id": m["msg_id"], "dispatch": text})
        if not quiet:
            print(text)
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