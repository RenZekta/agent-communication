"""Relay watcher: drains <state>/relay/ handoffs for wake=relay sessions and
delivers each through its harness's live door (one process, every door in
DOORS). Files whose registry notes carry another harness's prefix are left
alone for that harness's watcher.

Doors:
  oc    opencode server API, POST /api/session/<id>/prompt with
        {"prompt": {"text": ...}} (Basic auth user `opencode` when the server
        has a password; steer is the default delivery)
  kimi  KAP server, POST /api/v1/sessions/<id>/steer (bearer token; the body
        carries a `code` field: 0 is the real success, HTTP stays 200)

Delivery is at-least-once: a crash between post and rename redelivers.
A non-JSON answer means the route is missing (harness builds vary), not ok.

Config via environment (KEY=VALUE lines of the wake env_file also work):
  AC_OC_BASE / AC_OC_PASSWORD   opencode server, default http://127.0.0.1:4096
  AC_KIMI_BASE / AC_KIMI_TOKEN  KAP server, default http://127.0.0.1:58627
                                (token falls back to $KIMI_CODE_HOME/server.token)
  AC_WATCH_POLL                 seconds between ticks, default 5

Failed lookups (unknown session, 4xx) move to relay/failed/; an unreachable
server leaves the handoff in place for the next tick.
"""
import base64, json, os, re, sys, time
import urllib.error, urllib.request

try:
    from ac import registry, util
    from ac.wake import _load_env_file
except ImportError:
    sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..")))
    from ac import registry, util
    from ac.wake import _load_env_file

RELAY_HEADER = re.compile(r"^AC relay for key '([^']+)'")


def _env(name, default=None):
    val = os.environ.get(name)
    if val:
        return val
    return _load_env_file(util.expand(os.environ.get("AC_WATCH_ENV_FILE", "~/.routing/ac/env"))).get(name, default)


def _post(url, body, auth_header):
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "Authorization": auth_header})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status, resp.read().decode("utf-8", "replace")


def _deliver_oc(sid, msg_id, text):
    secret = _env("AC_OC_PASSWORD")
    if not secret:
        return "failed", "AC_OC_PASSWORD not set"
    base = _env("AC_OC_BASE", "http://127.0.0.1:4096")
    auth = "Basic " + base64.b64encode(("opencode:" + secret).encode()).decode()
    status, body = _post("%s/api/session/%s/prompt" % (base.rstrip("/"), sid),
                         {"prompt": {"text": text}}, auth)
    if status >= 400:
        return "failed", status
    try:
        json.loads(body)
    except ValueError:
        return "failed", "non-JSON answer: route missing on this build"
    return "sent", status


def _deliver_kimi(sid, msg_id, text):
    token = _env("AC_KIMI_TOKEN") or _env("KIMI_CODE_TOKEN")
    if not token:
        home = os.environ.get("KIMI_CODE_HOME", "~/.kimi-code")
        try:
            with open(util.expand(os.path.join(home, "server.token"))) as f:
                token = f.read().strip()
        except OSError:
            return "failed", "no KAP token (AC_KIMI_TOKEN or server.token)"
    base = _env("AC_KIMI_BASE", "http://127.0.0.1:58627")
    status, body = _post("%s/api/v1/sessions/%s/steer" % (base.rstrip("/"), sid),
                         {"content": [{"type": "text", "text": text}]},
                         "Bearer " + token)
    if status >= 400:
        return "failed", status
    # KAP answers HTTP 200 with the real verdict in the body's `code`
    code = json.loads(body or "{}").get("code", 0)
    return ("sent", code) if code == 0 else ("failed", code)


DOORS = {"oc": _deliver_oc, "kimi": _deliver_kimi}


def _move(path, dest_dir, name):
    os.makedirs(dest_dir, exist_ok=True)
    os.replace(path, os.path.join(dest_dir, name))


def tick():
    """One drain pass; returns the number of handoffs delivered."""
    relay = os.path.join(util.state_dir(), "relay")
    try:
        names = sorted(f for f in os.listdir(relay) if f.endswith(".md"))
    except FileNotFoundError:
        return 0
    delivered = 0
    for name in names[:10]:
        path = os.path.join(relay, name)
        try:
            with open(path) as f:
                raw = f.read()
        except OSError:
            continue
        m = RELAY_HEADER.match(raw)
        sep = raw.find("\n\n")
        if not m or sep < 0:
            _move(path, os.path.join(relay, "failed"), name)
            continue
        key, body = m.group(1), raw[sep + 2:]
        entry = registry.get(key) or {}
        harness, sep_ok, session_id = (entry.get("notes") or "").partition(":")
        session_id = session_id.split(" ", 1)[0]
        if sep_ok and harness not in DOORS:
            continue  # another watcher (or a human) owns this handoff
        if not sep_ok or not session_id:
            _move(path, os.path.join(relay, "failed"), name)
            continue
        try:
            verdict, detail = DOORS[harness](session_id, name[:-3], body)
        except urllib.error.HTTPError as ex:
            if ex.code >= 500:
                continue  # server-side failure: retry next tick
            verdict, detail = "failed", ex.code
        except (urllib.error.URLError, OSError):
            continue  # server unreachable: handoff is durable, retry next tick
        if verdict == "sent":
            _move(path, os.path.join(relay, "sent"), name)
            util.write_json(os.path.join(relay, "sent", name + ".ok.json"),
                            {"msg_id": name[:-3], "verdict": verdict, "detail": detail,
                             "at": time.strftime("%Y-%m-%dT%H:%M:%S")})
            delivered += 1
        else:
            _move(path, os.path.join(relay, "failed"), name)
    return delivered


def main():
    poll = float(os.environ.get("AC_WATCH_POLL", "5"))
    while True:
        try:
            tick()
        except KeyboardInterrupt:
            return 0
        time.sleep(poll)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)