import { expect, test } from 'vitest'
import type { Span } from '../types'
import { tree } from './tree'

const span = (span_id: string, parent_id: string | null, second: number) =>
  ({ span_id, parent_id, started_at: `2026-12-24T13:00:0${second}Z` }) as Span

test('puts each span under its caller, in time order, and keeps the ones whose caller is missing', () => {
  const rows = tree([span('late', 'root', 3), span('orphan', 'never-arrived', 4), span('child', 'early', 2), span('early', 'root', 1), span('root', null, 0)])
  expect(rows.map((r) => [r.span_id, r.depth])).toEqual([
    ['root', 0],
    ['early', 1],
    ['child', 2],
    ['late', 1],
    ['orphan', 0],
  ])
})
