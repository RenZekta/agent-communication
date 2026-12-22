"""Thin AgentMail API client (stdlib only). Lenient field extraction."""
import json, time, urllib.error, urllib.parse, urllib.request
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
    # real API: full messages have `extracted_text`+`text` (plain strings),
    # list entries only `preview`; be lenient about older/alternate shapes
    for k in ("extracted_text", "text", "body", "preview", "snippet", "summary"):
        v = item.get(k)
        if isinstance(v, str) and v:
            return v
        if isinstance(v, dict):
            b = v.get("body") or v.get("text")
            if isinstance(b, str) and b:
                return b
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
        # the only exit here may be a flaky tunnel: retry transport errors,
        # never HTTP responses (those are the API answering deliberately)
        last = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    raw = r.read().decode()
                    return json.loads(raw) if raw.strip() else {}
            except urllib.error.HTTPError as e:
                raise RuntimeError("HTTP %d %s: %s" % (e.code, path, e.read().decode()[:300])) from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as ex:
                last = ex
                time.sleep(2 * (attempt + 1))
        raise RuntimeError("unreachable after retries %s: %s" % (path, last))

    @staticmethod
    def norm(item):
        tid = item.get("thread_id") or item.get("threadId") or item.get("id")
        return {"thread_id": tid, "remote_id": item.get("message_id") or item.get("id"),
                "from_addr": _addr(item.get("from") or item.get("from_")),
                "subject": item.get("subject") or "",
                "body": _text(item)}

    def unread(self, inbox, limit=50, full=True):
        # list responses carry truncated `preview` only; upgrade to full text
        d = self._req("GET", "/inboxes/%s/messages?labels=unread&limit=%d" % (Q(inbox), limit))
        msgs = d.get("messages") or d.get("items") or []
        if full:
            out = []
            for m in msgs:
                if m.get("message_id") and not m.get("text"):
                    try:
                        m = dict(m, **self.message(inbox, m["message_id"]))
                    except Exception:
                        pass  # keep preview on a transient fetch failure
                out.append(m)
            msgs = out
        return msgs

    def message(self, inbox, message_id):
        return self._req("GET", "/inboxes/%s/messages/%s" % (Q(inbox), Q(message_id)))

    def thread(self, inbox, thread_id):
        d = self._req("GET", "/inboxes/%s/threads/%s" % (Q(inbox), Q(thread_id)))
        return [self.norm(m) for m in (d.get("messages") or [])]

    def send(self, inbox, frm, to, subject, text):
        # the API sends FROM the path inbox; frm exists only for CLI symmetry
        body = {"to": [to] if isinstance(to, str) else list(to),
                "subject": subject, "text": text}
        return self._req("POST", "/inboxes/%s/messages/send" % Q(inbox), body)

    def reply(self, inbox, remote_id, text):
        # reply is per-message (remote_id from norm()), not per-thread
        return self._req("POST", "/inboxes/%s/messages/%s/reply" % (Q(inbox), Q(remote_id)),
                         {"text": text})
