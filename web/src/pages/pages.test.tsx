import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { routes } from '../routes'
import type { IncidentDetail, Role, Run, Step } from '../types'

// The network is the only thing faked: each test says what the server answers, and the real pages do the rest.
type Answer = unknown | ((body: unknown, url: URL) => unknown)
let server: Record<string, Answer>
let calls: { method: string; path: string; body: unknown }[]
const refuse = (status: number, message: string) => new Response(JSON.stringify({ error: { type: 'x', message } }), { status })

beforeEach(() => {
  calls = []
  vi.stubGlobal('fetch', async (input: string, init: RequestInit) => {
    const url = new URL(input, 'http://app')
    const body = init.body ? JSON.parse(String(init.body)) : undefined
    calls.push({ method: init.method!, path: url.pathname, body })
    const answer = server[`${init.method} ${url.pathname.replace('/api', '')}`]
    if (answer === undefined) return refuse(404, `No answer for ${init.method} ${url.pathname}`)
    const data = await (typeof answer === 'function' ? answer(body, url) : answer)
    return data instanceof Response ? data : new Response(JSON.stringify(data), { status: 200 })
  })
  Element.prototype.scrollIntoView = vi.fn()
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  localStorage.clear()
})
afterEach(cleanup)

const run: Run = {
  id: 'r1', incident_id: 'i1', status: 'diagnosed', model: 'm', created_at: '2026-12-24T13:16:00Z', started_at: '2026-12-24T13:16:00Z',
  finished_at: '2026-12-24T13:16:26Z', cost_usd: '0.06', reason: null, category: 'bad_deploy', summary: 'Release 1.5.0 raises KeyError.',
  confidence: 'high', suggested_fix: 'Roll back.', feedback: null,
  evidence: [
    { ref: 'C1', kind: 'change', id: 'c', trace_id: null, at: '2026-12-24T13:15:07Z', shows: 'the deploy' },
    { ref: 'L1', kind: 'log', id: 'log9', trace_id: null, at: '2026-12-24T13:15:08+00:00', shows: 'the first error' },
    { ref: 'T1', kind: 'trace', id: 't', trace_id: 'abc', at: '2026-12-24T13:15:09Z', shows: 'a failed checkout' },
  ],
}
const incident: IncidentDetail = {
  id: 'i1', title: 'shop-api keeps raising exceptions', severity: 'major', status: 'open', opened_at: '2026-12-24T13:15:13Z',
  last_signal_at: '2026-12-24T13:15:50Z', acknowledged_at: null, resolved_at: null, assignee: null, services: ['shop-api'],
  investigation: run, signals: [], events: [], investigations: [run], comments: [],
}
const step = (n: number, over: Partial<Step> = {}): Step => ({
  n, at: '2026-12-24T13:16:01Z', kind: 'tool', tool: 'search_logs', input: {}, output: '', is_error: false, duration_ms: 5, ...over,
})

function open(path: string, answers: Record<string, Answer> = {}, role: Role = 'responder') {
  server = {
    'GET /me': { user: { id: 'u', name: 'Ada', email: 'ada@example.com' }, workspaces: [{ id: 'w', name: 'Shop', role, is_demo: false }] },
    'GET /workspaces/w': { id: 'w', name: 'Shop', role, is_demo: false, ai_daily_cap_usd: '2.00', auto_investigate: false },
    'GET /workspaces/w/services': [{ name: 'shop-api', last_seen: '2026-12-24T13:15:50Z' }],
    'GET /workspaces/w/members': [{ id: 'u', name: 'Ada', email: 'ada@example.com', role }],
    'GET /workspaces/w/incidents': { incidents: [], next_cursor: null },
    'GET /workspaces/w/incidents/i1': incident,
    'GET /workspaces/w/incidents/i1/activity': { start: '2026-12-24T13:13:00Z', end: '2026-12-24T13:17:00Z', bucket_seconds: 2, services: [], changes: [] },
    'GET /workspaces/w/investigations/r1': { ...run, steps: [] },
    ...answers,
  }
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

test('signing in returns to the page that was asked for, and a wrong password says so', async () => {
  let signedIn = false
  const router = open('/w/w/incidents/i1?run=r1')
  const me = server['GET /me']
  server['GET /me'] = () => (signedIn ? me : refuse(401, 'Sign in first'))
  server['POST /auth/login'] = (body: { password: string }) => {
    signedIn = body.password === 'right'
    return signedIn ? {} : refuse(401, 'Email or password is wrong')
  }
  const attempt = async (password: string) => {
    fireEvent.change(await screen.findByLabelText('Email'), { target: { value: 'ada@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: password } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
  }
  await attempt('wrong')
  expect(await screen.findByRole('alert')).toHaveTextContent('Email or password is wrong')
  await waitFor(() => expect(screen.getByRole('button', { name: 'Sign in' })).toBeEnabled())
  await attempt('right')
  await screen.findByRole('heading', { name: incident.title })
  expect(router.state.location.pathname + router.state.location.search).toBe('/w/w/incidents/i1?run=r1')
})

test('a viewer reads everything and is offered nothing they may not do', async () => {
  open('/w/w/incidents/i1', {}, 'viewer')
  await screen.findByRole('heading', { name: 'A new release has a bug' })
  for (const name of [/acknowledge/i, /resolve/i, /investigate/i, /post comment/i, /it was right/i])
    expect(screen.queryByRole('button', { name })).toBeNull()
})

test('a responder acknowledges, and the page follows', async () => {
  open('/w/w/incidents/i1', { 'PATCH /workspaces/w/incidents/i1': (body: object) => ({ ...incident, ...body }) })
  fireEvent.click(await screen.findByRole('button', { name: 'Acknowledge' }))
  await screen.findByText('Acknowledged')
  expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ status: 'acknowledged' })
})

test('an older answer that arrives after a change does not undo it', async () => {
  const resolved = { ...incident, status: 'resolved' }
  let asked = 0
  let late: (answer: unknown) => void = () => {}
  open('/w/w/incidents/i1', {
    // The second read starts before the click below and is answered after it.
    'GET /workspaces/w/incidents/i1': () => (++asked === 1 ? resolved : new Promise((answer) => (late = answer))),
    'PATCH /workspaces/w/incidents/i1': (body: unknown) => ({ ...resolved, ...(body as object) }),
  })
  await waitFor(() => expect(asked).toBe(2))
  fireEvent.click(await screen.findByRole('button', { name: 'Reopen' }))
  await screen.findByRole('button', { name: 'Acknowledge' })
  await act(async () => {
    late(resolved)
    await new Promise((r) => setTimeout(r, 20))
  })
  expect(screen.getByRole('button', { name: 'Acknowledge' })).toBeInTheDocument()
})

test('a choice stays as chosen while it is being saved', async () => {
  open('/w/w/incidents/i1', { 'PATCH /workspaces/w/incidents/i1': () => new Promise(() => {}) })
  await screen.findByRole('option', { name: 'Ada' })
  fireEvent.change(screen.getByLabelText('Assigned to'), { target: { value: 'u' } })
  await waitFor(() => expect(screen.getByLabelText('Assigned to')).toBeDisabled())
  expect(screen.getByLabelText('Assigned to')).toHaveValue('u')
  cleanup()
  open('/w/w/settings', { 'PATCH /workspaces/w/members/u': () => new Promise(() => {}) }, 'owner')
  fireEvent.change(await screen.findByLabelText('Role of Ada'), { target: { value: 'viewer' } })
  await waitFor(() => expect(screen.getByLabelText('Role of Ada')).toBeDisabled())
  expect(screen.getByLabelText('Role of Ada')).toHaveValue('viewer')
})

test('a live investigation asks only for new steps, keeps the old ones and ends on the diagnosis', async () => {
  const asked: string[] = []
  const answers = [
    { ...run, status: 'running', finished_at: null, category: null, steps: [step(1, { tool: 'list_changes' })] },
    { ...run, status: 'running', finished_at: null, category: null, steps: [step(2, { kind: 'note', tool: null, output: 'Checking the release.' })] },
    { ...run, steps: [step(3, { tool: 'submit_diagnosis' })] },
  ]
  const live = { ...incident, investigations: [{ ...run, status: 'running' as const }] }
  open('/w/w/incidents/i1', {
    'GET /workspaces/w/incidents/i1': () => (asked.length < 3 ? live : incident),
    'GET /workspaces/w/investigations/r1': (_: unknown, url: URL) => {
      asked.push(url.searchParams.get('after_step')!)
      return answers[asked.length - 1]
    },
  })
  await screen.findByText('Gave its diagnosis', {}, { timeout: 4000 })
  expect(asked).toEqual(['0', '1', '2'])
  expect(screen.getByText('Listed releases and setting changes')).toBeInTheDocument()
  expect(screen.getByText('Checking the release.')).toBeInTheDocument()
  await screen.findByRole('heading', { name: 'A new release has a bug' })
})

test('text from logs, comments and the agent is shown as text, never as markup', async () => {
  const nasty = '<img src=x onerror="alert(1)">'
  open('/w/w/incidents/i1', {
    'GET /workspaces/w/incidents/i1': { ...incident, comments: [{ id: 'c', body: nasty, created_at: '2026-12-24T13:20:00Z', author: 'Ada' }] },
    'GET /workspaces/w/investigations/r1': { ...run, summary: nasty, steps: [step(1, { output: nasty })] },
  })
  await waitFor(() => expect(screen.getAllByText(nasty)).toHaveLength(3))
  expect(document.querySelector('img')).toBeNull()
})

test('evidence opens the log, the request or the moment on the chart it names', async () => {
  open('/w/w/incidents/i1')
  const evidence = within((await screen.findByRole('heading', { name: 'Evidence' })).parentElement!)
  expect(evidence.getAllByRole('link').map((a) => a.getAttribute('href'))).toEqual([
    '/w/w/incidents/i1?run=r1&at=2026-12-24T13%3A15%3A07Z',
    '/w/w/incidents/i1/logs?at=2026-12-24T13%3A15%3A08%2B00%3A00&log=log9',
    '/w/w/incidents/i1/traces/abc',
  ])
})

test('a changed incident stays marked, through other pages and reloads, until it is opened', async () => {
  const listed = (over: object = {}) => ({ incidents: [{ ...incident, ...over }, { ...incident, id: 'i2', title: 'Another' }], next_cursor: null })
  const row = async (title: string) => (await screen.findByRole('link', { name: title })).closest('tr')!
  open('/w/w/incidents', { 'GET /workspaces/w/incidents': listed() })
  expect(await row(incident.title)).not.toHaveTextContent(/updated|new/i)
  cleanup()
  const later = { 'GET /workspaces/w/incidents': listed({ status: 'resolved' }), 'GET /workspaces/w/incidents/i1': { ...incident, status: 'resolved' } }
  open('/w/w/incidents', later)
  expect(await row(incident.title)).toHaveTextContent('Updated')
  cleanup()
  open('/w/w/incidents', later)
  expect(await row(incident.title)).toHaveTextContent('Updated')
  expect(await row('Another')).not.toHaveTextContent('Updated')
  fireEvent.click(screen.getByRole('link', { name: incident.title }))
  fireEvent.click(await screen.findByRole('link', { name: 'Incidents', current: false }).catch(() => screen.getAllByRole('link', { name: 'Incidents' })[1]!))
  expect(await row(incident.title)).not.toHaveTextContent('Updated')
})

test('a time the agent asked about is read as UTC, however it wrote it', async () => {
  const at = (n: number, at: string) => step(n, { tool: 'compare_windows', input: { at } })
  open('/w/w/incidents/i1', {
    'GET /workspaces/w/investigations/r1': { ...run, steps: [at(1, '2026-12-24T13:15:01'), at(2, '13:15:02'), at(3, '2026-12-24T13:15:03Z'), at(4, '2026-12-24T18:15:04+05:00')] },
  })
  for (const second of [1, 2, 3, 4]) expect(await screen.findByText(`at 13:15:0${second}`)).toBeInTheDocument()
})

test('the keyboard meets the steps where the page shows them', async () => {
  const after = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
  open('/w/w/incidents/i1', { 'GET /workspaces/w/incidents/i1': { ...incident, investigation: null, investigations: [] } })
  expect(after(await screen.findByRole('button', { name: 'Investigate' }), screen.getByLabelText('Add a comment'))).toBe(true)
  cleanup()
  open('/w/w/incidents/i1')
  expect(after(await screen.findByLabelText('Add a comment'), await screen.findByRole('button', { name: 'Investigate again' }))).toBe(true)
})

test('a lookup that failed says so in words', async () => {
  open('/w/w/incidents/i1', { 'GET /workspaces/w/investigations/r1': { ...run, steps: [step(1, { tool: 'get_trace', is_error: true })] } })
  expect((await screen.findByText('Read a trace')).closest('li')).toHaveTextContent('This lookup failed')
})

test('an invite says who asked and for what before it is accepted', async () => {
  window.location.hash = '#a-token'
  open('/invite', { 'POST /invites/preview': { workspace: 'Payments team', role: 'viewer', invited_by: 'Grace' } })
  await screen.findByRole('heading', { name: 'Join Payments team' })
  expect(screen.getByText(/Grace invited you as a viewer/)).toBeInTheDocument()
  window.location.hash = ''
})

test('runs that found nothing, failed or are unsure say so as plainly as the others', async () => {
  const shown = (over: Partial<Run>) => {
    const r = { ...run, ...over }
    open('/w/w/incidents/i1', { 'GET /workspaces/w/incidents/i1': { ...incident, investigations: [r] }, 'GET /workspaces/w/investigations/r1': { ...r, steps: [] } })
  }
  const none = { category: null, confidence: null, summary: null, suggested_fix: null, evidence: [] }
  shown({ ...none, status: 'inconclusive', reason: 'It ran out of lookups.' })
  await screen.findByRole('heading', { name: 'The cause isn’t clear' })
  expect(screen.getByText('It ran out of lookups.')).toBeInTheDocument()
  cleanup()
  shown({ ...none, status: 'failed', reason: 'The model’s API answered 401.' })
  await screen.findByRole('heading', { name: 'The investigation failed' })
  expect(screen.getByText('The model’s API answered 401.')).toBeInTheDocument()
  cleanup()
  shown({ confidence: 'low' })
  await screen.findByText(/Low confidence/)
})
