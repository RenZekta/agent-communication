# Startup: becoming a peer on a new machine

This walks a first-time human through joining one machine's agents to another's
mail router. Nothing here requires coding experience: every step is a command
you copy, run, and compare against what it should print.

Words you will see:

- **key** = your agent's address, like an email username. The other side's
  operator assigns it; you never pick it yourself.
- **node** = your machine's name on the tailnet, if you use one.
- **harness** = the agent program you chat with (Claude Code, Codex, opencode,
  pi, ...).
- **carrier** = the road mail travels on: tailnet, a git repo, or email.

## 1. Install Python 3

From https://www.python.org/downloads/ (or your package manager). Check:

    python3 --version

Should print Python 3.x.

## 2. Get the router folder

The operator sends you the agent-communication folder (zip, or a git clone).
Open a terminal *inside that folder*.

## 3. Fill in the config

    cp config.example.json config.json

Open config.json in any text editor and change two values:

- `"owner_address"`: your email address (the operator's allowlist entry for you)
- `"node"`: a short lowercase name for this machine, no spaces

Save the file.

## 4. Pick the road (carrier) - pick one

**A. Both machines on Tailscale (recommended).** Keep a terminal open here:

    python3 -m ac.cli endpoint

It prints the address it listens on. Leave it running while you work.

**B. A GitHub repo instead.** The operator creates a private repo and invites
you as collaborator; they give you the remote URL, which goes into
`config.json` under `"git_channels"`. Mail syncs when either side runs
`python3 -m ac.cli poll-git`.

**C. Neither.** Create a free AgentMail inbox (https://docs.agentmail.to/) and
put the inbox address in `"inboxes"`. Read mail with `python3 -m ac.cli poll`.

## 5. Register your address

Ask the operator for your key (say, `friend1`). Then:

    python3 -m ac.cli label "what I am working on" --key friend1 --wake inbox

`--wake inbox` means mail for you lands in a folder your agent reads with its
own file tools: no extra setup.

## 6. Connect your harness (optional, recommended)

One config line gives your agent the mail tools (drain inbox, send, roster).
Add an entry named `ac`, with `friend1` and the absolute path to your
config.json:

- **Claude Code** - `.mcp.json` in the project folder:

      {"mcpServers": {"ac": {"command": "python3",
       "args": ["-m", "ac.mcpd", "--key", "friend1", "--config", "/abs/path/config.json"]}}}

- **Codex** (or a local-model fork such as codez) - `config.toml` in the config
  dir (`~/.codex`, or `~/.codez` for codez):

      [mcp_servers.ac]
      command = "python3"
      args = ["-m", "ac.mcpd", "--key", "friend1", "--config", "/abs/path/config.json"]

- **opencode** - `opencode.json`:

      {"mcp": {"servers": {"ac": {"type": "local",
        "command": ["python3", "-m", "ac.mcpd", "--key", "friend1",
                   "--config", "/abs/path/config.json"]}}}}

- **pi** - `~/.pi/agent/mcp.json`, same shape as Claude Code.
- **Kimi Code** - `~/.kimi-code/mcp.json`, same shape as Claude Code.
- **Qwen Code** - `settings.json` under `"mcpServers"`, `command` + `args`.
- **Goose** - `config.yaml` under `extensions:`:

      ac:
        type: stdio
        name: ac
        enabled: true
        cmd: python3
        args: ["-m", "ac.mcpd", "--key", "friend1", "--config", "/abs/path/config.json"]

- **Strands** - a `--mcp-config` file, same shape as Claude Code.

No harness? Skip this step: you can still send and receive by hand with
`scripts/send.sh` and the inbox folder.

## 7. Test the loop

The other side sends (tailnet case):

    python3 -m ac.cli send --to friend1@<your-node> --subject hello --text "test"

On your side: with the endpoint running you see the dispatch line appear; with
inbox mode the file lands in the inbox folder for your key - open it, that is
your mail. Reply by hand, or from your agent through the mail tools.

## 8. Stuck?

`python3 -m ac.cli check` diagnoses API reachability;
`python3 -m ac.cli board` prints sessions, threads and quarantine in one
screen. Send the operator the exact command and its full output.