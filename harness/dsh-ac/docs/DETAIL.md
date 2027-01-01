# AC harness tools

Gives DSH agents the agent-communication protocol's harness tools:

| Tool | Capability |
---|
`ac_register` | Register **this** Session for mail (key + description); the tool layer injects the Session id, closing the registry self-id seam. Reuses an address a subsession was already provisioned with instead of minting a second. |
`ac_sessions` | The wake-up list: every registered session, its key, delivery mode, linked DSH session id. |
`ac_workspaces` | The folders this instance knows, to choose where a new Session works. |
`ac_session_create` | Create a Session in a folder (registering the folder if new) and register it for mail in one call. |
`ac_subsession` | Provision a subsession you own: a real DSH Session in your workspace (or a chosen `cwd`), its model selected, registered for mail with you as owner - only you may send it mail, and rosters hide it. |
`ac_deliver` | Hand a dispatch into a live Session as an agent message; the recipient starts a turn. |

Sessions registered with `wake=relay` receive traffic the daemon cannot push itself: the dispatch lands in the fallback router session's mailbox, and that agent relays it natively with `ac_deliver`. The daemon never talks to the DSH API; the judgment and the push both live in the router agent.

Requires config `"repo"` (path to the agent-communication checkout) in `~/.routing/ac/config.json`. Registry writes run through `python3 -m ac.cli` so file formats keep one implementation.

