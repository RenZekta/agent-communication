"""GitHub watch: poll third-party repos for new events and inject them into
the router as dispatches, so a watched side needs no setup at all.

Conditional requests (ETag / If-None-Match) make the poll nearly free: GitHub
answers 304 without counting it against the rate limit (docs: best practices).
Auth rides the gh cli when present; plain urllib otherwise (60 req/h unauth,
still fine because 304s do not count).
"""
import json, os, subprocess, time
import urllib.request

from . import router, util

ENDPOINTS = {
    "commits": "repos/{r}/commits?sha={branch}&per_page=20",
    "issues": "repos/{r}/issues?state=all&sort=updated&per_page=20",
    "comments": "repos/{r}/issues/comments?sort=created&per_page=30",
    "pulls": "repos/{r}/pulls?state=all&sort=updated&per_page=20",
}
ID_FIELD = {"commits": "sha", "issues": "number", "comments": "id", "pulls": "number"}


def _state_path():
    return os.path.join(util.state_dir(), "ghwatch.json")


def fetch(path, etag):
    """Returns (status, body, etag). gh cli when present, urllib otherwise."""
    try:
        p = subprocess.run(["gh", "api", "-i", path], capture_output=True,
                           text=True, timeout=60)
    except FileNotFoundError:
        req = urllib.request.Request("https://api.github.com/" + path)
        if etag:
            req.add_header("If-None-Match", etag)
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode("utf-8", "replace"), r.headers.get("Etag")
    head, _, body = p.stdout.partition("\n\n")
    parts = head.split()
    status = int(parts[1]) if parts and parts[0].startswith("HTTP") else 200
    new_etag = None
    for line in head.splitlines():
        if line.lower().startswith("etag:"):
            new_etag = line.split(":", 1)[1].strip()
    return status, body, new_etag


def _msg(entry, kind, eid, item, node):
    repo = entry.get("repo", "")
    url = item.get("html_url", "")
    if kind == "commits":
        lines = (item.get("commit") or {}).get("message", "").splitlines()
        subject = "[gh] %s: commits %s %s" % (repo, eid[:7], lines[0] if lines else "")
        author = (item.get("author") or {}).get("login", "")
        body = "commit %s by %s\n%s\n%s" % (eid, author, url, "\n".join(lines[1:]))
    elif kind == "comments":
        issue = (item.get("issue_url") or "").rsplit("/", 1)[-1]
        subject = "[gh] %s: comment %s on #%s" % (repo, eid, issue)
        user = (item.get("user") or {}).get("login", "")
        body = "by %s at %s\n%s\n\n%s" % (user, item.get("created_at", ""), url,
                                          (item.get("body") or "")[:600])
    else:
        state = item.get("state", "")
        subject = "[gh] %s: %s #%s %s" % (repo, kind, eid, item.get("title", ""))
        user = (item.get("user") or {}).get("login", "")
        body = "state %s by %s\nupdated %s\n%s" % (state, user,
                                                  item.get("updated_at", ""), url)
    return {"from_addr": "ghwatch@" + node, "subject": subject, "body": body,
            "thread_id": "gh:%s:%s" % (repo, kind), "to": entry.get("to", "")}


def poll_once(cfg, quiet=True):
    """One pass over every configured watch; returns dispatches made."""
    st = util.read_json(_state_path(), {}) or {}
    node = cfg.get("node") or "node"
    sent = 0
    for entry in cfg.get("gh_watch") or []:
        repo = entry.get("repo", "")
        branch = entry.get("branch") or "master"
        for kind in entry.get("watch") or []:
            path = ENDPOINTS[kind].format(r=repo, branch=branch)
            skey = repo + "|" + kind
            rec = st.get(skey) or {}
            status, body, etag = fetch(path, rec.get("etag"))
            if status == 304:
                continue
            if status >= 400:
                if not quiet:
                    print("ghwatch: %s %s -> HTTP %s" % (repo, kind, status))
                continue
            try:
                items = json.loads(body)
            except ValueError:
                continue
            seen = rec.get("seen") or []
            fresh = [(str(it.get(ID_FIELD[kind], "")), it) for it in items
                     if it.get(ID_FIELD[kind])]
            # the issues endpoint also lists PRs; the pulls kind owns those
            if kind == "issues":
                fresh = [(eid, it) for eid, it in fresh if "pull_request" not in it]
            fresh = [(eid, it) for eid, it in fresh if eid not in seen]
            for eid, it in fresh:
                recd = router.handle_message(_msg(entry, kind, eid, it, node),
                                             cfg, quiet=quiet)
                if recd.get("action") == "dispatch":
                    sent += 1
            st[skey] = {"etag": etag or rec.get("etag"),
                        "seen": ([eid for eid, _ in fresh] + seen)[:200],
                        "ts": time.time()}
    util.write_json(_state_path(), st)
    return sent