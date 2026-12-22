"""Thin AgentMail API client (stdlib only). Lenient field extraction."""
import json, urllib.error, urllib.parse, urllib.request
from . import util

Q = urllib.parse.quote

def _addr(v):
    if not v:
        return ""
    if isinstance(v, list):
        return _addr(v[0])
    if isinstance(v, dict):
        return v.get("email_address") or v.get("email") or v.get("address") or ""
    return str(v)

def _text(item):
    t = item.get("text")
    if isinstance(t, dict):
        return t.get("body") or t.get("text") or ""
    if isinstance(t, str):
        return t
    for k in ("body", "snippet", "summary"):
        if isinstance(item.get(k), str):
            return item[k]
    return ""

class AgentMail:
    def __init__(self, cfg):
        self.base = cfg.get("api_base", "https://api.agentmail.to/v0").rstrip("/")
        self.key = open(util.expand(cfg.get("api_key_path", "~/.agentmail/api_key"))).read().strip()

    def _req(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
            headers={"Authorization": "Bearer " + self.key, "Content-Type": "application/json",
                    "User-Agent": "agent-communication/0.1 (+https://github.com/agent-communication)"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read().decode()
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as e:
            raise RuntimeError("HTTP %d %s: %s" % (e.code, path, e.read().decode()[:300])) from None

    @staticmethod
    def norm(item):
        tid = item.get("thread_id") or item.get("threadId") or item.get("id")
        return {"thread_id": tid, "remote_id": item.get("id"),
                "from_addr": _addr(item.get("from") or item.get("from_")),
                "subject": item.get("subject") or "",
                "body": _text(item)}

    def unread(self, inbox, limit=50):
        d = self._req("GET", "/inboxes/%s/messages?labels=unread&limit=%d" % (Q(inbox), limit))
        return d.get("messages") or d.get("items") or []

    def thread(self, inbox, thread_id):
        return self.norm(self._req("GET", "/inboxes/%s/threads/%s" % (Q(inbox), Q(thread_id))))

    def send(self, inbox, frm, to, subject, text):
        body = {"from": frm, "to": [to] if isinstance(to, str) else list(to),
                "subject": subject, "text": {"body": text}}
        return self._req("POST", "/inboxes/%s/messages" % Q(inbox), body)

    def reply(self, inbox, thread_id, text):
        return self._req("POST", "/inboxes/%s/threads/%s/messages/reply" % (Q(inbox), Q(thread_id)),
                         {"text": {"body": text}})
