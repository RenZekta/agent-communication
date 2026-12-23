# Instructions for agents working on agent-communication

Text, code and comments should read as if a single careful engineer wrote
them, not as a transcript of a chat session.

## Comments

Keep comments concise. A comment should tell a future reader something the
code itself doesn't already say - a non-obvious invariant, a constraint
imposed by an external system (AgentMail's API shapes, GitHub's ref CAS, the
DSH credential store), or the reason behind a choice that isn't the obvious
one. If the code is self-explanatory, don't add a comment just to narrate it.

Do not reference the conversation that produced the change. No "task 3",
"this round", "per the user's request", "as discussed". None of that means
anything to someone reading the file later. Write the comment as if it's
always been there.

If a comment is about a failure mode, describe the invariant or constraint
itself, not the fact that a bug existed and was fixed.

```
# GOOD (explains a non-obvious invariant)
# writers only add disjoint, content-hash-named files, so git never
# conflicts between two sessions of the same channel

# BAD (narrates a fix and the session that made it)
# previously push raced and clobbered, fixed per the test added this round
```

```
# GOOD (code is self-explanatory, no comment needed)
if not valid_key(key):
    raise ValueError("bad session key: %r" % key)
```

When editing existing code, don't leave the old comment alongside a new one
explaining the same thing - replace it. One coherent explanation, not a
changelog.

## Text and writing

- Do not write developer's personal information anywhere. This repo is public
  and it is a router for mail: no real addresses, no account names, no token
  or key material in code, comments, docs, examples, or test fixtures.
  Placeholders only (`owner@x.com`, `sk-...`).
- Do not write descriptions as if explaining them to the developer. No
  feature-by-feature changelogs of what a pass added.
- Stale information does not stay in the repo for history's sake. When
  behavior changes, every comment, doc line, roadmap entry, or metadata stamp
  that assumed the old behavior is fixed or deleted in the same change -
  commit history is the archive. No `status:`/`created:` stamps in docs, no
  roadmap entries for shipped features, no "X was retired" footnotes;
  state the current rule instead.
- Comment rules apply to all writing, strings, CLI help, printed output.
- Avoid obvious and self-explanatory descriptions (BAD: "Board mode shows the
  board", "paste wake mode means nothing wakes").
- Write concisely. Nobody wants to read gigantic blocks of text.

## Code style

- Python 3 standard library only. No pip dependencies - the whole point is
  that any machine with python3 runs this. `subprocess`/`urllib`/`json`
  cover everything; a new capability that needs a library gets its own thin
  adapter module instead.
- Match the surrounding code's conventions rather than introducing a new
  pattern for the same problem (e.g. lenient `m.get("a") or m.get("b") or
  ""` for API field names - external shapes drift).
- Prefer extending an existing helper over adding a parallel one that does
  almost the same thing.
- No em dashes, curly quotes, or other non-ASCII punctuation in code,
  comments, strings, or README - plain ASCII only. (docs/DESIGN.md keeps its
  own typographic symbols such as section signs and arrows.)

## The most bug-prone seams

Trace all of a seam before changing any one piece:

1. **`msg_id` content hash.** One hash (sha12 of from|subject|body, address
   normalized) identifies a message across every carrier and the ledger.
   Changing what goes into it silently breaks dedup against every existing
   `processed_ids.txt` and every already-delivered message: reconciliation
   becomes replication.
2. **Envelope tags.** `envelope.py`'s TAG regex and the subject format
   `send.sh`/`send_git.sh` construct must stay in agreement; trust rules,
   thread binding, and quarantine all parse the same grammar.
3. **Dispatch path.** `trust.classify` -> `router.handle_message` ->
   `wake.maybe_wake` must never grow a path that logs, dispatches, or wakes
   before dedup marks the message processed. Callers (the poll loop, the
   tailnet endpoint) hand over normalized messages only; the loop guard for
   self-sent mail lives in `wake.py`. `endpoint.handle_envelope` may
   overwrite `from_addr` with the transport-verified address before
   `trust.classify` sees the claim.

## Testing

`tests/run_tests.sh` must pass after every change, offline: no network, no
AgentMail token, no `gh` credentials. Anything that talks to a transport
gets a fake (see `tests/test_git_carrier.py` and `tests/test_wake.py` for
the pattern). Live transport checks are manual and documented in the README
Operations notes, not added to the suite.

## Repo hygiene

- The repo never references where the private design notes live (no vault/notebook names, note titles, or local paths to them); `docs/DESIGN.md` stands on its own.
- `config.json` and `state/` are gitignored and personal; real values live
  outside the repo (`$AC_STATE_DIR`, key files, `~/.routing/ac/env`).
- Before pushing, confirm nothing personal or secret slipped in: grep the
  diff for anything that looks like an address, token, or key.
