import { expect, test } from 'vitest'
import type { Activity } from '../types'
import { across, height, lanes, marks } from './recordShape'

const activity: Activity = {
  start: '2026-12-24T13:00:00Z',
  end: '2026-12-24T13:01:40Z',
  bucket_seconds: 2,
  services: [
    { service: 'a', buckets: [{ n: 30, requests: 2, failed: 1, first_failed: '2026-12-24T13:01:00Z', slowest_ms: 9 }] },
    { service: 'b', buckets: [{ n: 25, requests: 2, failed: 2, first_failed: '2026-12-24T13:00:50Z', slowest_ms: 9 }] },
  ],
  changes: [{ id: 'c', at: '2026-12-24T13:00:48Z', service: 'a', kind: 'deploy', summary: 'Deployed a 2' }],
}

const alarm = (service: string, rule = 'failing_requests') => ({ service, rule, detail: '', first_seen: '2026-12-24T13:01:10Z', last_seen: '2026-12-24T13:01:10Z' })
const at = (signals: ReturnType<typeof alarm>[]) =>
  marks(activity, { opened_at: '2026-12-24T13:01:10Z', resolved_at: '2026-12-24T18:00:00Z', signals }).map((m) => [m.label, across(activity, m.at)])

test('marks the change, where the failures behind the alarm began, and the opening', () => {
  expect(at([alarm('a')])).toEqual([
    ['Deployed a 2', 48],
    ['Failures began', 60],
    ['Incident opened', 70],
  ])
})

test('failures in a service that raised no alarm, or long before it, are not the start', () => {
  // Service b fails too, but nothing was raised about it. A slow service has no failure to mark.
  expect(at([alarm('a', 'slow_requests')]).map(([label]) => label)).toEqual(['Deployed a 2', 'Incident opened'])
  const early = { ...activity, services: [{ service: 'a', buckets: [{ n: 1, requests: 2, failed: 1, first_failed: '2026-12-24T13:00:02Z', slowest_ms: 9 }, ...activity.services[0]!.buckets] }] }
  const found = marks(early, { opened_at: '2026-12-24T13:01:10Z', resolved_at: null, signals: [alarm('a')] })
  expect(found.find((m) => m.kind === 'failure')?.at).toBe(Date.parse('2026-12-24T13:01:00Z'))
})

test('a stray failure before a quiet spell is not where the failures began', () => {
  // Seen in a recorded deadlock: one unrelated error, a quiet minute, then the real ones.
  const buckets = [2, 30, 34].map((n) => ({ n, requests: 2, failed: 1, first_failed: new Date(Date.parse(activity.start) + n * 2000).toISOString(), slowest_ms: 9 }))
  const found = marks({ ...activity, services: [{ service: 'a', buckets }] }, { opened_at: '2026-12-24T13:01:10Z', resolved_at: null, signals: [alarm('a', 'exceptions')] })
  expect(found.find((m) => m.kind === 'failure')?.at).toBe(Date.parse('2026-12-24T13:01:00Z'))
})

test('an alarm raised after the incident opened does not move the start past the opening', () => {
  // Seen in the demo's deadlock: the worker's own alarm came a minute after the API's, and the mark followed it.
  const failed = (n: number) => ({ n, requests: 2, failed: 1, first_failed: new Date(Date.parse(activity.start) + n * 2000).toISOString(), slowest_ms: 9 })
  const services = [{ service: 'a', buckets: [failed(8), failed(16)] }, { service: 'b', buckets: [failed(24), failed(40)] }]
  const later = { ...alarm('b', 'exceptions'), first_seen: '2026-12-24T13:01:30Z' }
  const first = { ...alarm('a', 'exceptions'), first_seen: '2026-12-24T13:00:35Z' }
  const found = marks({ ...activity, services }, { opened_at: '2026-12-24T13:00:35Z', resolved_at: null, signals: [first, later] })
  expect(found.find((m) => m.kind === 'failure')?.at).toBe(Date.parse('2026-12-24T13:00:16Z'))
})

test('a release comes before the failures it caused, even when they share a stroke', () => {
  const shared = {
    ...activity,
    services: [{ service: 'a', buckets: [{ n: 30, requests: 2, failed: 1, first_failed: '2026-12-24T13:01:01.3Z', slowest_ms: 9 }] }],
    changes: [{ ...activity.changes[0]!, at: '2026-12-24T13:01:00.9Z' }],
  }
  const found = marks(shared, { opened_at: '2026-12-24T13:01:10Z', resolved_at: null, signals: [alarm('a')] })
  expect(found.map((m) => m.kind)).toEqual(['change', 'failure', 'opened'])
})

test('a fast failure still shows, and slower is taller', () => {
  expect(height(3, true)).toBeGreaterThan(height(3, false))
  expect(height(4000, false)).toBeGreaterThan(height(40, false))
  expect(height(90_000, false)).toBe(1)
})

test('labels that would overlap get their own lines', () => {
  expect(lanes([{ x: 10, label: 'Deployed a' }, { x: 11, label: 'Deployed b' }, { x: 40, label: 'Far away' }])).toEqual([0, 1, 0])
})

test('on a narrower chart the same labels take more lines', () => {
  // Seen at 1000 px: "Resolved" was printed over the release before it.
  const seen = [{ x: 30, label: 'Deployed storefront 3.8.0' }, { x: 80, label: 'Resolved' }]
  expect(lanes(seen, 0.7)).toEqual([0, 0])
  expect(lanes(seen, 1.25)).toEqual([0, 1])
})

test('the time printed after a label counts towards its width', () => {
  // Seen on a real incident: these three printed over each other.
  expect(lanes([{ x: 4, label: 'First failed request' }, { x: 21, label: 'Deployed storefront 3.8.0' }, { x: 65, label: 'Incident opened' }])).toEqual([0, 1, 0])
})
