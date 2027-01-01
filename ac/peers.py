"""Peer addressing: resolve key@node to endpoint, and speak to it.

tailnet.peers maps node name to either a legacy address string or a dict:
  {"address": optional human address used as identity fallback,
   "endpoint": "host:port" or full URL where that node listens for POST /ac}

Location lives here so agents never see it: they exchange key@node only.
"""
import json
import urllib.request

from . import addr

def own_node(cfg):
    return cfg.get("node") or (cfg.get("log_repo") or {}).get("node") or ""

def peer(node, cfg):
    p = (cfg.get("tailnet") or {}).get("peers") or {}
    v = p.get(node)
    if v is None:
        return None
    return dict(v) if isinstance(v, dict) else {"address": v}

def _url(node, cfg, path):
    p = peer(node, cfg)
    if not p or not p.get("endpoint"):
        return None
    ep = str(p["endpoint"])
    if not ep.startswith("http"):
        ep = "http://" + ep
    return ep.rstrip("/") + path

def endpoint_url(node, cfg):
    return _url(node, cfg, "/ac")

def roster_url(node, cfg):
    return _url(node, cfg, "/roster")

def send_to(to_addr, from_addr, subject, body, cfg, thread=None, timeout=15):
    """POST one DM to to_addr (key@node). Returns (ok, receipt_or_error)."""
    key, node = addr.parse(to_addr)
    if not node:
        return False, "not a remote address: %r" % (to_addr,)
    url = endpoint_url(node, cfg)
    if not url:
        return False, "no endpoint configured for node %r" % (node,)
    payload = {"from": from_addr, "to": key, "subject": subject,
               "body": body, "thread": thread}
    # local import: endpoint imports this module at module level
    from . import endpoint
    secret = endpoint._tailnet_secret(cfg)
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    if secret:
        req.add_header("X-AC-Secret", secret)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return True, json.loads(resp.read().decode())
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, str(e)[:200])

def roster(node, cfg, timeout=10):
    """The peer published session list: [{key, label, members?}]."""
    url = roster_url(node, cfg)
    if not url:
        return None, "no roster endpoint for node %r" % (node,)
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode())
        return data.get("sessions", []), None
    except Exception as e:
        return None, "%s: %s" % (type(e).__name__, str(e)[:200])
