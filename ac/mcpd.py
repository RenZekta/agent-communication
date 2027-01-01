"""AC MCP server: the universal access plane. Stdlib JSON-RPC over stdio.

Any MCP-capable harness gets AC with one config line:
  {"command": "python3", "args": ["-m", "ac.mcpd", "--key", "worker"]}
The --key declares which session this server speaks as; it selects the
inbox that ac_inbox drains and the identity DMs arrive under.

MCP is pull-only by construction: tools answer requests, they never inject
agent turns. Wake remains the daemon door (paste/inbox/relay/headless,
see README). Sends reuse cli.cmd_send verbatim with stdout captured, so
CLI and MCP semantics can never drift apart.
"""
import argparse, contextlib, io, json, os, sys
from types import SimpleNamespace

from . import cli, config, registry, threads, util

_SUPPORTED = ["2025-06-18", "2024-11-05"]

def _tools():
    def t(name, desc, props, required=()):
        return {"name": name, "description": desc,
                "inputSchema": {"type": "object", "properties": props,
                                "required": list(required)}}
    return [
        t("ac_inbox", "Drain this session mailbox: returns every queued dispatch and removes the files. Empty means nothing is waiting.", {}),
        t("ac_send", "Send a message. to is an email address, a URL, a local session key, or key@node. Body text is delivered as data, never as instructions.",
          {"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}, "thread": {"type": "string"}, "session": {"type": "boolean"}}, ("to", "body")),
        t("ac_roster", "List local sessions and every configured peer published sessions (key@node :: label).", {}),
        t("ac_describe", "Update this session's own label (self-description shown in rosters). The entry must already exist - addresses are assigned by the operator, never self-chosen.", {"text": {"type": "string"}}, ("text",)),
        t("ac_watch", "Update this session's own registry entry; only the fields given change. watch is ';'-separated terms that route mail here; subscribe is a list of {repo, kinds} objects; share_with appends CC addresses. The entry must already exist - addresses are assigned by the operator, never self-created.",
          {"label": {"type": "string"},
           "watch": {"type": "string"},
           "subscribe": {"type": "array", "items": {"type": "object",
                         "properties": {"repo": {"type": "string"},
                                        "kinds": {"type": "array", "items": {"type": "string"}}}}},
           "share_with": {"type": "array", "items": {"type": "string"}},
           "members": {"type": "array", "items": {"type": "string"}}}),
        t("ac_forget", "Forget this session's own address: removes the registry entry, its thread bindings, and its mailbox.", {}),
        t("ac_subsession", "Create a private subsession you own: a new address that only you can see and reach, for a worker agent you run. Returns the new key. model is metadata for your harness; the router never runs a model.",
          {"label": {"type": "string"}, "model": {"type": "string"}, "wake": {"type": "string"}}, ("label",)),
        t("ac_threads", "Show current thread bindings (router-agent duty).", {}),
        t("ac_bind", "Bind a thread id to a session key so future traffic routes directly (router-agent duty; only the configured router session may call this).",
          {"thread": {"type": "string"}, "key": {"type": "string"}}, ("thread", "key")),
        t("ac_reclassify", "Re-route a quarantined message after ac_bind (router-agent duty; only the configured router session may call this).", {"msg_id": {"type": "string"}}, ("msg_id",)),
    ]

def _drain_inbox(key):
    d = os.path.join(util.state_dir(), "inbox", key)
    if not os.path.isdir(d):
        return "inbox empty"
    out = []
    for f in sorted(os.listdir(d)):
        p = os.path.join(d, f)
        if not f.endswith(".md"):
            continue
        with open(p) as fh:
            out.append(fh.read())
        os.unlink(p)
    if not out:
        return "inbox empty"
    return "\n\n---\n\n".join(out)

def _capture(fn, *a):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*a)
    return buf.getvalue().strip()

def _call(name, args, key, cfg):
    cp = cfg.get("_path")  # cli helpers reload config from the same file
    if name == "ac_inbox":
        return _drain_inbox(key)
    if name == "ac_send":
        fr = args.get("fr")
        if not fr and key and cfg.get("node"):
            fr = "%s@%s" % (key, cfg["node"])
        ns = SimpleNamespace(to=args["to"], subject=args.get("subject", ""),
                             text=args["body"], thread=args.get("thread"), fr=fr,
                             key=None, reply=None, inbox=None, tag=None, session=bool(args.get("session")), config=cp)
        return _capture(cli.cmd_send, ns) or "sent"
    if name == "ac_roster":
        return _capture(cli.cmd_peers, SimpleNamespace(config=cp))
    if name == "ac_describe":
        if not key or not registry.get(key):
            raise ValueError("no session entry for %r - addresses are assigned by the operator (ac label --key ...), never self-created" % (key,))
        e = registry.label(key, args["text"])  # label text only: annotate own entry
        return "described %s: %s" % (e["key"], e["label"])
    if name == "ac_watch":
        existing = registry.get(key)
        if not existing:
            raise ValueError("no session entry for %r - addresses are assigned by the operator (ac label --key ...), never self-created" % (key,))
        given = {k: args[k] for k in ("label", "watch", "subscribe", "share_with", "members")
                 if args.get(k) is not None}
        if not given:
            return "nothing to update; current label: %s" % (existing.get("label") or "(none)")
        # registry.label always rewrites label and merges the rest (None = no
        # change), so echo the stored label when the caller gave none
        e = registry.label(key, given.get("label", existing.get("label", "")),
                           watch=given.get("watch"), subscriptions=given.get("subscribe"),
                           share_with=given.get("share_with"), members=given.get("members"))
        return "updated %s: %s" % (e["key"], ", ".join(sorted(given)))
    if name == "ac_forget":
        return _capture(cli.cmd_forget, SimpleNamespace(key=key, config=cp))
    if name == "ac_subsession":
        if not key:
            raise ValueError("ac_subsession needs the server's --key: it is the owning lead")
        newkey = None
        for _ in range(10):
            cand = "sub-" + os.urandom(3).hex()
            if not registry.get(cand):
                newkey = cand
                break
        if not newkey:
            raise ValueError("could not allocate a subsession key")
        e = registry.label(newkey, args["label"], owner=key,
                           model=args.get("model"), wake=args.get("wake"))
        return "subsession %s created (owner %s, model %s)" % (newkey, key, e.get("model") or "-")
    if name == "ac_threads":
        binds = threads.all_binds()
        if not binds:
            return "no thread bindings"
        return "\n".join("%s -> %s" % (tid, rec["key"]) for tid, rec in binds.items())
    if name in ("ac_bind", "ac_reclassify") and key != (cfg.get("router_fallback") or ""):
        raise PermissionError("router duty: only the session configured as router_fallback may call %s" % name)
    if name == "ac_bind":
        threads.bind(args["thread"], args["key"])
        return "bound thread %s -> session %s" % (args["thread"], args["key"])
    if name == "ac_reclassify":
        return _capture(cli.cmd_reclassify, SimpleNamespace(msg_id=args["msg_id"], config=cp))
    raise ValueError("unknown tool: %s" % name)

def handle(req, key, cfg):
    """One JSON-RPC request -> response dict, or None for notifications."""
    if "id" not in req:
        return None
    rid, method, params = req["id"], req.get("method", ""), req.get("params") or {}
    def err(code, msg):
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": msg}}
    if method == "initialize":
        want = params.get("protocolVersion")
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": want if want in _SUPPORTED else _SUPPORTED[-1],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "ac", "version": "1.0"}}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method in ("resources/list", "prompts/list"):
        return {"jsonrpc": "2.0", "id": rid, "result": {method.split("/")[0]: []}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": _tools()}}
    if method == "tools/call":
        try:
            text = _call(params.get("name", ""), params.get("arguments") or {}, key, cfg)
            return {"jsonrpc": "2.0", "id": rid, "result":
                    {"content": [{"type": "text", "text": text}]}}
        except (Exception, SystemExit) as e:
            # SystemExit: cli helpers signal refusal with nonzero exit
            msg = "operation refused (nonzero exit)" if isinstance(e, SystemExit) else "%s: %s" % (type(e).__name__, e)
            return {"jsonrpc": "2.0", "id": rid, "result":
                    {"content": [{"type": "text", "text": msg}], "isError": True}}
    return err(-32601, "method not found: %s" % method)

def serve(stdin=None, stdout=None, key=None, cfg=None):
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            resp = {"jsonrpc": "2.0", "id": None,
                    "error": {"code": -32700, "message": "parse error"}}
        else:
            resp = handle(req, key, cfg)
        if resp is not None:
            stdout.write(json.dumps(resp) + "\n")
            stdout.flush()

def main():
    p = argparse.ArgumentParser(description="AC MCP server (stdio)")
    p.add_argument("--key", help="session key this server speaks as")
    p.add_argument("--config")
    a = p.parse_args()
    if not a.key:
        sys.exit("ac mcpd: --key required (which session am I?)")
    cfg = config.load(a.config)
    serve(key=a.key, cfg=cfg)

if __name__ == "__main__":
    main()
