import type { Activity } from '../types'

export type Mark = { at: number; label: string; kind: 'change' | 'failure' | 'opened' | 'resolved' }

/** Where a moment sits across the record, from 0 to 100. */
export const across = (a: Activity, at: string | number) => {
  const start = Date.parse(a.start)
  return ((new Date(at).getTime() - start) / (Date.parse(a.end) - start)) * 100
}

/** A stroke's height from 0 to 1, by the slowest request in it. Logarithmic, because 40 ms and 8 s must both show. */
export const height = (ms: number, failed: boolean) =>
  Math.max(failed ? 0.3 : 0.06, Math.min(1, Math.log10(Math.max(ms, 10) / 10) / 3))

export function marks(a: Activity, incident: { opened_at: string; resolved_at: string | null }): Mark[] {
  const list: Mark[] = a.changes.map((c) => ({
    at: Date.parse(c.at),
    label: c.summary,
    kind: 'change',
  }))
  const failures = a.services.flatMap((s) => s.buckets.filter((b) => b.failed).map((b) => b.n))
  if (failures.length) {
    const at = Date.parse(a.start) + Math.min(...failures) * a.bucket_seconds * 1000
    list.push({ at, label: 'First failed request', kind: 'failure' })
  }
  list.push({ at: Date.parse(incident.opened_at), label: 'Incident opened', kind: 'opened' })
  if (incident.resolved_at && Date.parse(incident.resolved_at) <= Date.parse(a.end))
    list.push({ at: Date.parse(incident.resolved_at), label: 'Resolved', kind: 'resolved' })
  return list.sort((x, y) => x.at - y.at)
}

const TIME = ' 00:00:00'.length

/** Gives each label, with its time, a line of its own where they would overlap. Labels past the middle hang to the left. */
export function lanes(places: { x: number; label: string }[], percentPerLetter = 0.85): number[] {
  const taken: [number, number][][] = []
  return places.map(({ x, label }) => {
    const wide = (label.length + TIME) * percentPerLetter + 2
    const [from, to] = x > 50 ? [x - wide, x] : [x, x + wide]
    let lane = taken.findIndex((spans) => spans.every(([a, b]) => to < a || from > b))
    if (lane < 0) lane = taken.push([]) - 1
    taken[lane]!.push([from, to])
    return lane
  })
}
