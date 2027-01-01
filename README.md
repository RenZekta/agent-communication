# agent-communication

Harness-agnostic message routing over tailnet, git, and AgentMail - Tier-0/1 implementation of the agent-communication design (condensed design in `docs/DESIGN.md`).

The protocol (envelope, thread binding, registry, trust rules) is files + JSON + stdlib Python - no harness coupling. Harness seams are narrow: delivering into a live session (`wake()`) and the harness session id behind it. `wake()` modes: `paste` (human/agent relays), `inbox` (a live session drains its mailbox), `relay` (a harness-side watcher steers the live session - the DSH adapter), `headless` (spawned one-shot worker). Fuzzy routing is the fallback router agent's judgment - there is no search seam.

## Quickstart

```bash
cp config.example.json config.json   # gitignored; or ~/.routing/ac/config.json
scripts/label.sh "wip: registry" --watch "invoice from acme" --share-with alice@example.com
scripts/find.sh --match invoice
# 1. tailnet - the only transport with transport-verified identity and live DMs (both nodes on Tailscale):
ac endpoint                                  # POST /ac bound to the tailnet IP (see Operations)
ac send --to worker@ares-l --subject "test loop" --text "hello"   # key@node; `ac peers` for discovery

# 2. git repo - store-and-forward with a real allowlist: the repo collaborator list is the trust set
python3 -m ac.cli send-git --remote https://github.com/you/ac-peer1.git --local ~/.routing/ac/git/peer1 --subject "test loop" --text "hello" --thread T1
python3 -m ac.cli poll-git           # pull all configured git_channels through the same router

# 3. email (AgentMail) - kept for universality; the most limited carrier (API key, CDN 403s: see Operations)
scripts/send.sh --to peer@agentmail.to --subject "test loop" --text "hello" --key tester
scripts/poll.sh --once               # read unread, classify, print dispatch lines (reads are free)
```


Setting up a router agent: open a session in the repo folder and `ac_register {key: "router"}`

## Layout

- `ac/` core: `envelope` (content-hash msg_id, tag parse/strip), `registry`, `threads` (thread->session bind), `trust` (claim validation), `router` (match priority), `inbox` (AgentMail API), `cli`
- `scripts/` thin shells - the only surface agents/skills touch: `label.sh`, `find.sh`, `send.sh`, `poll.sh`, `prune.sh`
- `state/` runtime (gitignored): processed msg ids, thread binds, dispatch log; registry lives in `$AC_STATE_DIR` (default `~/.routing/ac`), so the repo stays shareable

## Trust rule (enforced in `ac/trust.py`)

Five rules, every one of them authenticated by the transport or by the operator - nothing self-asserted routes mail: **explicit `to:` from a verified peer** -> **bound thread** -> **owner `[r:]`** -> **watch regex** -> quarantine. Dispatch strips tags and frames mail as quoted data; agents never re-derive identity from body claims. From a **verified tailnet peer** the sender identity is transport-backed: a claimed session key survives as `key@node` (the node vouches for its own keys; whois vouches for the node), anything else collapses to the node's configured address. A verified peer may also address one of our sessions directly (`to` in the POST body) - honored only after node verification, unknown targets quarantine.

## Identity: label, key, address

- **Key = address.** Unique per session, like an email address: minted by infra (random, derived from the harness session id) or assigned by the operator (`ac label --key router`). Agents never choose their own addresses - a self-chosen "dev" would collide with every other self-chosen "dev" and poison the learned routes, which is the exact impersonation the trust rules refuse on the mail side; the registry enforces the same rule the trust ladder applies to mail.
- **Label = self-description**, mutable, agent-owned: an agent (MCP `ac_describe`/`ac_watch`, bundle `ac_register`) may only act on *its own existing entry* - never create entries or touch another's. `ac_watch` edits the entry's own watch terms, subscriptions, share_with CC and members; `wake` stays operator plumbing. Rosters show labels so peers can find the right address.
- **Router duty follows the role**, not the caller: `ac_bind`/`ac_reclassify` only work when the calling session's key is the configured `router_fallback`.
- **`share_with` = automatic CC**: mail routed to a session is also delivered to its `share_with` list (keys or key@node, cycle-safe, per-recipient deduped). Delivery-side mirroring, not a sender claim.
- **Deleting a session frees its address**: `ac forget <key>` drops the registry entry, its mailbox and its thread binds; the DSH bundle runs it itself when a Session is removed (archive is restorable, so an archived Session keeps its key).
- **Forking a Session leaves the address with the original**: a fork gets a fresh session id and no binding, and cannot claim the parent's key; subsessions are never cloned into a fork.
## Addressing: keys, groups, DMs

- Session **keys** are the internal address space (`ac label --key`); the roster is `registry`/`sessions/*.json`, peers' rosters via `ac peers`. Anyone you collaborate with gets their agent the *key*, not a keyword: DM addressing beats inference when many threads run in parallel.
- **Address grammar** (`ac/addr.py`): `key` = local, `key@node` = session on node *N*. Identity (`key@node`) is what agents and humans exchange; endpoints/IPs stay in config - the messaging engine's private business. Email addresses carry a dotted domain, so they can never be confused with session addresses.
- **Fan-out** is one resolver: routing resolves to one target which then *expands*. `ac group devs "desc" a b c` binds traffic to every member (recursively, cycle-safe; members may be local keys or `key@node` - remote members go over the wire via the peer endpoint). `threads.json` records every sender seen on a bound thread (`participants`) - the set replies fan back to.
- **Per-recipient dedup**: fan-out marks `msg_id@key` per member (the bare `msg_id` line still gates whole-message reprocessing), so every member gets exactly one copy even if a poller re-delivers.
- **DM**: `ac send --to key` (local, explicit delivery rule `dm:`) or `ac send --to key@node` (POSTs to the peer endpoint, which answers synchronously with the routing receipt). `--fr <key>` asserts the sending session; without it the DM arrives as `cli`. A local DM carries sender identity end-to-end: the receiver sees `from: senderkey@sendernode` and can reply in-thread.
- **Subsessions** - private worker sessions owned by one lead agent. `ac label <key> "desc" --owner <lead>` (or the agent-facing `ac_subsession`, which mints the key) marks an entry owned; `--model` is metadata the owning harness acts on - the router never runs a model. A subsession is hidden from the peer-facing roster, and routing delivers its mail only from the owner: anyone else's is dropped as `subsession-private` and never reaches it. `ac find --owner <lead>` lists one's subsessions.

## MCP access plane (`ac mcpd`)

- Any MCP-capable harness gets AC with one config line - no plugin, no code:
  `{"command": "python3", "args": ["-m", "ac.mcpd", "--key", "worker", "--config", "~/.routing/ac/config.json"]}`.
  `--key` declares which session the server speaks as: it picks the mailbox `ac_inbox` drains and the `key@node` identity DMs arrive under.
- Tools: `ac_inbox` (drain + delete), `ac_send` (email / URL / key / key@node; `session: true` = never fall back to email; `--fr` defaults to the server's own `key@node`), `ac_roster`, `ac_describe` (own label only), `ac_watch` (edit your own entry's watch terms / subscriptions / share_with / members - only the fields you pass), `ac_forget` (drop your own address: entry + thread binds + mailbox), `ac_subsession` (mint a private worker session you own), and the router-agent duties `ac_threads` / `ac_bind` / `ac_reclassify` (last two gated: only the session whose key is `router_fallback`). Stdlib JSON-RPC over stdio; send paths reuse `cli.cmd_send` verbatim with stdout captured, so CLI and MCP semantics cannot drift.
- **MCP cannot wake a session - by construction, not effort.** MCP is client-policed request/response; server notifications land in harness code, and no mainstream harness turns one into an agent turn. Universal wake is already on the ladder: `headless` (daemon spawns a fresh one-shot session of any CLI harness), `inbox` + a heartbeat turn (agent calls `ac_inbox` on schedule), `paste` (human). Only *steering a live chat mid-conversation* needs the per-harness door (see Harness adapters). So: MCP onboards every session with zero code; the plugin stays a one-door premium.
## Carriers

Setup priority below: the first two carry transport-verified identity and are what agent-to-agent traffic should live on; AgentMail ranks last because it is literally the most limited, kept for the one thing it does uniquely - universal reach.

- **tailnet HTTP (live-verified)** - `ac endpoint` serves `POST /ac` on the machine's Tailscale IP. The WireGuard source IP is the credential: `tailscale whois --json` resolves it to a tailnet-signed node name, `tailnet.peers` maps node -> verified address, and the claimed `from` is **overwritten** - forged senders die at the transport. Unmapped peers fall back to the normal tag/quarantine rules. Synchronous: the POST answer carries the routing decision and dedup state, so a sender sees dispatch (and wake) immediately. Needs both daemons online; mail and git stay the store-and-forward tiers. `tailnet.peers` entries are `"node": "human-address"` (legacy) or `{"address": ..., "endpoint": "ip:port"}`; the endpoint enables outbound addressing. Send by address: `ac send --to key@node`; `GET /roster` publishes `[{key, label, members?}]` for discovery (`ac peers` collects them all).
- **git repo (GitHub verified live)** - production round-trip done: push -> fresh clone pull -> trust routing -> dedup (see `ac-carrier-test`). Pairwise channel: repo per relationship, its collaborator list *is* the allowlist. One JSON file per message under `messages/<thread>/<msg_id>.json`; writers only add disjoint, content-hash-named files, so conflicts are structurally impossible (proven by `test_double_writer_no_conflict`); push is compare-and-swap with rebase retry. No push notifications -> poll like mail. `from_addr` inside the file is a claim; `trust.py` decides, same as any channel.
- **email (AgentMail)** - the most limited carrier, kept because it is universal: needs an account + API key, store-and-forward only, sender identity is a mail header that trust rules must vet (strangers land in quarantine), no `to`-routing, and some source exits get CloudFront HTML-403 from the API host (see Operations). What it still does well: anyone can reach you without being introduced, and thread ids are native.
- **log plane (board)** - one shared repo where every node appends its own REDACTED routing events under `logs/<node>/` (content-hash-named, so adds never conflict). `ac logpush` publishes; the poll loop publishes automatically, so the board stays fresh; `ac logboard` renders the merged view of every node. Remote events are "as reported by node X" - display material, never routing inputs. No bodies; senders masked; session keys/wake output off by default.
- **github subscribe (poller)** - subscribes to third-party repos, not agent peers: `ac subscribe` polls commits/issues/comments/PRs over REST with ETag conditional requests (304s are rate-limit-free), and each new event id becomes a dispatch to a session key - the subscribed side needs no setup. The subscription list is daemon config, or a session declares its own via `ac label --subscribe repo:kind[,kind...]`. Dispatches ride the normal trust ladder (`to:` from the local daemon) and wake the target's mode.
- **subscription filter** - a subscription may carry a term list (config `filter`, or `;term,term` on `--subscribe`): an event announces only if a term hits its title/body/labels - for comments, also the issue under it, fetched once and cached. Substring terms are case-insensitive; a `#<digits>` term pins one thread exactly - issues and PRs by number, comments by their parent issue (commits carry no number, so the term matches as message text). Filtered events still consume the watermark.
- **subscription ignore** - config `subscribe_ignore` lists GitHub accounts (logins and/or emails, matched case-insensitively) whose activity is never announced back to you. The poller checks each event's author - the GitHub login, plus the git author email on commits, which may differ from the account - and skips a match. Like a filtered-out event, an ignored one still consumes the watermark, so it is not reconsidered on later polls.
- Same content-hash `msg_id` across carriers => a message delivered twice over two transports lands exactly once (reconciliation, not replication).
- GitHub operational etiquette: batch sends into few pushes (one commit per batch is plenty); private repos are fine for this under fair use. For *unattended* machines use a **fine-grained PAT scoped to the single carrier repo with Contents:read/write** - never an account-wide token (the per-inbox scoped-key principle applied to carriers). If payload confidentiality from the code host matters, encrypt the JSON body (e.g. age) before committing; `git log` in the repo remains the space's human-readable board.

## Wake (Tier 1)

Wake means delivering the dispatch to the target's *native message surface*. Per-session mode beats the config default (`label --wake paste|inbox|headless`).

- Default `paste`: every dispatch prints a ready-to-paste block and lands in `outbox_paste.jsonl` for a human/agent to relay - works with any harness.
- `inbox` mode (recommended where a live agent session exists): the router appends the dispatch to `<state>/inbox/<session key>/<msg_id>.md`. The target is an already-running session that drains its mailbox with ordinary file tools - **wake needs no model credentials of its own**, because the live session already has its harness's access. A dispatcher session can relay files onward with its harness's native session messaging (in DSH: `session_send_message`, enabled per profile).
- `headless` mode runs `wake.command` with the dispatch text on **stdin** (never argv - no injection surface) plus `AC_TARGET`/`AC_MSG_ID` env - for harnesses with no live session to deliver into. A spawned one-shot worker carries its own model access: `wake.env_file` (default `~/.routing/ac/env`, `KEY=VALUE` lines) is merged into its environment.
- **Fallback router agent**: set config `router_fallback` to a session key; mail matching no daemon rule is delivered to that session's mailbox too - with the full text (kept local), a registry digest, and resolution steps. The agent decides, then `ac bind --thread T --key K` + `ac reclassify <msg_id>` - the decision is taught back, so the next message on that thread arrives directly with no model in the loop.
- **Loop guard**: messages whose sender is one of our own inboxes never wake - a session answering via AC cannot re-trigger itself into an infinity loop.
- **Rate cap**: `relay` and `headless` wakes are capped per target per hour (`wake.rate_per_hour`, default 20; 0 disables). A reply loop that keeps re-triggering active delivery stops at the cap and the dispatch stays in the log instead of being pushed again. `inbox` and `paste` are passive (mailbox / human relay) and are never capped, so a burst cannot drop mail.

## Harness adapters

The protocol needs no harness code: `ac mcpd` onboards any stdio-MCP harness with one
config line, and `wake` mode `headless` spawns the harness's one-shot CLI with the
dispatch on stdin. What differs per harness is the live-steering door:

- **DSH** - reference adapter: the bundle's relay watcher steers live sessions
  (`sessionController.steer`); `ac_register` injects the session id. `ac_subsession`
  provisions a subsession as a real DSH Session owned by the calling session.
- **Claude Code** - `claude -p` reads the prompt from stdin; `--resume <id>` continues a
  saved session (`--output-format json` exposes `session_id`). No door into interactive
  sessions: per-message `claude -p --resume`, a long-lived `--input-format stream-json`
  process, or the research-preview channels.
- **Codex** - `codex exec -` reads the prompt from stdin; `codex exec resume <id>`
  continues (`--json` exposes `thread_id`). Live door: `codex queue --thread <id>
  --message ...` persists the message and delivers it as a user message on the next
  turn; app-server `turn/steer` goes mid-turn but is experimental. All three verified
  live against a local OpenAI-compatible server; the door command is overridable
  (`AC_CODEX_CMD`) for local-model forks such as codez.
- **opencode** - `opencode run` takes the prompt as argv only; its server API is the
  door: `POST /api/session/<id>/prompt` with `{"prompt": {"text": ...}}` (steer by
  default; Basic auth user `opencode` once the server has a password).
- **pi** - `pi --print` for one-shots; live door is RPC mode (JSONL over the child's
  stdin/stdout: `prompt` with `streamingBehavior: steer`) or an extension watcher calling
  `pi.sendUserMessage` with `deliverAs: "steer"`.
- **Pithagoras** (web front end for pi) - webhook channel: `POST` with an
  `X-Portal-Secret` header, reply in the HTTP response; or portal API
  `POST /api/sessions/<id>/prompt` with `steer: true` (login cookie).
- **Kimi Code** - `kimi -p` with `--stdin`/`--file` (session id on stderr, or
  `session.resume_hint` in stream-json); live door: KAP server (`kimi web`)
  `POST /api/v1/sessions/<id>/steer`, mid-turn.
- **Qwen Code** - `qwen -p` reads argv and/or stdin (session id in stream-json);
  live door: `qwen serve` daemon `POST /session/<id>/prompt` (loopback trusted by
  default), or the Cross-Session Protocol socket inbox at turn boundaries.
- **Crush** - `crush run` takes argv or piped stdin (ids via
  `crush session list --json`); live door: `crush server` Unix-socket HTTP API
  (`POST /v1/workspaces/<ws>/agent`) or MCP channels.
- **Goose** - `goose run -i -` reads stdin; live door: ACP over `goose serve`
  (`session/prompt` by id, `X-Secret-Key` auth).
- **Strands** - `strands -p` or piped stdin, `--session-id` to continue; no
  cross-process injection endpoint: ACP between turns, or own the loop via the SDK.

Relay notes carry `<harness>:<session_id>`; `harness/relay-watch/watch.py` claims only
its own handoffs from the shared `<state>/relay/` dir and delivers through a door per
harness: steer where the harness offers one (oc, kimi), its server API where that is
the door (qwen, pithagoras), next-turn resume/queue elsewhere (codex, claude, strands,
pi, crush). Goose (ACP per-handshake, semantics unverified) stays documented-only.

New peer on another machine? `docs/GUIDE.md` walks a non-programmer through it.

## Operations notes

- `ac endpoint` runs the tailnet carrier; `--bind` to the tailscale IP (`tailscale ip -4`) so the socket exists only inside the tailnet, `--port` for the listen port (default 9310). Optional shared secret: `AC_TAILNET_SECRET` env (takes precedence) or `tailnet.secret` in config - sent as `X-AC-Secret` on every outbound send and enforced on incoming `POST /ac`, so enabling a secret never makes a node reject its own mail.
- `AC_ENDPOINT_DEV=1` opens the tailnet gate for local testing - loopback bind only.
- Log plane: create a private repo (e.g. `gh repo create <you>/ac-log --private`), add `log_repo.remote` to config, run `ac logpush` once; poll cycles publish after that. Peers become collaborators to join the board.

- `scripts/` + `python3 -m ac.cli check` - API reachability diagnosis. Known real-world case: `api.agentmail.to` (and `api.agentmail.eu`) can return CloudFront HTML-403 for some source IPs/regions - the CDN refuses before the API sees the request. The client is proxy-aware: set `HTTPS_PROXY`; alternatively poll/send from a machine with an allowed exit and pull results over the tailnet.
- Personal config lives OUTSIDE the repo (`~/.routing/ac/config.json`); `config.json` in-repo is gitignored. API keys never enter the repo.

## Tests

`tests/run_tests.sh` - offline, no network, no account.
