"""GitHub subscribe: poll third-party repos for new events and inject them into
the router as dispatches, so a subscribed side needs no setup at all.

Conditional requests (ETag / If-None-Match) make the poll nearly free: GitHub
answers 304 without counting it against the rate limit (docs: best practices).
Auth rides the gh cli when present; plain urllib otherwise (60 req/h unauth,
still fine because 304s do not count).
"""
import json, os, subprocess, time
import urllib.request

from . import registry, router, util

ENDPOINTS = {
    "commits": "repos/{r}/commits?sha={branch}&per_page=20",
    "issues": "repos/{r}/issues?state=all&sort=updated&per_page=20",
    "comments": "repos/{r}/issues/comments?sort=created&per_page=30",
    "pulls": "repos/{r}/pulls?state=all&sort=updated&per_page=20",
}
ID_FIELD = {"commits": "sha", "issues": "number", "comments": "id", "pulls": "number"}


def _state_path():
    return os.path.join(util.state_dir(), "subscriptions.json")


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
    return {"from_addr": "subscribe@" + node, "subject": subject, "body": body,
            "thread_id": "gh:%s:%s" % (repo, kind), "to": entry.get("to", "")}


def _author_ids(kind, item):
    """Lowercased logins and emails an event can be attributed to. Commits
    carry two authors: the GitHub account (author.login) and the git author
    (commit.author.email), which may differ."""
    ids = set()
    author = (item.get("author") if kind == "commits" else item.get("user")) or {}
    login = author.get("login") or ""
    if login:
        ids.add(login.lower())
    emails = [author.get("email")]
    if kind == "commits":
        emails.append(((item.get("commit") or {}).get("author") or {}).get("email"))
    ids.update(e.lower() for e in emails if e)
    return ids


def _haystack(kind, item):
    if kind == "commits":
        return (item.get("commit") or {}).get("message", "").lower()
    if kind == "comments":
        return (item.get("body") or "").lower()
    labels = " ".join(l.get("name", "") for l in item.get("labels") or [])
    return ("%s %s %s" % (item.get("title", ""), item.get("body", ""), labels)).lower()


def _matches(terms, hay):
    return any(t.lower() in hay for t in terms)


def _split_terms(terms):
    """#<digits> terms pin one thread exactly; the rest match as text."""
    exact, subs = set(), []
    for t in terms:
        if t.startswith("#") and t[1:].isdigit():
            exact.add(t[1:])
        else:
            subs.append(t)
    return exact, subs


def _notified(repo, kind, item, terms, parent_cache):
    exact, subs = _split_terms(terms)
    if kind == "commits":
        # commits carry no thread number; a #N term meets commit text like any term
        return _matches(terms, _haystack(kind, item))
    if kind != "comments":
        if str(item.get("number", "")) in exact:
            return True
        return _matches(subs, _haystack(kind, item))
    if _matches(subs, _haystack(kind, item)):
        return True
    num = (item.get("issue_url") or "").rsplit("/", 1)[-1]
    if not num:
        return False
    if num in exact:
        return True
    # a comment matches when the issue under it does; the parent is fetched
    # once and cached as a lowercased haystack so filter edits re-match free
    if num not in parent_cache:
        status, body, _etag = fetch("repos/%s/issues/%s" % (repo, num), None)
        parent_cache[num] = ""
        if status == 200:
            try:
                parent_cache[num] = _haystack("issues", json.loads(body))
            except ValueError:
                pass
    return _matches(subs, parent_cache[num])


def poll_once(cfg, quiet=True):
    """One pass over every configured subscription; returns dispatches made."""
    st = util.read_json(_state_path(), {}) or {}
    node = cfg.get("node") or "node"
    subs = list(cfg.get("subscriptions") or [])
    ignores = {str(x).lower() for x in cfg.get("subscribe_ignore") or [] if x}
    # sessions may declare their own subscriptions on their registry entry; a session
    # can already run gh itself, so self-declaration adds convenience, not reach
    for e in registry.all():
        for spec in e.get("subscriptions") or []:
            subs.append({"repo": spec.get("repo", ""), "kinds": spec.get("kinds") or [],
                            "branch": spec.get("branch"), "to": e["key"]})
    # one fetch per (repo, kind); every target declared on it shares the result
    plan = {}
    for entry in subs:
        repo = entry.get("repo", "")
        branch = entry.get("branch") or "master"
        to = entry.get("to") or ""
        for kind in entry.get("kinds") or []:
            b = plan.setdefault((repo, kind, branch),
                                {"targets": [], "fresh": []})
            if to and to not in b["targets"]:
                b["targets"].append(to)
            for term in entry.get("filter") or []:
                if term not in b.setdefault("filter", []):
                    b["filter"].append(term)
    sent = 0
    for (repo, kind, branch), b in plan.items():
        rec = st.get(repo + "|" + kind) or {}
        parent_cache = rec.get("parent") or {}
        path = ENDPOINTS[kind].format(r=repo, branch=branch)
        status, body, etag = fetch(path, rec.get("etag"))
        if status == 304:
            continue
        if status >= 400:
            if not quiet:
                print("subscribe: %s %s -> HTTP %s" % (repo, kind, status))
            continue
        try:
            items = json.loads(body)
        except ValueError:
            continue
        # seen is a watermark of announced events, not transport dedup: a
        # subscription has no sender and no redelivery path, only re-observation
        seen = rec.get("seen") or []
        fresh = [(str(it.get(ID_FIELD[kind], "")), it) for it in items
                 if it.get(ID_FIELD[kind])]
        # the issues endpoint also lists PRs; the pulls kind owns those
        if kind == "issues":
            fresh = [(eid, it) for eid, it in fresh if "pull_request" not in it]
        fresh = [(eid, it) for eid, it in fresh if eid not in seen]
        for eid, it in fresh:
            if ignores and _author_ids(kind, it) & ignores:
                continue  # the subscriber's own activity, never announced
            if b.get("filter") and not _notified(repo, kind, it, b["filter"],
                                                 parent_cache):
                continue  # observed but not announced; still consumes the watermark
            msg = _msg({"repo": repo}, kind, eid, it, node)
            # force: the whole-message gate keys on content only, so each
            # target is dispatched separately; the per-recipient gate
            # (msg_id@key) is what keeps every target exactly-once
            for t in b["targets"]:
                recd = router.handle_message(dict(msg, to=t), cfg,
                                             quiet=quiet, force=True)
                if recd and recd.get("action") == "dispatch":
                    sent += 1
        st[repo + "|" + kind] = {"etag": etag or rec.get("etag"),
                                 "seen": ([eid for eid, _ in fresh] + seen)[:200],
                                 "parent": parent_cache,
                                 "ts": time.time()}
    util.write_json(_state_path(), st)
    return sent
