/**
 * AC harness tools: register this Session for mail, list the wake-up list,
 * create Sessions in chosen folders, and deliver dispatches into live Sessions.
 * Registry writes go through the ac CLI (python) so the protocol file formats
 * keep one implementation; Session lifecycle and delivery use Host services.
 * @module @local/ac-harness
 */
import { execFile } from 'node:child_process'
import { mkdir, readdir, readFile, rename, writeFile } from 'node:fs/promises'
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

async function acEnv() {
  const cfgPath = process.env.AC_CONFIG || join(homedir(), '.routing', 'ac', 'config.json')
  let cfg = {}
  try { cfg = JSON.parse(await readFile(cfgPath, 'utf8')) } catch { /* defaults below */ }
  const repo = process.env.AC_REPO || cfg.repo
  if (!repo) throw new ToolArgsError([
    'the ac repo path is unknown: add "repo": "<absolute path to agent-communication>"',
    'to ' + cfgPath + ' or set AC_REPO',
  ])
  const stateDir = process.env.AC_STATE_DIR || join(homedir(), '.routing', 'ac')
  return { env: { ...process.env, PYTHONPATH: repo, AC_CONFIG: cfgPath, AC_STATE_DIR: stateDir }, stateDir }
}

async function runAc(args) {
  const { env } = await acEnv()
  const { stdout } = await run('python3', ['-m', 'ac.cli', ...args], { env })
  return stdout.trim()
}

const RESULT = {
  type: 'object',
  additionalProperties: false,
  properties: { result: { type: 'string', required: true } },
}
const out = (value) => ({ result: JSON.stringify(value) })
const jsonOut = { schema: RESULT, render: (_a, v) => [{ type: 'text', text: v.result }] }


/**
 * Relay watcher: drains <state>/relay/*.md handoffs the daemon dropped for
 * wake=relay sessions and steers them into the live sessions named by the
 * registry (dsh:<id> notes). This is a Host service inside the harness, not
 * an agent: no model turn is spent moving mail, and no LLM is trusted to
 * follow the routing the daemon already resolved. Failed lookups move the
 * handoff to relay/failed/ for a human; busy targets are retried next tick.
 */
async function moveTo(src, dir, name) {
  await mkdir(dir, { recursive: true })
  await rename(src, join(dir, name))
}

async function relayTick(ctx) {
  const { stateDir } = await acEnv()
  const dir = join(stateDir, 'relay')
  let names
  try { names = (await readdir(dir)).filter(f => f.endsWith('.md')).sort() } catch { return }
  for (const name of names.slice(0, 10)) {
    const path = join(dir, name)
    try {
      const raw = await readFile(path, 'utf8')
      const m = raw.match(/^AC relay for key '([^']+)'/)
      const sep = raw.indexOf('\n\n')
      if (!m || sep < 0) { await moveTo(path, join(dir, 'failed'), name); continue }
      let id
      try {
        const e = JSON.parse(await readFile(join(stateDir, 'sessions', m[1] + '.json'), 'utf8'))
        if ((e.notes || '').startsWith('dsh:')) id = e.notes.slice(4)
      } catch { /* missing entry: poison below */ }
      if (!id || ctx.workspaceRegistry.archivedSessionIds.includes(id)) { await moveTo(path, join(dir, 'failed'), name); continue }
      const found = await ctx.sessionController.resolveAgent(id)
      if ('error' in found) continue // busy or owned elsewhere: retry next tick
      const message = createUserMessage({
        content: [{ type: 'text', text: raw.slice(sep + 2) }],
        source: { kind: 'ac-mail', producer: 'ac-harness' },
      })
      if (typeof found.agent.followup === 'function') found.agent.followup(message)
      else found.agent.steer(message)
      await moveTo(path, join(dir, 'sent'), name)
      await writeFile(join(dir, 'sent', name + '.ok.json'), JSON.stringify({ message_id: message.id, at: new Date().toISOString() }))
    } catch { /* leave the handoff in place; next tick retries */ }
  }
}
export function apply(ctx) {
  // one watcher per Host process: a re-imported module instance takes over the
  // slot, so toggles cannot stack duplicate pollers
  globalThis.__acRelayTimer?.clear?.()
  const timer = setInterval(() => {
    if (globalThis.__acRelayTimer !== timer) return
    relayTick(ctx).catch(() => { /* config absent or Host busy: next tick */ })
  }, 6000)
  timer.unref?.()
  globalThis.__acRelayTimer = timer
  ctx.tools.register(defineTool({
    name: 'ac_register',
    host: 'independent',
    description:
      'Register the current Session with the AC router so it can receive mail. Returns the mail key; dispatched messages arrive in this Session as agent messages. Call once per Session.',
    parameters: {
      desc: { type: 'string', required: true, description: 'One-line description of what this Session works on; used to match incoming mail.' },
      key: { type: 'string', description: 'Mail key (lowercase letters/digits/hyphens). Defaults to a short form of the Session id.' },
    },
    output: jsonOut,
    async execute(args, exec) {
      const caller = exec.agent
      if (caller === undefined) throw new ToolContextUnavailableError('ac_register requires a calling agent')
      const key = args.key || caller.id.slice(0, 8)
      const note = await runAc(['label', args.desc, '--key', key, '--wake', 'relay', '--notes', 'dsh:' + caller.id])
      return out({ key, note })
    },
  }))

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
      try { files = (await readdir(dir)).filter(f => f.endsWith('.json')) } catch { return out([]) }
      const rows = []
      for (const f of files) {
        try {
          const e = JSON.parse(await readFile(join(dir, f), 'utf8'))
          rows.push({ key: e.key, desc: e.label || '', wake: e.wake || 'paste', dsh: (e.notes || '').startsWith('dsh:') ? e.notes.slice(4) : undefined })
        } catch { /* skip unreadable entries */ }
        if (rows.length >= 80) break
      }
      rows.sort((a, b) => a.key.localeCompare(b.key))
      return out(rows)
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
      return out(ctx.workspaceRegistry.list().map(w => ({ title: w.title, path: w.path, sessions: w.sessionIds.length })))
    },
  }))

  ctx.tools.register(defineTool({
    name: 'ac_session_create',
    host: 'independent',
    description:
      'Create a new DSH Session in a directory, and optionally register it for AC mail in the same call. The directory must exist and is registered as a workspace if unknown.',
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
      const created = await ctx.sessionController.create({ cwd: args.cwd, agentPreset: args.preset })
      const id = created.sessionId
      let registered
      if (args.key || args.desc) {
        if (!args.key || !args.desc) throw new ToolArgsError(['key and desc go together'])
        registered = await runAc(['label', args.desc, '--key', args.key, '--wake', 'relay', '--notes', 'dsh:' + id])
      }
      return out({ session_id: id, registered: registered || null })
    },
  }))

  ctx.tools.register(defineTool({
    name: 'ac_deliver',
    host: 'independent',
    description:
      'Deliver an AC dispatch into a live Session by session id. The recipient starts working on it (a running session reads it at its next input boundary). Returns an acceptance receipt.',
    parameters: {
      session_id: { type: 'string', required: true, description: 'Target DSH session id (see the dsh field in ac_sessions).' },
      text: { type: 'string', required: true, description: 'Full dispatch text: envelope (from, thread, msg_id) plus message body.' },
    },
    output: jsonOut,
    async execute(args, exec) {
      const caller = exec.agent
      if (caller === undefined) throw new ToolContextUnavailableError('ac_deliver requires a calling agent')
      if (args.text.trim().length === 0) throw new ToolArgsError(['text must contain non-whitespace dispatch content'])
      if (args.session_id === caller.id) throw new ToolArgsError(['cannot deliver to your own session'])
      if (ctx.workspaceRegistry.archivedSessionIds.includes(args.session_id)) throw new ToolArgsError(['target Session is archived'])
      const found = await ctx.sessionController.resolveAgent(args.session_id)
      if ('error' in found) throw found.error
      const message = createUserMessage({
        content: [{ type: 'text', text: args.text }],
        source: { kind: 'agent-message', form: 'relay', senderSessionId: caller.id },
      })
      found.agent.steer(message)
      return out({ message_id: message.id })
    },
  }))
}

