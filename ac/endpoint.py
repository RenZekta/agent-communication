"""Tailnet carrier: one HTTP endpoint, trust rides the wire.

A POST /ac with {"from", "subject", "body", "thread"?} is one message. The
tailnet authenticates far better than any mail header: the connection's
source IP cannot be spoofed under WireGuard, and `tailscale whois` resolves
it to a node name signed by the tailnet itself. config tailnet.peers maps
node -> verified address; from_addr is then OVERWRITTEN with the verified
address (transport-backed identity, the DKIM idea actually enforced). An
unmapped peer is just another unverified edge: normal tag rules decide.
Optional secret header is defense-in-depth, not the identity itself.

Synchronous by nature: the POST answer carries the routing decision, and a
wake run happens inline - first real-time loop between two online boxes.
"""
import json
import os
import subprocess
import urllib.request

from . import config, envelope, peers, registry, router, threads, util

DEV_ENV = "AC_ENDPOINT_DEV"  # local testing only: skips the tailnet gate

def whois(ip):
    """Node name for a tailnet IP, or None. Empty for non-tailnet IPs."""
    try:
        r = subprocess.run(["tailscale", "whois", "--json", ip],
                           capture_output=True, text=True, timeout=5)
        d = json.loads(r.stdout) if r.stdout.strip() else {}
        n = d.get("Node") or d.get("Machine") or {}
        return (n.get("Name") or "").split(".")[0] or None
    except Exception:
        return None

def handle_envelope(data, node, cfg, remote_id=""):
    m = {"from_addr": (data.get("from") or "").strip(),
         "subject": data.get("subject", "") or "",
         "body": data.get("body", "") or "",
         "thread_id": data.get("thread")}
    if node:
        p = peers.peer(node, cfg)
        if p:
            # Transport proof: whois signed the NODE, so the node vouches
            # for keys it asserts about itself. A valid key claim survives as
            # key@node (the identity the receiver needs to DM back); anything
            # else collapses to the node's configured address.
            claim = m["from_addr"]
            if registry.valid_key(claim):
                m["from_addr"] = claim + "@" + node
            else:
                m["from_addr"] = p.get("address") or node
            to = (data.get("to") or "").strip().lower()
            if to:
                # explicit session addressing, honored only from verified
                # peers; unverified edges keep falling through to tag rules
                m["to"] = to
    rec = router.handle_message(m, cfg, quiet=True)
    if rec is None:
        return {"ok": True, "duplicate": True, "msg_id": envelope.msg_id(
            m["subject"], m["body"], m["from_addr"])}
    return {"ok": True, "action": rec["action"], "detail": rec["detail"],
            "msg_id": rec["msg_id"], "wake": rec.get("wake")}

def _tailnet_secret(cfg):
    # serve() rejects a mismatched X-AC-Secret once a secret is set, so
    # every outbound send must read it through here or an enabled secret
    # makes a node reject its own mail. Env wins over config.
    return (os.environ.get("AC_TAILNET_SECRET")
            or (cfg.get("tailnet") or {}).get("secret") or None)

def public_roster():
    """Peer-facing roster rows. Subsessions are private to their owning lead
    and are never published, so a peer never learns they exist."""
    return sorted(
        [dict({"key": e.get("key"), "label": e.get("label", "")},
              **({"members": e["members"]} if e.get("members") else {}))
         for e in registry.all() if not e.get("owner")],
        key=lambda r: r["key"])

def serve(bind="127.0.0.1", port=9310, config_path=None, quiet=False):
    import http.server
    cfg = config.load(config_path)
    secret = _tailnet_secret(cfg)
    dev = bool(os.environ.get(DEV_ENV))
    if dev and not quiet:
        print("[dev mode: tailnet gate is open, bind to loopback only]")

    class H(http.server.BaseHTTPRequestHandler):
        def _reply(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.rstrip("/") == "/roster":
                return self._reply(200, {"node": cfg.get("node"), "sessions": public_roster()})
            return self._reply(404, {"ok": False, "error": "unknown path"})

        def do_POST(self):
            if self.path.rstrip("/") != "/ac":
                return self._reply(404, {"ok": False, "error": "unknown path"})
            node = None
            if not dev:
                node = whois(self.client_address[0])
                if not node:
                    return self._reply(403, {"ok": False, "error": "not a tailnet peer"})
            if secret and self.headers.get("X-AC-Secret") != secret:
                return self._reply(403, {"ok": False, "error": "bad secret"})
            try:
                n = int(self.headers.get("Content-Length", 0))
                data = json.loads(self.rfile.read(n) or b"{}")
            except (ValueError, TypeError):
                return self._reply(400, {"ok": False, "error": "bad json"})
            res = handle_envelope(data, node, cfg, self.client_address[0])
            if not quiet:
                print("[tailnet] %s %s" % (node or "dev", json.dumps(res)))
            self._reply(200, res)

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer((bind, port), H)
    if not quiet:
        print("ac endpoint listening on %s:%d/ac" % (bind, port))
    srv.serve_forever()

def send(cfg, url, from_addr, subject, body, key=None, timeout=15):
    """Post one message; with a key, bind the thread locally like email --key."""
    tid = data = None
    if key:
        import uuid
        tid = str(uuid.uuid4())
        subject = "[r:%s] %s" % (key, subject) if subject else "[r:%s]" % key
    headers = {"Content-Type": "application/json"}
    secret = _tailnet_secret(cfg)
    if secret:
        headers["X-AC-Secret"] = secret
    req = urllib.request.Request(url, data=json.dumps(
        {"from": from_addr, "subject": subject, "body": body, "thread": tid}).encode(),
        headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode())
    if tid:
        threads.bind(tid, key)
    return tid, data
