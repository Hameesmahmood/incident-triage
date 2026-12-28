import type { Span } from '../types'

export type Row = Span & { depth: number }

/** Spans in the order they called each other, each under its caller. One whose caller never arrived starts a branch. */
export function tree(spans: Span[]): Row[] {
  const known = new Set(spans.map((s) => s.span_id))
  const children = new Map<string | null, Span[]>()
  for (const s of [...spans].sort((a, b) => Date.parse(a.started_at) - Date.parse(b.started_at))) {
    const under = s.parent_id && s.parent_id !== s.span_id && known.has(s.parent_id) ? s.parent_id : null
    children.set(under, [...(children.get(under) ?? []), s])
  }
  const rows: Row[] = []
  const stack = (children.get(null) ?? []).map((s) => ({ ...s, depth: 0 })).reverse()
  while (stack.length) {
    const row = stack.pop()!
    rows.push(row)
    stack.push(...(children.get(row.span_id) ?? []).map((s) => ({ ...s, depth: row.depth + 1 })).reverse())
  }
  return rows
}
