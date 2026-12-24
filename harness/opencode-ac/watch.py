"""opencode relay watcher: drains <state>/relay/ handoffs for wake=relay
opencode sessions and posts them to the opencode HTTP API as synthetic user
messages, which the model reads as user input and which start the agent
(delivery steer is the API default).

Run with the repo on PYTHONPATH:  PYTHONPATH=<repo> python3 watch.py
Config via environment (KEY=VALUE lines of the wake env_file also work):
  AC_OC_BASE      server base URL, default http://127.0.0.1:4096
  AC_OC_PASSWORD  server password; the Basic-auth user is always `opencode`
  AC_OC_POLL      seconds between ticks, default 5

The relay dir is shared by every harness watcher: files whose registry notes
carry another harness's prefix are left alone. Failed lookups (unknown
session, 4xx) move to relay/failed/; an unreachable server leaves the
handoff in place for the next tick.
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

HARNESS = "oc"
RELAY_HEADER = re.compile(r"^AC relay for key '([^']+)'")


def _password():
    pw = os.environ.get("AC_OC_PASSWORD")
    if pw:
        return pw
    env_file = util.expand(os.environ.get("AC_OC_ENV_FILE", "~/.routing/ac/env"))
    return _load_env_file(env_file).get("AC_OC_PASSWORD")


def _post(url, body, auth_header):
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "Authorization": auth_header})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status


def tick(base, password):
    """One drain pass; returns the number of handoffs delivered."""
    relay = os.path.join(util.state_dir(), "relay")
    try:
        names = sorted(f for f in os.listdir(relay) if f.endswith(".md"))
    except FileNotFoundError:
        return 0
    auth = "Basic " + base64.b64encode(("opencode:" + password).encode()).decode()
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
        harness, sep, session_id = (entry.get("notes") or "").partition(":")
        session_id = session_id.split(" ", 1)[0]
        if sep and harness != HARNESS:
            continue  # another harness's watcher owns this handoff
        if not sep or not session_id:
            _move(path, os.path.join(relay, "failed"), name)
            continue
        try:
            status = _post("%s/api/session/%s/synthetic" % (base.rstrip("/"), session_id.strip()),
                           {"text": body, "id": name[:-3]}, auth)
        except urllib.error.HTTPError as ex:
            if ex.code >= 500:
                continue  # server-side failure: retry next tick
            _move(path, os.path.join(relay, "failed"), name)
            continue
        except (urllib.error.URLError, OSError):
            continue  # server unreachable: handoff is durable, retry next tick
        _move(path, os.path.join(relay, "sent"), name)
        util.write_json(os.path.join(relay, "sent", name + ".ok.json"),
                        {"msg_id": name[:-3], "status": status,
                         "at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        delivered += 1
    return delivered


def _move(path, dest_dir, name):
    os.makedirs(dest_dir, exist_ok=True)
    os.replace(path, os.path.join(dest_dir, name))


def main():
    base = os.environ.get("AC_OC_BASE", "http://127.0.0.1:4096")
    password = _password()
    if not password:
        sys.stderr.write("AC_OC_PASSWORD not set (env or wake env_file)\n")
        return 2
    poll = float(os.environ.get("AC_OC_POLL", "5"))
    while True:
        try:
            tick(base, password)
        except KeyboardInterrupt:
            return 0
        time.sleep(poll)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)