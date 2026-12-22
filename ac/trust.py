"""The trust rule: claims are honored only from bound threads, the owner,
or allowlisted peers. Everything else quarantines."""
import re
from . import envelope, registry, threads

def classify(msg, cfg):
    """msg: from_addr, subject, body, thread_id. Returns (action, detail):
    ('dispatch', reason+':'+key) or ('quarantine', reason)."""
    sender = (msg.get("from_addr") or "").strip().lower()
    owner = (cfg.get("owner_address") or "").strip().lower()
    tid = msg.get("thread_id")
    # 0. explicit delivery: the transport-verified sender named one of our
    #    sessions directly (only the tailnet endpoint sets msg["to"], and
    #    only for verified peers) - deterministic DM, beats learned routing
    to = (msg.get("to") or "").strip().lower()
    if to:
        if registry.get(to):
            return ("dispatch", "dm:" + to)
        return ("quarantine", "unknown-dm-recipient:" + to)

    # 1. bound thread - exact routing learned at send time, sender-agnostic
    k = threads.lookup(tid)
    if k:
        return ("dispatch", "bound-thread:" + k)

    claims = envelope.parse(msg.get("subject", ""), msg.get("body", ""))

    # 2. [r:] key claim - honored only from the verified owner address
    for k in claims["r"]:
        if owner and sender == owner:
            if registry.get(k):
                return ("dispatch", "owner-key:" + k)
            return ("quarantine", "unknown-key-from-owner:" + k)
        # third-party r-claims are untrusted data; fall through

    # 3. [h:] handle claim - honored only from share_with allowlisted peers
    for h in claims["h"]:
        e = registry.by_handle(h)
        if e and sender in [s.lower() for s in e.get("share_with", [])]:
            return ("dispatch", "peer-handle:" + e["key"])

    # 4. watching_for - declared future interest, regex per ';'-separated pattern
    text = (msg.get("subject", "") + "\n" + msg.get("body", ""))[:4000]
    for e in registry.all():
        w = e.get("watching_for")
        if not w:
            continue
        for pat in w.split(";"):
            pat = pat.strip()
            if not pat:
                continue
            try:
                if re.search(pat, text, re.I):
                    return ("dispatch", "watch:" + e["key"])
            except re.error:
                continue  # malformed pattern: advisory data, not code

    return ("quarantine", "no-match")
