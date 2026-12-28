import { expect, test } from 'vitest'
import { ago, clock, dayAndTime, duration, money, resultText } from './words'

test('times are shown in UTC, whatever the offset they came with', () => {
  expect(clock('2026-12-24T14:15:07.922593+01:00', true)).toBe('13:15:07.922')
  expect(dayAndTime('2026-12-31T23:59:00-05:00')).toBe('1 Jan, 04:59')
})

test('ages, durations and money read naturally', () => {
  const now = Date.parse('2026-12-28T12:00:00Z')
  expect(['2026-12-28T11:59:40Z', '2026-12-28T11:20:00Z', '2026-12-27T10:00:00Z', '2026-12-24T12:00:00Z'].map((t) => ago(t, now))).toEqual(['just now', '40 min ago', '26 h ago', '24 Dec, 12:00'])
  expect([0.2, 42.4, 1234, 45_000, 95_000].map(duration)).toEqual(['<1 ms', '42 ms', '1.2 s', '45 s', '1 min 35 s'])
  expect([0, '0.070837', '2.00'].map(money)).toEqual(['$0.00', '$0.071', '$2.00'])
})

test('a list never makes an unfinished or unsure run look like an answer', () => {
  expect(resultText({ status: 'inconclusive', category: null, confidence: null })).toBe('No clear cause')
  expect(resultText({ status: 'diagnosed', category: 'deadlock', confidence: 'low' })).toBe('Deadlock')
  expect(resultText(null)).toBe('Not investigated')
})
