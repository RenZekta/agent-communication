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

# when the API host is blocked (see Operations): shared git repo as carrier —
# works from exits where api.agentmail.to returns edge 403s
python3 -m ac.cli send-git --remote https://github.com/you/ac-peer1.git --local ~/.routing/ac/git/peer1 --subject "test loop" --text "hello" --thread T1
python3 -m ac.cli poll-git           # pull all configured git_channels through the same router
```

## Layout

- `ac/` core: `envelope` (content-hash msg_id, tag parse/strip), `registry`, `threads` (thread→session bind), `trust` (claim validation), `router` (match priority), `inbox` (AgentMail API), `cli`
- `scripts/` thin shells — the only surface agents/skills touch: `label.sh`, `find.sh`, `send.sh`, `poll.sh`, `prune.sh`
- `state/` runtime (gitignored): processed msg ids, thread binds, dispatch log; registry lives in `$AC_STATE_DIR` (default `~/.routing/ac`), so the repo stays shareable

## Trust rule (enforced in `ac/trust.py`)

Key/handle claims honored only from: bound thread, owner address (`[r:]`), or allowlisted peer + valid handle. Everything else -> quarantine. Dispatch strips tags and frames mail as quoted data; agents never re-derive identity from body claims.

## Carriers

- **email (AgentMail)** — primary; universal, strangers possible, thread ids native.
- **git repo** — pairwise channel: repo per relationship, its collaborator list *is* the allowlist. One JSON file per message under `messages/<thread>/<msg_id>.json`; writers only add disjoint, content-hash-named files, so conflicts are structurally impossible (proven by `test_double_writer_no_conflict`); push is compare-and-swap with rebase retry. No push notifications → poll like mail. `from_addr` inside the file is a claim; `trust.py` decides, same as any channel.
- Same content-hash `msg_id` across carriers ⇒ a message delivered twice over two transports lands exactly once (reconciliation, not replication).

## Operations notes

- `scripts/` + `python3 -m ac.cli check` — API reachability diagnosis. Known real-world case: `api.agentmail.to` (and `api.agentmail.eu`) can return CloudFront HTML-403 for some source IPs/regions — the CDN refuses before the API sees the request. The client is proxy-aware: set `HTTPS_PROXY`; alternatively poll/send from a machine with an allowed exit and pull results over the tailnet.
- Personal config lives OUTSIDE the repo (`~/.routing/ac/config.json`); `config.json` in-repo is gitignored. API keys never enter the repo.

## Tests

`tests/run_tests.sh` — offline, no network, no account.
