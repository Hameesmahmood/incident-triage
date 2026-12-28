import { expect, test } from 'vitest'
import type { Activity } from '../types'
import { across, height, lanes, marks } from './recordShape'

const activity: Activity = {
  start: '2026-12-24T13:00:00Z',
  end: '2026-12-24T13:01:40Z',
  bucket_seconds: 2,
  services: [
    { service: 'a', buckets: [{ n: 30, requests: 2, failed: 1, slowest_ms: 9 }] },
    { service: 'b', buckets: [{ n: 25, requests: 2, failed: 2, slowest_ms: 9 }] },
  ],
  changes: [{ id: 'c', at: '2026-12-24T13:00:48Z', service: 'a', kind: 'deploy', summary: 'Deployed a 2' }],
}

test('marks the change, the first failure in any service and the opening, in order', () => {
  const found = marks(activity, { opened_at: '2026-12-24T13:01:00Z', resolved_at: '2026-12-24T18:00:00Z' })
  expect(found.map((m) => [m.label, across(activity, m.at)])).toEqual([
    ['Deployed a 2', 48],
    ['First failed request', 50],
    ['Incident opened', 60],
  ])
})

test('a fast failure still shows, and slower is taller', () => {
  expect(height(3, true)).toBeGreaterThan(height(3, false))
  expect(height(4000, false)).toBeGreaterThan(height(40, false))
  expect(height(90_000, false)).toBe(1)
})

test('labels that would overlap get their own lines', () => {
  expect(lanes([{ x: 10, label: 'Deployed a' }, { x: 11, label: 'Deployed b' }, { x: 40, label: 'Far away' }])).toEqual([0, 1, 0])
})

test('the time printed after a label counts towards its width', () => {
  // Seen on a real incident: these three printed over each other.
  expect(lanes([{ x: 4, label: 'First failed request' }, { x: 21, label: 'Deployed storefront 3.8.0' }, { x: 65, label: 'Incident opened' }])).toEqual([0, 1, 0])
})
