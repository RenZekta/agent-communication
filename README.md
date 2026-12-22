# agent-communication

Harness-agnostic message routing over AgentMail + tailnet — Tier-0/1 implementation of the AgentMail Router Agent design (vault note: `Current-Projects/AgentMail-RouterAgent.md`; condensed copy in `docs/DESIGN.md`).

The protocol (envelope, thread binding, registry, trust rules) is files + JSON + stdlib Python — no harness coupling. Harness seams are three functions only: `wake()`, `session_id()`, `search()`. Today's `wake()` is Tier 0: the router prints paste-ready dispatch lines.

## Quickstart

```bash
cp config.example.json config.json   # gitignored; or ~/.routing/ac/config.json
scripts/label.sh "wip: registry" --watch "invoice from acme" --handle tester --share-with alice@example.com
scripts/find.sh --match invoice
scripts/send.sh --to peer@agentmail.to --subject "test loop" --text "hello" --key tester
scripts/poll.sh --once               # read unread, classify, print dispatch lines (reads are free)
```

## Layout

- `ac/` core: `envelope` (content-hash msg_id, tag parse/strip), `registry`, `threads` (thread→session bind), `trust` (claim validation), `router` (match priority), `inbox` (AgentMail API), `cli`
- `scripts/` thin shells — the only surface agents/skills touch: `label.sh`, `find.sh`, `send.sh`, `poll.sh`, `prune.sh`
- `state/` runtime (gitignored): processed msg ids, thread binds, dispatch log; registry lives in `$AC_STATE_DIR` (default `~/.routing/ac`), so the repo stays shareable

## Trust rule (enforced in `ac/trust.py`)

Key/handle claims honored only from: bound thread, owner address (`[r:]`), or allowlisted peer + valid handle. Everything else -> quarantine. Dispatch strips tags and frames mail as quoted data; agents never re-derive identity from body claims.

## Operations notes

- `scripts/` + `python3 -m ac.cli check` — API reachability diagnosis. Known real-world case: `api.agentmail.to` (and `api.agentmail.eu`) can return CloudFront HTML-403 for some source IPs/regions — the CDN refuses before the API sees the request. The client is proxy-aware: set `HTTPS_PROXY`; alternatively poll/send from a machine with an allowed exit and pull results over the tailnet.
- Personal config lives OUTSIDE the repo (`~/.routing/ac/config.json`); `config.json` in-repo is gitignored. API keys never enter the repo.

## Tests

`tests/run_tests.sh` — offline, no network, no account.
