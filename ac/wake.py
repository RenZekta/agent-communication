"""Tier-1 wake: hand a dispatch to the target harness as one agent turn.

Harness-independent seam: AC runs a configured one-shot command with the
formatted dispatch text on STDIN (never argv: no quoting/injection surface),
exporting AC_TARGET + AC_MSG_ID. The command may be anything that reads
stdin and wakes its harness, e.g. `dsh headless "$(cat)"` or a wrapper for
another tool. Mode defaults to paste (Tier 0); a session may override it.

Loop guard: messages whose sender is one of our own inboxes are NEVER woken
(a session replying via AC must not re-trigger itself); they still dispatch
as paste lines for a human to relay.
"""
import os
import subprocess

from . import registry, util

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

def _is_self(from_addr, cfg):
    f = (from_addr or "").lower()
    return any(f == i.lower() for i in cfg.get("inboxes", []))

def maybe_wake(key, text, cfg, rec):
    """Returns a result dict, or None when paste mode (nothing to do)."""
    entry = registry.get(key) or {}
    w = cfg.get("wake", {})
    mode = entry.get("wake") or w.get("mode", "paste")
    if mode == "paste":
        return None
    if _is_self(rec.get("from"), cfg):
        return {"ok": False, "skipped": "self-sent (loop guard)"}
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
