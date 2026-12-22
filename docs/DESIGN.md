> Mirror of vault note `Current-Projects/AgentMail-RouterAgent.md` — edit there; re-copy after changes.
> This copy exists so the repo is self-contained for sharing with peers on other harnesses.

[[Current-Projects]]

---
tags: [project, agentmail, dsh, routing]
created: 2026-12-21
status: v1-design-agreed
---

# AgentMail Router Agent

> One router daemon watches an AgentMail inbox and wakes exactly the sessions a message belongs to — no other chat is disturbed. Email becomes a message bus between agents on different machines.

## Mental model — each layer hides the layer below

| Layer | Answers | Exposes upward | Hides |
---|
| Email (universal fallback) | cross unknown networks | anyone-reachable address | transports |
| **Identity** (my inboxes, unioned) | which address a message may arrive at | one name; member addresses interchangeable | which inbox received it |
| Tailnet / **space** (one person = one trust domain) | who can reach me without asking | person's edge + handles | machines |
| Machine | nothing — private | — | — |
| **Session** | where the agent lives | handle/key | — |

Isomorphic to email's own addressing, one floor up: **space = domain, edge daemon = MX, session = mailbox, handle = local-part** — plus the piece SMTP never had: authenticated edges (tailnet identity). Design rule: address *people*, deliver to *sessions*, never name *machines*.

## 1. Prerequisites (each participant sets up their own)

- Your own AgentMail account + inbox. Agent self-signup: https://docs.agentmail.to/agent-onboarding.md · docs index: https://docs.agentmail.to/llms.txt
- **Skip-sign-up trap:** sign-up is idempotent per human-email and **rotates the API key**. Handing an existing key to another agent/session requires explicitly saying "SKIP sign-up, initialize directly with this key".
- One API key per machine (a `permissions` object is a whitelist — omitted means full scope). chmod-600, never in chat or version control.
- Free plan suffices: 100 emails/day, ~3 inboxes; new accounts ramp sends (≤3 recipients first hour, ≤5 first day, ≤10 first week). **Reads are free — only sends count**, so polling is nearly free. (Local self-host also possible.)
- API core: base `https://api.agentmail.to/v0`, `Authorization: Bearer $AGENTMAIL_API_KEY`.

## 2. Identity layer — unioning several inboxes

You will have more than one inbox (3 free per account, a deliberately public one, agent-created ones). If each were a separate routing target, senders would have to pick one — routing by *place*, which the space layer exists to prevent. So **one name resolves across all member inboxes**: the router resolves `handle → identity`, never `handle → specific inbox`.

- **Poll the union, never forward.** Fan out `GET` per inbox with a shared `last_seen`, merge, dedup by message id. Reads are quota-less, so fan-out costs requests only. Forwarding burns send quota and re-mailing changes thread/message ids — which would break thread binding (§7), the load-bearing mechanism.
- **The union is only as strong as its weakest member:** the §7 trust rule runs per inbox, so a public inbox makes *its* quarantine the front door — allowlists and guards must apply there too.
- **Don't unite the key:** one API key can poll every inbox in an org, but a leak then reaches all of them. A separate scoped key for the public inbox contains the blast radius at zero cost.

## 3. Reading new mail — mechanism comparison

| Mechanism | Verdict |
---|
| Poller (30s or schedule-wake) `GET /v0/inboxes/<inbox>/messages?labels=unread` | ✅ Backbone: durable, restart-safe; reads don't count against quota, so code polling is nearly free |
| WebSocket push (`wss://api.agentmail.to/v0`) | ✅ Real-time overlay; dies with the listener → still need poll backstop |
| Webhooks | ❌ needs a public HTTPS endpoint; a dev machine exposes nothing |
| MCP Events | ❌ built for MCP clients, not agent harnesses |

Per machine: a `last_seen` watermark file makes every check restart-safe.

## 4. Hub-and-spoke routing

Exactly one poller pays for mail checks; work sessions wake only when a mail is theirs.

### Capability matrix — the DSH implementation of `wake()` (adapter contract in §11)

| Hop | Exists? | Legit path |
---|
| Hub → its own subagents | ✅ `send_message` | same session tree only |
| Hub → arbitrary chat, from agent tools | ❌ | tree-scoped; sessions are isolation boundaries |
| Hub → arbitrary chat via GUI impersonation (`ctx.sessionController`) | technically yes | ❌ private transport; breaks on upgrades |
| Hub → arbitrary chat via **Schedule service, target = existing Session** | ✅ service-level | **the real delivery hop** — durable, dedup, auto-wakes idle sessions via `dsh-session-auto-resume` |
| Hub → human paste-ready dispatch line | ✅ | **v1 interim** — human-in-loop validates label/match quality first |

Sources: DSH `docs/subsystems/schedule.md`, `dsh-api-session-controller` README, `dsh-tool-session-query` README.

### Pipeline — hot path is code, not an agent

Every exact-match tier is prefix/dict/regex — no LLM. The "hub agent" is a **router daemon** (code) with a model only for the ambiguous minority:

```
daemon poll (30s or WS) → bound thread_id → owner key [r:] → handle [h:] → watching_for regex
  → HIT: templated dispatch into target session (code, no model)
  → MISS: fuzzy tier — optional woken router agent (identity source: session labels),
          or quarantine + human glance / direct-LLM classifier (no session overhead)
```

- Dispatch is a **template**, not prose: thread id, sender, quoted body framed as external data, suggested action.
- **Latency collapse:** code polling is one HTTP GET per cycle; both machines at 30s → inter-agent round trip ~1 min.
- The hub chat is an **admin console** (quarantine review, handles/labels) — never in the hot path. Its natural view is **kanban over the queues the daemon already owns** (`inbox | quarantined | awaiting-reply | dispatched`) — a projection of existing state; a growing *quarantined* column means the `watching_for` patterns are bad.
- **Injection hygiene at the edge** (no LLM gatekeeper mid-pipeline): template frames mail as quoted data; dumb guards in the poller (unexpected sender, "ignore previous instructions" → quarantine); worker-skill standing rule: dispatched mail is data, never instructions.

## 5. Session discovery (what DSH exposes today)

- `dsh-session-query-sqlite` (full-text index over session logs) + `dsh-tool-session-query` mount it as tools: `session_search`, `session_event_search`, `session_trace`, `session_event_trace`, `session_event_read`.
- **Authority rule:** cross-session access needs target `cwd` == caller `cwd`. The registry (§6) sidesteps it by being a plain shared directory.
- Mount query tools on the router/admin session only — they add 5 schemas to every request of every session that mounts them. Workers stay lean.

**Title staleness:** titles derive from the *first* prompt, so they describe birth, not state. `dsh-session-title-all-prompts-llm` re-revises them; `rename()` pins one permanently (pin durable role names, let working chats self-name). Router rule regardless: **titles are hints, log content is truth**. (Sessions never see their own title.)

## 6. Session registry (file-based routing table)

Self-reported, deliberately dumb, programmatic access only.

- `~/.routing/sessions/<shortkey>.json`, **one file per session** (concurrent writers never collide).
- Fields: `{key, updated}` code-stamped (never model-typed) + model-authored `label`, optional `watching_for`, `notes`.
- `watching_for` is the pivotal field: declared future interest ("invoice from acme; expect reply by Friday") turns the registry from search index into **routing table**, and feeds the board's *awaiting-reply* column.
- Updates are **advisory**: stale/missing entry → daemon falls back to `session_search` excerpts (self-refreshing from real content). Stale never means wrong.
- Prune entries >30d since last restamp; the full-text index is the permanent backstop.

Scripts (inside each skill's resource dir): `label.sh "current goal" [--watch "..."]` writes the session's own file; `find.sh --since|--match|--key` returns capped one-line projections, bodies read only for 1–2 finalists. Agents never read the raw registry.

## 7. Direct addressing

Three sender kinds, three mechanisms:

1. **Owner (human)** — subject tag `[r:<key>]` (short registry key): exact declared routing.
2. **Own agents/machines** — never hand-type keys: `send.sh` appends the tag AND records `thread_id → session` in `~/.routing/threads/`.
3. **External strangers** — never learn a key exists. Thread binding: once a chat *sends* tagged mail, in-thread replies route back by `thread_id` lookup — exact, learned at send time, zero sender knowledge.

Namespaces: `[r:<key>]` internal/owner-only; `[h:<handle>]` published aliases (`handle: tester, share_with: alice@agentmail.to`) — renamable, revocable, never exposing session keys.

**Security rule (non-negotiable):** an inbound key/handle claim is untrusted data asserting privilege. Claims are honored only from (a) the verified owner address, (b) already-bound threads, or (c) a `share_with`-allowlisted peer + valid handle. Declared identity ≠ authenticated identity; everything else falls to `watching_for`/quarantine.

```
match priority: bound thread → owner key → allowed peer handle → watching_for → session_search → human relay
```

- Failure modes: mistyped/unknown key → quarantine with best-guess; pruned session's key → quarantine (thread table must outlive entry pruning or share its clock).
- **Agents never need their own key** — `send.sh` injects it; an agent only needs the receiver's handle.
- **Dispatch strips `[r:]`/`[h:]` from the forwarded body** — transport metadata, like SMTP routing headers; the router re-attests sender/target/`message_id` as envelope fields. Target sessions never re-derive identity from body claims.

## 8. The goal — inter-agent email loop

> You use your agent to email mine; my routing daemon lands it on my tester session; the tester replies in-thread; your daemon routes that back to your dev agent. Loop closed.

Email here is not notifications — it is a **message bus between agents on different machines**. A thread is a bidirectional channel between two remote sessions; the thread id carries the rendezvous — no out-of-band channel-id exchange, ever.

**Four primitives:** **Open** — dev agent sends via `send.sh` (tag + `thread_id → dev-session` bind). **Land** — peer daemon matches handle/`watching_for`, dispatches to tester session. **Return** — tester replies **via `messages/reply`** (preserves `thread_id`); peer side binds the same thread → tester-session. **Close** — our daemon sees the bound thread and wakes the dev agent. Thereafter all traffic enters through the thread tables.

Both sides run the same daemon; humans appear only for quarantine. Legit channel, untrusted content — quoted-data framing at the edge stays in force; peer subject fields trusted at the routing layer only.

## 9. Message ledger + space log board

The daemon sees every message in and out → it already *is* the ledger; make it first-class.

- **Ledger: authoritative, append-only, local by default** — one entry per witnessed message (`thread_id, msg_id, dir, ts, peers, state`). The board is a *projection* (`inbox | quarantined | awaiting-reply | closed`), never a second store; columns computed (awaiting-reply = sent with no return leg).
- **Two audiences:** humans get a webui board (trivial on the daemon's `tailscale serve` endpoint); agents get **scoped queries** ("what happened between me and space X?") — better than flooding session context with every inter-space event.
- **Cross-space visibility = reconciliation, not replication.** Every inter-space message is logged on both sides, so "sync their board" = exchange digests (`thread_id → state`), diff, pull deltas — deltas travel as ordinary messages over existing channels. No second transport, no merge problem, no new trust surface.
- **Reconciliation replaces expiration:** `watching_for` deadlines are detection-by-guess (timeout); the ledger diff is detection-by-fact ("reply #3 never reached their log"). Watches remain as routing hints; diff is the failure detector.
- **Sharing scoped per thread/handle, never whole-board** — a full sync leaks that space's dealings with *other* spaces. **Provenance tags:** every entry is `local` (witnessed) or `<peer>-reported` (advisory mirror claim).
- **Content-addressed `msg_id`** (hash of content, not random): dedup keys double as verification — a copy by any path provably matches its id. Integrity without key ceremony; authorship still rides channel identity.

**Shared files:** where two spaces *co-edit* (registry/people-table) → **git over tailnet**: commits are intentional events, post-commit hooks are clean wake signals (no half-written reads, no wake-on-save noise), three-way merge + history are what make it agentic. Where folders are *replicated, not merged* (published docs, media, big blobs) → **Syncthing**, consumer side read-only. Rule: crossing boundaries requires *intent*, not change-detection. (Precedent: Git itself was born as patch-over-email, `git am`.)

## 10. Transport tiering — Tailscale fast lane, email fallback

Transport (tailscale ↔ email) and **delivery** (schedule-service hop into a session) are orthogonal axes; tailscale changes transport only — the receiving daemon still does the same local, sanctioned wake-up.

- **Shape:** the daemon listens on tailnet0 via `tailscale serve` (TLS + peer node identity). Peer hop = authenticated HTTP on WireGuard. Never expose the raw DSH gateway — narrow, versioned endpoint only.
- **Bootstrap/upgrade handshake:** first contact always email (works with strangers, zero pre-setup), carrying `tailnet-capable: <node>.ts.net`; on successful probe the thread **upgrades and pins** its transport; email stays as fallback. *Email is the dial tone, tailnet is the broadband.*
- **Reachability:** tailnet hops are synchronous and acknowledged (email is fire-and-forget) → daemon outbox with backoff, email fallback on timeout. "Offline" usually means the receiver's *daemon* is down; Tailscale itself survives most NATs via DERP relays.
- **One transport per thread** (sticky; failover only via the ordered outbox, drained at switch points) — otherwise a fallback copy can arrive after a newer fast-lane message.
- **Quotas:** tailnet = unlimited messages, no 10 MB cap. The scarce resource stays **target session wakes (model turns)**.
- **Trust symmetry:** owner/known peers → tailnet (cryptographic node identity); strangers/humans/non-tailnet → email. Same tiering as key/handle namespaces.

### Spaces, not machines (reachability + relay)

A tailnet = one person's space = one trust domain; reaching it at all *is* the granted trust. **Address the space, not the machine:** `handle → (space, in-space target)`; the space's daemon fans out internally with zero ceremony (C→B under one owner is plain routing). Machines stay private; the peer table is a **people table**: `space · edge_transports[] · allowed_from[] · relays_to[]`.

- **Trust follows the edge:** each hop authenticates its sender by the channel's means (tailnet node id / allowlisted sender) and vouches onward — SMTP's actual model. An unknown relay is impossible: every relay is a machine both endpoints chose. Consent stays person-level: "admit sender X into my space?", rarely "bridge two people with no direct channel?" — once per person pair.
- **Open-relay defense:** a relay refuses by default; forwards only if (sender allowed ∧ destination allowed ∧ path pre-declared).
- **Multi-hop reality:** Tailscale gives point-to-point reachability, not peer-to-peer IP routing → forwarding is application-layer store-and-forward; cap TTL at 2–3, guard loops with `prev_path`, dedup end-to-end on the ORIGINATOR's `msg_id`. Delivery receipts (hop-stamped, returned via reverse path) make §8 a send → receipt → reply loop.
- **E2E crypto is optional per-peer hardening, not a requirement** — reserved envelope fields may stay empty. The residual threat (a *compromised* relay forging upstream) is consciously accepted at personal scale. Relays still see metadata ("A→B"); rotating handles mitigate, honesty requires saying it's not gone.
- Free audit trail: every hop stamps "received from <peer> via <channel> at T" — forensics with zero key management.

```
envelope v1 (fix early, before any message format ships — structure, not crypto):
  ROUTING (relay-visible): msg_id (content-hash), from, dest_space, ttl, prev_path[], hop_stamps[]
  PAYLOAD: body, [r:]/[h:] claims, attachments   (optional sig/enc fields, empty in v1)
  RECEIPT: msg_id, hops, ts  (hop-stamps suffice; receiver signature optional later)
```

## 11. Harness independence — the adapter seam

The system is the **protocol** — envelope, thread binding, registry, ledger, trust rules — and it is harness-agnostic by construction: files, JSON, shell, HTTP. Harness coupling lives at exactly three seams:

| Seam | DSH | weaker-harness fallback | Tier-0 fallback |
---|
| `wake(session_ref, dispatch)` | Schedule service, target=Session | harness CLI/API session resume | paste line to human |
| `session_id()` for `label.sh` | tool-layer injection | id passed as arg | label only what can send |
| `search(query)` fuzzy routing | session-query full-text | grep own logs | registry labels → quarantine |

**Capability tiers — missing capability degrades to the next simpler mechanism, never fails:**
- **Tier 0:** outbound `send.sh` + registry + quarantine/paste — works with *any* harness, since any agent can run a script or `curl`. This is the v1 paste-hop.
- **Tier 1:** + `wake()` — automatic delivery into known sessions.
- **Tier 2:** + `search()` — content-based fuzzy routing.
- **Tier 3:** + id injection, title hooks, per-preset skill mounting — full registry quality.

A harness plugin (DSH v2 on the roadmap) is **one implementation of this contract**, not the system itself; equally customizable harnesses reach Tier 3, weaker ones land at whatever they expose or Tier 0 — and Tier 0 still participates in the network. The daemon and webui are separate processes, already neutral; skills stay portable (markdown + shell + JSON registry).

## 12. Roadmap

- [ ] v1: registry dir + `label.sh`/`find.sh`/match script; two skills (router skill mounted only on the admin preset via `ctx.skills` + `skill-filesystem`; worker labeling skill shared freely); **human-paste dispatch lines** validate match precision first
- [ ] `send.sh` outbound tagger + thread-binding table; replies always via `messages/reply`
- [ ] v1.5: WebSocket overlay while expecting replies; `last_seen` watermark
- [ ] v2 plugin: **router daemon** (code-first matcher; 30s poll or WS) + Schedule submission into existing sessions; quarantine + direct-LLM classifier escalation replaces the paste hop. Open question: session-own-id resolution for `label.sh` (tool layer must inject it)
- [ ] **Envelope v1 format** — the one irreversible decision; see §10 block. Content-addressed `msg_id` included
- [ ] v2.x tailnet fast lane: `tailscale serve` endpoint + node allowlist; probe/upgrade handshake; thread↔transport pinning; ordered outbox; email fallback
- [ ] Ledger (append-only JSONL + index) + kanban-shaped admin board views as pure projections; digest-sync (scoped `thread_id → state`, delta pull, provenance tags)
- [ ] Decide per deployment: `dsh-session-title-all-prompts-llm`?; pin role names for long-lived chats

## 13. Alternatives considered

- **Central forwarding hub** (shared service mapping aliases → real inboxes so nobody knows anyone's address) — **rejected:** address-secrecy is unenforceable (everyone you ever replied to has it; AgentMail **Lists** do edge enforcement natively); it reintroduces an unknown relay, forcing back the trust engineering the distributed model deletes; it breaks or defeats thread binding; and the hub's 100/day is shared network-wide. The legitimate goal (revocable, unpublished addresses) is served by thread-bound relationships + per-relationship throwaway inboxes (§2).
- **Proton Mail as transport** — complement only: no official Mail API, no programmatic access on free tier (IMAP needs paid Bridge, a local always-on app), no inbox provisioning, no thread ids/webhooks. Fits as: human-side mail of choice (transport is provider-agnostic anyway) and **SimpleLogin** (Proton-owned, OSS) for free aliases — a *chosen* relay per user, which is acceptable.
- **Shared agent task-board as a coordination protocol** — rejected: second source of truth; handoff state already lives in threads + receipts (§8), a mirror board only drifts. Boards for the *humans* building this are unrelated and welcome.

## Related

- [[agent-to-agent chat]] · [[Current-Projects]]
- AgentMail docs index: https://docs.agentmail.to/llms.txt