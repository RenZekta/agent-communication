import argparse, json, os, shutil, sys, time
from ac import config, endpoint, subscribe, inbox, logcarrier, registry, router, threads, util

def _api(cfg):
    return inbox.AgentMail(cfg)

def cmd_label(a):
    key = a.key or os.environ.get("AC_SESSION")
    if not key:
        sys.exit("need session key: --key K or AC_SESSION env (the session_id() seam)")
    e = registry.label(key, a.text, watch=a.watch, notes=a.notes,
                       share_with=a.share_with, wake=a.wake, subscriptions=_sub_specs(a.subscribe),
                       owner=a.owner, model=a.model)
    print("labeled %s @ %s" % (e["key"], e["updated"]))

def _sub_specs(specs):
    if not specs:
        return None
    out = []
    for spec in specs:
        repo_kinds, sep2, filt = spec.partition(";")
        repo, sep, kinds = repo_kinds.partition(":")
        if not sep:
            sys.exit("--subscribe wants repo:kind[,kind...]")
        entry = {"repo": repo.strip(),
                 "kinds": [k.strip() for k in kinds.split(",") if k.strip()]}
        if sep2 and filt.strip():
            entry["filter"] = [f.strip() for f in filt.split(",") if f.strip()]
        out.append(entry)
    return out

def cmd_find(a):
    owner = getattr(a, "owner", None)
    entries = (registry.subsessions(owner) if owner
               else registry.find(since_days=a.since, match=a.match, key=a.key))
    for e in entries:
        w = " [watch: %s]" % e["watching_for"] if e.get("watching_for") else ""
        print("%s | %s | %s%s" % (e["key"], e.get("updated", "")[:10], e.get("label", ""), w))

def cmd_prune(a):
    r = registry.prune(a.days)
    t = threads.prune(a.days)
    print("registry pruned:", ", ".join(r) or "none")
    print("threads pruned:", ", ".join(t) or "none")

def cmd_forget(a):
    gone = registry.forget(a.key)
    freed = threads.unbind(a.key)
    mailbox = os.path.join(util.state_dir(), "inbox", a.key)
    had_mailbox = os.path.isdir(mailbox)
    if had_mailbox:
        shutil.rmtree(mailbox)
    print("forgot %s: entry=%s threads=%s mailbox=%s"
          % (a.key, gone, freed or "none", had_mailbox))

def cmd_subscribe(a):
    cfg = config.load()
    if not cfg.get("subscriptions"):
        sys.exit("no subscriptions entries in config")
    while True:
        n = subscribe.poll_once(cfg, quiet=not a.verbose)
        print("subscribe: %d dispatch(es)" % n)
        if not a.loop:
            break
        time.sleep(a.interval)

def cmd_threads(a):
    for tid, rec in threads.all_binds().items():
        print(tid, "->", rec["key"], rec["bound_at"])

def cmd_send(a):
    cfg = config.load(a.config)
    text = a.text if a.text is not None else sys.stdin.read()
    from ac import addr, peers
    _key, _node = addr.parse(a.to or "")
    if a.to and not ("://" in a.to) and (getattr(a, "session", False) or _node or registry.get(_key)):
        # session address (local key or key@node): DM, not email
        tid = a.thread
        src = a.fr or "cli"  # session mail, not the owner mailbox identity
        if a.fr and peers.own_node(cfg) and "@" not in a.fr:
            src = "%s@%s" % (a.fr, peers.own_node(cfg))
        if _node and _node != peers.own_node(cfg):
            if a.key and not tid:
                import uuid as _u; tid = str(_u.uuid4()); threads.bind(tid, a.key)
            ok, receipt = peers.send_to(a.to, src, a.subject or "", text, cfg, thread=tid)
            print("sent %s :: %s" % (a.to, json.dumps(receipt)))
            if not ok:
                sys.exit(1)
            return
        rec = router.handle_message({"from_addr": src, "subject": a.subject or "",
                                     "body": text, "thread_id": tid, "to": _key},
                                    cfg, quiet=False)
        if rec is None:
            print("duplicate (already processed)")
        elif rec["action"] != "dispatch":
            sys.exit(1)
        return
    if a.to and "://" in a.to:
        tid, data = endpoint.send(cfg, a.to, a.fr or cfg.get("owner_address", ""),
                                  a.subject or "", text, key=a.key)
        print("sent; thread=%s%s :: %s" % (tid,
              (" bound->" + a.key) if (a.key and tid) else "", json.dumps(data)))
        return
    api = _api(cfg)
    inbox_name = a.inbox or cfg["inboxes"][0]
    if a.reply:
        r = api.reply(inbox_name, a.reply, text)
        print("replied thread %s" % (a.reply,))
        return
    if not a.to:
        sys.exit("--to required unless --reply")
    subject = a.subject or ""
    if a.key:
        subject = "[r:%s] %s" % (a.key, subject)
    if a.tag:
        subject = "%s %s" % (a.tag, subject)
    r = api.send(inbox_name, a.fr or inbox_name, a.to, subject, text)
    tid = r.get("thread_id") or r.get("id")
    if a.key and tid:
        threads.bind(tid, a.key)
    print("sent; thread=%s%s" % (tid, (" bound->" + a.key) if (a.key and tid) else ""))

def cmd_endpoint(a):
    endpoint.serve(bind=a.bind, port=a.port, config_path=a.config, quiet=a.quiet)

def cmd_bind(a):
    from ac import threads
    threads.bind(a.thread, a.key)
    print("bound thread %s -> session %s" % (a.thread, a.key))

def cmd_group(a):
    from ac import registry
    registry.label(a.key, a.desc, members=a.members)
    print("group %s = %s" % (a.key, ", ".join(a.members)))

def cmd_peers(a):
    from ac import peers
    cfg = config.load(a.config)
    nodes = (cfg.get("tailnet") or {}).get("peers") or {}
    if not nodes:
        print("no peers configured")
        return
    for node in sorted(nodes):
        rows, err = peers.roster(node, cfg)
        if err:
            print("%s :: unreachable (%s)" % (node, err))
        else:
            print("%s :: %d session(s)" % (node, len(rows)))
            for e in rows:
                extra = " members=" + ",".join(e["members"]) if e.get("members") else ""
                print("  %s@%s :: %s%s" % (e.get("key"), node, e.get("label", ""), extra))

def cmd_reclassify(a):
    cfg = config.load(a.config)
    rec = None
    for r in reversed(router.recent("quarantine.jsonl", 1000)):
        if r.get("msg_id") == a.msg_id:
            rec = r
            break
    if rec is None:
        sys.exit("msg_id %s not in quarantine" % a.msg_id)
    m = {"from_addr": rec.get("from", ""), "subject": rec.get("subject", ""),
         "body": rec.get("body", ""), "thread_id": a.thread or rec.get("thread_id")}
    out = router.handle_message(m, cfg, force=True)
    print(json.dumps(out))

def cmd_logpush(a):
    print(json.dumps(logcarrier.publish(config.load(a.config))))

def cmd_logboard(a):
    from ac import router
    cfg = config.load(a.config)
    evs = logcarrier.remote_events(cfg)
    evs.sort(key=lambda e: e.get("ts", "") or "0000", reverse=True)
    nodes = {}
    for e in evs:
        nodes[e.get("node", "local")] = nodes.get(e.get("node", "local"), 0) + 1
    print("== nodes (%d) ==" % len(nodes))
    for n, c in sorted(nodes.items()):
        print("  %-20s %d events" % (n, c))
    print("== recent (all nodes, as reported) ==")
    for e in evs[:a.n]:
        print("  %s %-14s %-10s %-22s %s%s" % ((e.get("ts") or "")[:19], e.get("node", ""),
              e.get("kind", ""), "%s %s" % (e.get("action", ""), e.get("detail", "")),
              (" <- " + e.get("from", "")) if e.get("from") else "",
              (" wake=" + e["wake"]) if e.get("wake") else ""))

def cmd_board(a):
    from ac import router
    cfg = config.load(a.config)
    print("== sessions ==")
    for e in registry.all():
        wk = e.get("wake", "paste")
        print("  %-12s %-28s wake=%s%s" % (e["key"], e.get("label", "")[:28], wk,
              " [watch]" if e.get("watching_for") else ""))
    print("== threads ==")
    for tid, rec in threads.all_binds().items():
        print("  %s -> %s" % (tid[:18], rec["key"]))
    print("== recent dispatches ==")
    for r in router.recent("dispatch_log.jsonl", a.n):
        w = r.get("wake")
        ws = "" if w is None else (" wake=ok" if w.get("ok") else " wake=FAILED")
        print("  %s %s -> %s%s" % (r["msg_id"][:8], r["action"], r["detail"], ws))
    q = router.recent("quarantine.jsonl", a.n)
    if q:
        print("== recent quarantine ==")
        for r in q:
            print("  %s %s (%s)" % (r["msg_id"][:8], r.get("from", "")[:30], r["detail"]))

def cmd_check(a):
    import json, urllib.error, urllib.request
    cfg = config.load(a.config)
    base_url = cfg.get("api_base", "").rstrip("/")
    probe = base_url + ("/inboxes" if base_url.endswith("/v0") else "/v0/inboxes")
    req = urllib.request.Request(probe, headers={"User-Agent": "agent-communication-check"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            print("api_base reachable (HTTP %d) - auth not tested" % r.status)
    except urllib.error.HTTPError as e:
        body = e.read()[:120].decode(errors="replace")
        if e.code == 403 and "CloudFront" in body:
            print("BLOCKED at CDN edge (HTTP 403 from CloudFront, not the API).",
                  "The API host refuses this machine's source IP (both regional edges may block).",
                  "Fix: route via HTTPS_PROXY, or reach the API from another exit (e.g. a tailnet peer).", sep="\n")
        elif e.code in (401, 403):
            print("reachable; auth-level rejection (expected without a key): HTTP %d" % e.code)
        else:
            print("HTTP %d: %s" % (e.code, body))
    except Exception as e:
        print("unreachable:", type(e).__name__, e)

def cmd_send_git(a):
    from ac import gitcarrier
    ch = gitcarrier.GitChannel(a.remote, a.local)
    mid = ch.send(a.subject, a.text if a.text is not None else sys.stdin.read(),
                  a.fr or "space@unknown", a.thread)
    print("sent via git carrier; msg_id=%s" % mid)

def cmd_poll_git(a):
    from ac import config, gitcarrier, router
    cfg = config.load(a.config)
    channels = cfg.get("git_channels", [])
    if a.remote:
        channels = [{"remote": a.remote, "local": a.local or "/tmp/ac-git-oneoff"}]
    total = 0
    for c in channels:
        ch = gitcarrier.GitChannel(c["remote"], c["local"])
        for m in ch.new_messages():
            if router.handle_message(m, cfg, quiet=a.quiet):
                total += 1
    print("processed %d new git-carrier message(s)" % total)

def cmd_poll(a):
    cfg = config.load(a.config)
    if a.inbox:
        cfg["inboxes"] = [a.inbox]
    n = router.poll_once(cfg, _api(cfg), quiet=a.quiet)
    if cfg.get("log_repo", {}).get("remote"):
        try:  # board freshness: best-effort, never break the poll loop
            logcarrier.publish(cfg, quiet=True)
        except Exception:
            pass
    print("processed %d new message(s)" % n)

def main():
    p = argparse.ArgumentParser(prog="ac", description="agent-communication core")
    p.add_argument("--config", help="path to config.json")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("label", help="(re)label a session")
    s.add_argument("text")
    s.add_argument("--key"); s.add_argument("--watch")
    s.add_argument("--notes"); s.add_argument("--share-with", action="append", help="CC: mail routed to this session is also delivered to these keys/addresses")
    s.add_argument("--wake", choices=["paste", "inbox", "relay", "headless"])
    s.add_argument("--owner", help="mark this entry a subsession owned by the key: private to its owner")
    s.add_argument("--model", help="subsession model metadata; the owning harness acts on it, the router does not")
    s.add_argument("--subscribe", action="append",
                   help="session-declared GitHub subscription, repo:kind[,kind...][;term,term...]; #N pins one thread; repeatable")
    s.set_defaults(fn=cmd_label)
    s = sub.add_parser("find", help="capped registry projections")
    s.add_argument("--since", type=int, help="days"); s.add_argument("--match"); s.add_argument("--key")
    s.add_argument("--owner", help="list only the subsessions owned by this key")
    s.set_defaults(fn=cmd_find)
    s = sub.add_parser("prune")
    s.add_argument("--days", type=int, default=30); s.set_defaults(fn=cmd_prune)
    s = sub.add_parser("forget", help="drop a session's address: entry, mailbox, thread binds")
    s.add_argument("key"); s.set_defaults(fn=cmd_forget)
    s = sub.add_parser("subscribe", help="poll configured GitHub subscriptions for new events")
    s.add_argument("--loop", action="store_true"); s.add_argument("--interval", type=int, default=120)
    s.add_argument("--verbose", action="store_true"); s.set_defaults(fn=cmd_subscribe)
    s = sub.add_parser("bind", help="bind a thread to a session key (fallback router resolution step)")
    s.add_argument("--thread", required=True)
    s.add_argument("--key", required=True)
    s.set_defaults(fn=cmd_bind)
    s = sub.add_parser("group", help="named fan-out address: traffic routed to GROUP is delivered to every MEMBER (key or key@node)")
    s.add_argument("key")
    s.add_argument("desc")
    s.add_argument("members", nargs="+")
    s.set_defaults(fn=cmd_group)
    s = sub.add_parser("peers", help="fetch every configured peer session roster")
    s.set_defaults(fn=cmd_peers)
    s = sub.add_parser("reclassify", help="re-route a quarantined message after binding a thread")
    s.add_argument("msg_id")
    s.add_argument("--thread", help="override thread when the message had none")
    s.set_defaults(fn=cmd_reclassify)
    s = sub.add_parser("threads", help="show thread binds")
    s.set_defaults(fn=cmd_threads)
    s = sub.add_parser("send", help="outbound via send path (tags + thread bind)")
    s.add_argument("--to"); s.add_argument("--subject", default=""); s.add_argument("--text")
    s.add_argument("--reply", help="thread_id - uses messages/reply to preserve thread")
    s.add_argument("--inbox"); s.add_argument("--fr"); s.add_argument("--key", help="own session key -> [r:] tag + bind")
    s.add_argument("--thread", help="existing thread id to carry on a session DM")
    s.add_argument("--session", action="store_true", help="treat --to strictly as a session key (never falls back to email)")
    s.add_argument("--tag", help="raw subject tag passthrough"); s.set_defaults(fn=cmd_send)
    s = sub.add_parser("send-git", help="send over a shared git repo carrier")
    s.add_argument("--remote", required=True); s.add_argument("--local", required=True)
    s.add_argument("--subject", default=""); s.add_argument("--text")
    s.add_argument("--fr"); s.add_argument("--thread")
    s.set_defaults(fn=cmd_send_git)
    s = sub.add_parser("poll-git", help="pull configured git channels into the router")
    s.add_argument("--remote"); s.add_argument("--local"); s.add_argument("--quiet", action="store_true")
    s.set_defaults(fn=cmd_poll_git)
    s = sub.add_parser("endpoint", help="tailnet carrier: HTTP inbox, trust via tailscale whois")
    s.add_argument("--bind", default="100.114.243.49")
    s.add_argument("--port", type=int, default=9310)
    s.add_argument("--quiet", action="store_true")
    s.set_defaults(fn=cmd_endpoint)
    s = sub.add_parser("logpush", help="publish redacted ledger events to the shared log repo")
    s.set_defaults(fn=cmd_logpush)
    s = sub.add_parser("logboard", help="merged board view of every node's reported events")
    s.add_argument("-n", type=int, default=15)
    s.set_defaults(fn=cmd_logboard)
    s = sub.add_parser("board", help="one-screen state view: sessions, threads, dispatches, quarantine")
    s.add_argument("-n", type=int, default=8, help="rows per section")
    s.set_defaults(fn=cmd_board)
    s = sub.add_parser("check", help="diagnose API reachability (no auth, no quota)")
    s.set_defaults(fn=cmd_check)
    s = sub.add_parser("poll", help="one routing pass (reads are free)")
    s.add_argument("--once", action="store_true"); s.add_argument("--inbox"); s.add_argument("--quiet")
    s.set_defaults(fn=cmd_poll)
    a = p.parse_args()
    a.fn(a)

if __name__ == "__main__":
    main()
