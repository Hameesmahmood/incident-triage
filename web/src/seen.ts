import type { Incident } from './types'

// What this browser last saw of each incident, so a change stays marked until someone looks at it.
// shortcut: grows with every incident listed, prune once a workspace has thousands.
type Seen = { since: number; states: Record<string, string> }
const memory = new Map<string, Seen>()

const stateOf = (i: Incident) => [i.status, i.severity, i.investigation?.status, i.assignee?.id].join('|')

function read(ws: string): Seen | undefined {
  try {
    const kept = localStorage.getItem(`triage.seen.${ws}`)
    if (kept) return JSON.parse(kept) as Seen
  } catch {
    // Storage can be blocked. Then it lasts as long as the page does.
  }
  return memory.get(ws)
}

function write(ws: string, seen: Seen) {
  memory.set(ws, seen)
  try {
    localStorage.setItem(`triage.seen.${ws}`, JSON.stringify(seen))
  } catch {
    // As above.
  }
}

/** Takes note of incidents that were already there on the first visit. Later ones count as new. */
export function meet(ws: string, rows: Incident[]) {
  const seen = read(ws) ?? { since: Math.max(0, ...rows.map((i) => Date.parse(i.opened_at))), states: {} }
  const unmet = rows.filter((i) => !(i.id in seen.states) && Date.parse(i.opened_at) <= seen.since)
  if (unmet.length || !read(ws)) write(ws, { ...seen, states: { ...seen.states, ...Object.fromEntries(unmet.map((i) => [i.id, stateOf(i)])) } })
}

export function look(ws: string, i: Incident) {
  const seen = read(ws) ?? { since: Date.parse(i.opened_at), states: {} }
  if (seen.states[i.id] !== stateOf(i)) write(ws, { ...seen, states: { ...seen.states, [i.id]: stateOf(i) } })
}

export function news(ws: string, i: Incident): 'New' | 'Updated' | null {
  const seen = read(ws)
  if (!seen) return null
  const known = seen.states[i.id]
  if (known === undefined) return Date.parse(i.opened_at) > seen.since ? 'New' : null
  return known === stateOf(i) ? null : 'Updated'
}
