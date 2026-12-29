import type { Accuracy, AuditEntry, Evidence, Role, RunResult } from './types'

/** The ten root causes, in the app's words. */
export const CATEGORIES: Record<string, { name: string; cause: string }> = {
  db_unavailable: { name: 'Database down', cause: 'The database can’t be reached' },
  db_pool_exhausted: { name: 'Connection pool used up', cause: 'Every database connection is taken' },
  dependency_slow: { name: 'Slow dependency', cause: 'A service it depends on is far too slow' },
  dependency_errors: { name: 'Failing dependency', cause: 'A service it depends on is failing' },
  bad_deploy: { name: 'Bad release', cause: 'A new release has a bug' },
  config_change: { name: 'Wrong setting', cause: 'A setting was changed to a wrong value' },
  poison_message: { name: 'Stuck job', cause: 'One job can never succeed and holds up the rest' },
  deadlock: { name: 'Deadlock', cause: 'Transactions are blocking each other' },
  credential_expired: { name: 'Rejected credentials', cause: 'A service rejects our key or password' },
  worker_crash: { name: 'Crashing worker', cause: 'A background process keeps dying' },
}

export const categoryName = (id: string | null) => (id && CATEGORIES[id]?.name) || id || 'Unknown'

/** What an investigation has to say for itself in a list. */
export function resultText(run: RunResult | null): string {
  if (!run) return 'Not investigated'
  return {
    queued: 'Waiting to start',
    running: 'Investigating',
    diagnosed: categoryName(run.category),
    inconclusive: 'No clear cause',
    failed: 'Investigation failed',
  }[run.status]
}

const RANK: Record<Role, number> = { viewer: 0, responder: 1, admin: 2, owner: 3 }
export const can = (role: Role, needed: Role) => RANK[role] >= RANK[needed]
export const aRole = (role: unknown) => `${role === 'admin' || role === 'owner' ? 'an' : 'a'} ${role}`

const p2 = (n: number) => String(n).padStart(2, '0')
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

// Times are UTC everywhere: logs, traces and the agent's own words are, and they get compared.
export function clock(at: string | number, ms = false): string {
  const d = new Date(at)
  const time = `${p2(d.getUTCHours())}:${p2(d.getUTCMinutes())}:${p2(d.getUTCSeconds())}`
  return ms ? `${time}.${String(d.getUTCMilliseconds()).padStart(3, '0')}` : time
}
export function day(at: string): string {
  const d = new Date(at)
  return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`
}
export const dayAndTime = (at: string) => `${day(at)}, ${clock(at).slice(0, 5)}`

export function ago(at: string, now = Date.now()): string {
  const minutes = Math.floor((now - Date.parse(at)) / 60_000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} min ago`
  if (minutes < 48 * 60) return `${Math.floor(minutes / 60)} h ago`
  return dayAndTime(at)
}

/** Whether the server may have deleted the logs and traces from then. */
export const expired = (at: string) => Date.now() - Date.parse(at) > 7 * 24 * 60 * 60_000
export const DELETED = 'Logs and traces are deleted after 7 days. What the investigation found is kept.'

export function duration(ms: number): string {
  if (ms < 1) return '<1 ms'
  if (ms < 1000) return `${Math.round(ms)} ms`
  if (ms < 60_000) return `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)} s`
  return `${Math.floor(ms / 60_000)} min ${Math.round((ms % 60_000) / 1000)} s`
}

export const money = (usd: string | number) => {
  const n = Number(usd)
  return `$${n.toFixed(n > 0 && n < 0.1 ? 3 : 2)}`
}
export const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString('en')} ${n === 1 ? one : many}`

/** Where a citation opens. A change has no page of its own, so it is shown on the chart. */
export function evidenceLink(base: string, run: string, e: Evidence): string {
  if (e.kind === 'log') return `${base}/logs?at=${encodeURIComponent(e.at)}&log=${e.id}`
  if (e.trace_id) return `${base}/traces/${e.trace_id}${e.kind === 'span' ? `?span=${e.id}` : ''}`
  return `${base}?run=${run}&at=${encodeURIComponent(e.at)}`
}

/** The main finding in words, whichever way it went. */
export function finding({ agent, rules }: Accuracy['suite']): string {
  const difference = agent.right / agent.runs - rules.right / rules.runs
  const overlap = agent.low <= rules.high && rules.low <= agent.high
  if (Math.abs(difference) < 0.005) return 'The agent and the rules did equally well.'
  const ahead = difference > 0 ? 'The agent did better than the rules' : 'The rules did better than the agent'
  return overlap ? `${ahead}, but by less than this many recordings can prove.` : `${ahead}.`
}

/** An entry of the audit log as the rest of a sentence that starts with who did it. */
export function deed({ action, detail: d, member, actor_id }: AuditEntry): string {
  const whom = member ?? 'someone who has left'
  switch (action) {
    case 'workspace.updated':
      return [
        'name' in d && `renamed the workspace to “${d.name}”`,
        'ai_daily_cap_usd' in d && `set the daily limit to ${money(String(d.ai_daily_cap_usd))}`,
        'auto_investigate' in d && `turned automatic investigations ${d.auto_investigate ? 'on' : 'off'}`,
      ]
        .filter(Boolean)
        .join(' and ')
    case 'member.role_changed':
      return `changed ${whom}’s role from ${d.old} to ${d.new}`
    case 'member.removed':
      return d.user_id === actor_id ? 'left the workspace' : `removed ${whom}, who was ${aRole(d.role)}`
    case 'invite.created':
      return `created an invite for ${aRole(d.role)}`
    case 'invite.revoked':
      return 'cancelled an invite'
    case 'invite.accepted':
      return `joined as ${aRole(d.role)}`
    case 'ingest_token.created':
      return `connected the system “${d.name}”`
    case 'ingest_token.revoked':
      return d.name ? `disconnected the system “${d.name}”` : 'disconnected a system'
    case 'alert_channel.created':
      return `added the alert channel “${d.name}”`
    case 'alert_channel.removed':
      return `removed the alert channel “${d.name}”`
    case 'lab.failure_started':
      return `broke the sample shop: ${categoryName(String(d.category)).toLowerCase()}`
    case 'lab.failure_stopped':
      return 'stopped the failure in the sample shop'
    default:
      return action
  }
}
