export type Role = 'viewer' | 'responder' | 'admin' | 'owner'
export type Status = 'open' | 'acknowledged' | 'resolved'
export type Severity = 'minor' | 'major' | 'critical'
export type RunStatus = 'queued' | 'running' | 'diagnosed' | 'inconclusive' | 'failed'
export type Confidence = 'low' | 'medium' | 'high'

export type Me = {
  /** The visitor is the account everyone shares to look at the demo. */
  user: { id: string; name: string; email: string; is_visitor: boolean; is_site_admin: boolean }
  workspaces: { id: string; name: string; role: Role; is_demo: boolean }[]
}

export type Workspace = {
  id: string
  name: string
  role: Role
  is_demo: boolean
  ai_daily_cap_usd: string | number
  auto_investigate: boolean
}

export type RunResult = { status: RunStatus; category: string | null; confidence: Confidence | null }

export type Incident = {
  id: string
  title: string
  severity: Severity
  status: Status
  opened_at: string
  last_signal_at: string
  acknowledged_at: string | null
  resolved_at: string | null
  assignee: { id: string; name: string } | null
  services: string[]
  investigation: RunResult | null
}

export type Evidence = {
  ref: string
  kind: 'log' | 'span' | 'trace' | 'change'
  id: string
  trace_id: string | null
  at: string
  shows: string
}

export type Run = {
  id: string
  incident_id: string
  status: RunStatus
  model: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
  cost_usd: string | number
  reason: string | null
  category: string | null
  summary: string | null
  confidence: Confidence | null
  suggested_fix: string | null
  evidence: Evidence[]
  feedback: { correct: boolean; category: string | null; note: string; at: string; by: string | null } | null
}

export type Step = {
  n: number
  at: string
  kind: 'note' | 'tool'
  tool: string | null
  input: Record<string, unknown> | null
  output: string
  is_error: boolean
  duration_ms: number
}

export type IncidentDetail = Incident & {
  signals: { rule: string; service: string; detail: string; first_seen: string; last_seen: string }[]
  events: { id: number; at: string; kind: string; detail: Record<string, string>; actor: string | null }[]
  investigations: Run[]
  comments: { id: string; body: string; created_at: string; author: string | null }[]
}

export type Change = { id: string; at: string; service: string; kind: 'deploy' | 'config_change'; summary: string }

export type Activity = {
  start: string
  end: string
  bucket_seconds: number
  services: { service: string; buckets: { n: number; requests: number; failed: number; first_failed: string | null; slowest_ms: number }[] }[]
  changes: Change[]
}

export type Span = {
  span_id: string
  parent_id: string | null
  service: string
  name: string
  kind: string
  started_at: string
  duration_ms: number
  status: 'unset' | 'ok' | 'error'
  status_message: string
  attributes: Record<string, unknown>
  events: { name?: string; at?: string; attributes?: Record<string, unknown> }[]
}

export type Log = {
  id: string
  at: string
  service: string
  severity: string
  body: string
  trace_id: string | null
  attributes: Record<string, unknown>
}

export type Injection = {
  id: number
  category: string
  started_at: string
  ended_at: string | null
  with_release: boolean
  incident: { id: string; title: string; status: Status; investigation: RunResult | null } | null
}

export type Tally = [right: number, total: number]

export type Accuracy = {
  suite: {
    set: 'dev' | 'test'
    measured_at: string
    commit: string
    recordings: number
    passes: number
    agent: Score & {
      model: string
      inconclusive: number
      cost_usd: number
      seconds: number
    }
    rules: Score
  }
  team: {
    finished: number
    judged: number
    right: number
    by_category: Record<string, Tally>
    cost_usd: number | null
    seconds: number | null
  }
}
export type Score = {
  right: number
  runs: number
  low: number
  high: number
  by_category: Record<string, Tally>
  evidence: { tied: number; contrast: number; unrelated: number }
}

export type Channel = {
  id: string
  kind: 'slack' | 'webhook'
  name: string
  host: string
  created_at: string
  added_by: string | null
  last: { at: string; sent: boolean; error: string | null; test: boolean; next_try: string | null } | null
}

export type AuditEntry = {
  id: number
  at: string
  actor_id: string | null
  actor: string | null
  action: string
  detail: Record<string, unknown>
  /** The person it was done to. */
  member: string | null
}

/* What a site admin sees. */
export type Account = {
  id: string
  name: string
  email: string
  created_at: string
  last_seen_at: string | null
  disabled_at: string | null
  is_visitor: boolean
  is_site_admin: boolean
  live_runs: boolean
  workspace_count: number
}
export type AccountDetail = Account & {
  sessions: number
  reset_expires_at: string | null
  workspaces: { id: string; name: string; role: Role; members: number }[]
}

export type SiteWorkspace = {
  id: string
  name: string
  created_at: string
  is_demo: boolean
  ai_daily_cap_usd: string | number
  ai_paused: boolean
  members: number
  owners: { id: string; name: string; email: string }[]
  records: number
  incidents: number
  /** In the last 30 days. */
  spent_usd: string | number
}

export type Overview = {
  worker: { at: string | null; running: boolean; investigates: boolean | null; daily_cap_usd: string | number | null }
  investigations: {
    waiting: number
    waiting_since: string | null
    failed: { id: string; at: string; reason: string | null; workspace_id: string; workspace: string }[]
  }
  spent_today_usd: string | number
  database: { bytes: number; limit_bytes: number | null }
  accounts: { total: number; new: number; disabled: number }
  workspaces: number
  live_runs_open: boolean
}

export type SiteEntry = { id: number; at: string; actor: string; action: string; target: string; detail: Record<string, unknown> }
