"""Wake = deliver a dispatch to the target's native message surface.

Modes (per-session label beats config default):
- paste   : nothing to do; a human relays the dispatch line (Tier 0).
- inbox   : append the formatted dispatch to a per-session mailbox directory
            (<state>/inbox/<key>/<msg_id>.md). The recipient is a LIVE
            session or agent loop that drains its mailbox with ordinary file
            tools - the target's own harness supplies the model, so wake
            needs no credentials of its own. Harness-agnostic: any harness
            with a mailbox convention plugs in; a dsh dispatcher session can
            relay files onward via its native session messaging.
- relay   : the daemon cannot reach the harness directly, so it drops the
            dispatch in <state>/relay/ and the target's own harness watcher
            (a background service inside the harness adapter, no agent, no
            model turn) steers it into the live session named by
            <harness>:<session_id> in the registry notes. Strictly faster
            and cheaper than waking a router agent to perform the same push.
- headless: spawn the configured one-shot command with the dispatch text on
            STDIN (never argv: no quoting/injection surface), exporting
            AC_TARGET + AC_MSG_ID - for harnesses that have no live session
            to deliver into (spawned workers carry their own model access).

Loop guard: messages whose sender is one of our own inboxes are NEVER woken
(a session replying via AC must not re-trigger itself); they still dispatch
as paste lines for a human to relay.
"""
import os
import subprocess
import time

from . import registry, util

# Recent wake timestamps per target key, for the rate cap; pruned to one hour.
_wakes = {}

def _load_env_file(path):
    """KEY=VALUE lines (ignore blank/#). Secrets live here, never in the repo/config."""
    out = {}
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip()
    except FileNotFoundError:
        pass
    return out

def is_self(from_addr, cfg):
    f = (from_addr or "").lower()
    return any(f == i.lower() for i in cfg.get("inboxes", []))

def maybe_wake(key, text, cfg, rec):
    """Returns a result dict, or None when paste mode (nothing to do)."""
    entry = registry.get(key) or {}
    w = cfg.get("wake", {})
    mode = entry.get("wake") or w.get("mode", "paste")
    if mode == "paste":
        return None
    if is_self(rec.get("from"), cfg):
        return {"ok": False, "skipped": "self-sent (loop guard)"}
    # relay and headless actively push into a session and can be re-triggered
    # in a loop, so they are capped per target per hour (wake.rate_per_hour,
    # default 20; 0 disables). inbox is a passive mailbox the session drains on
    # its own schedule, and paste is relayed by a human, so neither counts.
    if mode in ("relay", "headless"):
        cap = w.get("rate_per_hour", 20)
        now = time.time()
        recent = [t for t in _wakes.get(key, []) if t > now - 3600]
        if cap > 0 and len(recent) >= cap:
            return {"ok": False,
                    "skipped": "rate-limited: %d wakes in the last hour" % len(recent)}
        if cap > 0:
            _wakes[key] = recent + [now]
    if mode == "relay":
        # the daemon still cannot touch the harness, so it drops the handoff
        # in <state>/relay/ and the harness-side watcher (installed as part
        # of the harness adapter, running INSIDE the harness) performs the
        # native steer. No agent turn, no model credentials: a service.
        # notes carry <harness>:<session_id>; each harness's own watcher
        # claims the handoff, so the daemon never needs to know the harness
        harness, sep, target = (entry.get("notes") or "").partition(":")
        if not sep or len(target.split()) != 1:
            return {"ok": False, "error": "relay target has no <harness>:<session_id> in notes"}
        d = os.path.join(util.state_dir(), "relay")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, rec.get("msg_id", "noid") + ".md")
        header = ("AC relay for key '%s' -- this harness's watcher delivers it\n"
                  "(watcher moves the file to relay/sent/ after steering)\n\n") % key
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            f.write(header + text)
        os.replace(tmp, path)
        return {"ok": True, "delivered": "relay", "path": path}
    if mode == "inbox":
        d = os.path.join(util.state_dir(), "inbox", key)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, rec.get("msg_id", "noid") + ".md")
        with open(path, "w") as f:
            f.write(text)
        return {"ok": True, "delivered": "inbox", "path": path}
    cmd = w.get("command")
    if not cmd:
        return {"ok": False, "error": "wake.command not configured"}
    env = os.environ.copy()
    env_file = util.expand(w.get("env_file", "~/.routing/ac/env"))
    env.update(_load_env_file(env_file))
    env["AC_TARGET"] = key
    env["AC_MSG_ID"] = rec.get("msg_id", "")
    timeout = w.get("timeout", 900)
    try:
        p = subprocess.run(cmd, input=text, capture_output=True, text=True,
                           env=env, timeout=timeout,
                           cwd=util.expand(w.get("cwd")) if w.get("cwd") else None)
        return {"ok": p.returncode == 0, "exit": p.returncode,
                "out_tail": (p.stdout or "")[-400:], "err_tail": (p.stderr or "")[-200:]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timeout after %ds" % timeout}
    except OSError as ex:
        return {"ok": False, "error": str(ex)}
