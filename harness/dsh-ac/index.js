/**
 * AC harness tools: register this Session for mail, list the wake-up list,
 * create Sessions in chosen folders, and deliver dispatches into live Sessions.
 * Registry writes go through the ac CLI (python) so the protocol file formats
 * keep one implementation; Session lifecycle and delivery use Host services.
 * @module @local/ac-harness
 */
import { execFile } from 'node:child_process'
import { readdir, readFile } from 'node:fs/promises'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { promisify } from 'node:util'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import { defineTool, ToolArgsError, ToolContextUnavailableError } from '@deepseek-ai/dsh-tools'

const run = promisify(execFile)

/** Cordis plugin name. */
export const name = 'ac-harness'
/** Services used by the AC tools; the plugin stays inactive without them. */
export const inject = ['tools', 'sessionController', 'workspaceRegistry']

const expand = (p) => p.startsWith('~/') ? join(homedir(), p.slice(2)) : p

async function acEnv() {
  const cfgPath = process.env.AC_CONFIG || join(homedir(), '.routing', 'ac', 'config.json')
  let cfg = {}
  try { cfg = JSON.parse(await readFile(cfgPath, 'utf8')) } catch { /* defaults below */ }
  const repo = process.env.AC_REPO || cfg.repo
  if (!repo) throw new ToolArgsError([
    'the ac repo path is unknown: add "repo": "<absolute path to agent-communication>"',
    'to ' + cfgPath + ' or set AC_REPO',
  ])
  return {
    env: { ...process.env, PYTHONPATH: repo, AC_CONFIG: cfgPath,
           AC_STATE_DIR: process.env.AC_STATE_DIR || join(homedir(), '.routing', 'ac') },
    stateDir: process.env.AC_STATE_DIR || join(homedir(), '.routing', 'ac'),
  }
}

async function runAc(args) {
  const { env } = await acEnv()
  const { stdout } = await run('python3', ['-m', 'ac.cli', ...args], { env })
  return stdout.trim()
}

const jsonOut = {
  render: (_args, value) => [{ type: 'text', text: JSON.stringify(value, null, 1) }],
}

/** Register this Session so the router can deliver mail to it. */
function registerTool(ctx) {
  ctx.tools.register(defineTool({
    name: 'ac_register',
    host: 'independent',
    description:
      'Register the current Session with the AC router so it can receive mail. Returns the mail key; mail lands as an ordinary incoming message in this Session. Call once per Session.',
    parameters: {
      desc: { type: 'string', required: true, description: 'One-line description of what this Session works on; the router and humans match mail against it.' },
      key: { type: 'string', description: 'Mail key (lowercase letters/digits/hyphens). Defaults to a short form of the Session id.' },
    },
    output: jsonOut,
    async execute(args, exec) {
      const caller = exec.agent
      if (caller === undefined) throw new ToolContextUnavailableError('ac_register requires a calling agent')
      const key = args.key || caller.id.slice(0, 8)
      const out = await runAc(['label', args.desc, '--key', key, '--wake', 'relay', '--notes', 'dsh:' + caller.id])
      return { key, note: out, mailbox: 'incoming AC messages arrive in this Session as agent messages' }
    },
  }))
}

export function apply(ctx) {
  registerTool(ctx)

  ctx.tools.register(defineTool({
    name: 'ac_sessions',
    host: 'independent',
    description:
      'List Sessions registered with the AC router (the wake-up list): key, description, delivery mode, linked DSH session id.',
    parameters: {},
    output: jsonOut,
    async execute() {
      const { stateDir } = await acEnv()
      const dir = join(stateDir, 'sessions')
      let files = []
      try { files = (await readdir(dir)).filter(f => f.endsWith('.json')) } catch { return [] }
      const rows = []
      for (const f of files) {
        try {
          const e = JSON.parse(await readFile(join(dir, f), 'utf8'))
          rows.push({ key: e.key, desc: e.label || '', wake: e.wake || 'paste', dsh: (e.notes || '').startsWith('dsh:') ? e.notes.slice(4) : undefined })
        } catch { /* skip unreadable entries */ }
        if (rows.length >= 80) break
      }
      rows.sort((a, b) => a.key.localeCompare(b.key))
      return rows
    },
  }))

  ctx.tools.register(defineTool({
    name: 'ac_workspaces',
    host: 'independent',
    description:
      'List the workspace folders this DSH instance knows, with session counts. Use to choose where a new Session should work.',
    parameters: {},
    output: jsonOut,
    async execute() {
      return ctx.workspaceRegistry.list().map(w => ({ title: w.title, path: w.path, sessions: w.sessionIds.length }))
    },
  }))

  ctx.tools.register(defineTool({
    name: 'ac_session_create',
    host: 'independent',
    description:
      'Create a new DSH Session in a directory, and optionally register it for AC mail in the same call. The directory must exist and gets registered as a workspace if unknown. Returns the new session id; register with a key so later traffic routes straight to it.',
    parameters: {
      cwd: { type: 'string', required: true, description: 'Absolute directory the new Session owns (must exist).' },
      title: { type: 'string', description: 'Workspace title when this directory is registered for the first time.' },
      key: { type: 'string', description: 'AC mail key to register the new Session under (lowercase letters/digits/hyphens).' },
      desc: { type: 'string', description: 'Description saved with the registration; required together with key.' },
      preset: { type: 'string', description: 'Agent preset for the new Session; the configured default when omitted.' },
    },
    output: jsonOut,
    async execute(args) {
      await ctx.workspaceRegistry.create(args.cwd, args.title)
      const created = await ctx.sessionController.createSession({ cwd: args.cwd, agentPreset: args.preset, reusable: () => false })
      const id = created.agent.id
      let registered
      if (args.key || args.desc) {
        if (!args.key || !args.desc) throw new ToolArgsError(['key and desc go together'])
        registered = await runAc(['label', args.desc, '--key', args.key, '--wake', 'relay', '--notes', 'dsh:' + id])
      }
      return { session_id: id, registered: registered || null }
    },
  }))

  ctx.tools.register(defineTool({
    name: 'ac_deliver',
    host: 'independent',
    description:
      'Deliver an AC dispatch into a live Session by session id. The recipient starts working on it (a running session reads it at its next input boundary). Returns an acceptance receipt.',
    parameters: {
      session_id: { type: 'string', required: true, description: 'Target DSH session id (see ac_sessions dsh field).' },
      text: { type: 'string', required: true, description: 'Full dispatch text: envelope (from, thread, msg_id) plus message body, marked as data.' },
    },
    output: jsonOut,
    async execute(args, exec) {
      const caller = exec.agent
      if (caller === undefined) throw new ToolContextUnavailableError('ac_deliver requires a calling agent')
      if (args.text.trim().length === 0) throw new ToolArgsError(['text must contain non-whitespace dispatch content'])
      if (args.session_id === caller.id) throw new ToolArgsError(['cannot deliver to your own session'])
      const found = await ctx.sessionController.resolveAgent(args.session_id)
      if ('error' in found) throw found.error
      const message = createUserMessage({
        content: [{ type: 'text', text: args.text }],
        source: { kind: 'agent-message', form: 'relay', senderSessionId: caller.id },
      })
      found.agent.steer(message)
      return { message_id: message.id }
    },
  }))
}

