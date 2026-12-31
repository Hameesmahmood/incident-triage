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
    'GET /me': { user: { id: 'u', name: 'Ada', email: 'ada@example.com', is_visitor: false }, workspaces: [{ id: 'w', name: 'Shop', role, is_demo: false }] },
    'GET /workspaces/w': { id: 'w', name: 'Shop', role, is_demo: false, ai_daily_cap_usd: '2.00', auto_investigate: false },
    'GET /workspaces/w/services': [{ name: 'shop-api', last_seen: '2026-12-24T13:15:50Z' }],
    'GET /workspaces/w/members': [{ id: 'u', name: 'Ada', email: 'ada@example.com', role }],
    'GET /workspaces/w/incidents': { incidents: [], next_cursor: null },
    'GET /workspaces/w/incidents/i1': incident,
    'GET /workspaces/w/incidents/i1/activity': { start: '2026-12-24T13:13:00Z', end: '2026-12-24T13:17:00Z', bucket_seconds: 2, services: [], changes: [] },
    'GET /workspaces/w/investigations/r1': { ...run, steps: [] },
    'GET /auth/demo': { available: false },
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

test('incidents are searched by words that stay in the address', async () => {
  const asked: (string | null)[] = []
  const router = open('/w/w/incidents?status=open', {
    'GET /workspaces/w/incidents': (_: unknown, url: URL) => {
      asked.push(url.searchParams.get('q'))
      return { incidents: url.searchParams.get('q') ? [] : [incident], next_cursor: null }
    },
  })
  await screen.findByRole('link', { name: incident.title })
  fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'pool & timeout' } })
  fireEvent.click(screen.getByRole('button', { name: 'Search incidents' }))
  await screen.findByRole('heading', { name: 'No incidents match' })
  expect(asked).toEqual([null, 'pool & timeout'])
  expect(router.state.location.search).toBe('?status=open&q=pool+%26+timeout')
  fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
  await screen.findByRole('link', { name: incident.title })
  expect(screen.getByLabelText('Search')).toHaveValue('')
})

test('an alert channel shows its secret once, and a test says how it went', async () => {
  const channel = { id: 'c1', kind: 'webhook', name: 'Pager', host: 'hooks.example.com', created_at: '2026-12-29T10:00:00Z', added_by: 'Ada', last: null as object | null }
  let channels: object[] = []
  const at = '2026-12-29T10:01:00Z'
  open(
    '/w/w/settings',
    {
      'GET /workspaces/w/invites': [],
      'GET /workspaces/w/ingest-tokens': [],
      'GET /workspaces/w/alert-channels': () => {
        const now = channels
        // The next look finds the test done.
        channels = channels.map((c) => ({ ...c, last: (c as typeof channel).last && { at, sent: false, error: 'The server answered 500', test: true, next_try: null } }))
        return now
      },
      'POST /workspaces/w/alert-channels': () => {
        channels = [channel]
        return { ...channel, secret: 'whsec_abc' }
      },
      'POST /workspaces/w/alert-channels/c1/test': () => {
        channels = [{ ...channel, last: { at, sent: false, error: null, test: true, next_try: null } }]
        return null
      },
    },
    'admin',
  )
  fireEvent.change(await screen.findByLabelText('Send to'), { target: { value: 'webhook' } })
  fireEvent.change(screen.getByLabelText('Name of the channel'), { target: { value: 'Pager' } })
  fireEvent.change(screen.getByLabelText(/^Address/), { target: { value: 'https://hooks.example.com/x' } })
  fireEvent.click(screen.getByRole('button', { name: 'Add channel' }))
  await screen.findByText('whsec_abc')
  expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ kind: 'webhook', name: 'Pager', url: 'https://hooks.example.com/x' })
  const row = (await screen.findByText('Pager')).closest('tr')!
  expect(row).toHaveTextContent('hooks.example.com, added by Ada')
  expect(row).toHaveTextContent('Nothing sent yet')
  fireEvent.click(within(row).getByRole('button', { name: 'Send a test' }))
  await waitFor(() => expect(row).toHaveTextContent('Sending the test'))
  await waitFor(() => expect(row).toHaveTextContent('The test wasn’t delivered. The server answered 500'), { timeout: 4000 })
})

test('the audit log says in words who did what, page by page', async () => {
  const entry = (id: number, action: string, detail: object, over: object = {}) => ({ id, at: '2026-12-29T09:30:00Z', actor_id: 'u', actor: 'Ada', action, detail, member: null, ...over })
  open(
    '/w/w/settings/audit-log',
    {
      'GET /workspaces/w/audit-log': (_: unknown, url: URL) =>
        url.searchParams.get('cursor') === '5'
          ? { entries: [entry(4, 'something.new', {})], next_cursor: null }
          : {
              entries: [
                entry(9, 'workspace.updated', { ai_daily_cap_usd: '3.50', auto_investigate: 'True' }),
                entry(8, 'member.role_changed', { user_id: 'b', old: 'viewer', new: 'admin' }, { member: 'Bob' }),
                entry(7, 'member.removed', { user_id: 'b', role: 'admin' }, { member: 'Bob', actor: 'Bob', actor_id: 'b' }),
                entry(6, 'lab.failure_started', { category: 'deadlock' }),
                entry(5, 'invite.accepted', { role: 'admin' }, { actor: 'Bob', actor_id: 'b' }),
              ],
              next_cursor: 5,
            },
    },
    'admin',
  )
  await screen.findByText(/set the daily limit to \$3.50 and turned automatic investigations on/)
  const rows = () => screen.getAllByRole('row').slice(1).map((r) => r.firstChild!.textContent)
  expect(rows().slice(1)).toEqual([
    'Ada changed Bob’s role from viewer to admin',
    'Bob left the workspace',
    'Ada broke the sample shop: deadlock',
    'Bob joined as an admin',
  ])
  fireEvent.click(screen.getByRole('button', { name: 'Show older changes' }))
  await screen.findByText(/something.new/)
  expect(rows()).toHaveLength(6)
})

const demo = { id: 'w', name: 'Demo', role: 'viewer', is_demo: true }
const visitor = { id: 'v', name: 'Visitor', email: 'visitor@demo.invalid', is_visitor: true }

test('the demo opens from the sign-in page, only where there is one, and says it can’t be changed', async () => {
  let inside = false
  const me = () => (inside ? { user: visitor, workspaces: [demo] } : refuse(401, 'Sign in first'))
  open('/', { 'GET /me': me })
  await screen.findByRole('heading', { name: 'Sign in' })
  await waitFor(() => expect(calls.some((c) => c.path === '/api/auth/demo')).toBe(true))
  expect(screen.queryByRole('button', { name: 'Open the demo' })).toBeNull()
  cleanup()
  open('/', { 'GET /me': me, 'GET /auth/demo': { available: true }, 'POST /auth/demo': () => ((inside = true), null) })
  fireEvent.click(await screen.findByRole('button', { name: 'Open the demo' }))
  await screen.findByRole('heading', { name: 'Incidents' })
  expect(screen.getByRole('link', { name: 'Create an account' })).toHaveAttribute('href', '/signup')
  expect(screen.queryByRole('option', { name: 'New workspace…' })).toBeNull()
})

test('a new account starts with a workspace of its own, not in the demo', async () => {
  const router = open('/', { 'GET /me': { user: { ...visitor, is_visitor: false }, workspaces: [demo] } })
  await screen.findByRole('heading', { name: 'Create a workspace' })
  fireEvent.click(screen.getByRole('link', { name: 'Look at the demo first' }))
  expect(router.state.location.pathname).toBe('/w/w/incidents')
})

test('someone looking at the demo is told how to use an invite', async () => {
  window.location.hash = '#a-token'
  open('/invite', { 'GET /me': { user: visitor, workspaces: [demo] }, 'POST /invites/preview': () => refuse(403, 'This demo is read-only') })
  await screen.findByRole('heading', { name: 'Create an account to join' })
  expect(screen.getByRole('link', { name: 'Create an account' })).toBeInTheDocument()
  expect(calls.some((c) => c.path === '/api/invites/preview')).toBe(false)
  window.location.hash = ''
})

test('addresses are left out where the server leaves them out', async () => {
  open('/w/w/settings', { 'GET /workspaces/w/members': [{ id: 'b', name: 'Bob', email: null, role: 'owner' }] }, 'viewer')
  expect((await screen.findByText('Bob')).closest('td')).toHaveTextContent(/^Bob$/)
  expect(screen.queryByRole('link', { name: /audit log/i })).toBeNull()
})

test('an old incident says where its logs and traces went', async () => {
  const old = { ...incident, opened_at: '2026-01-01T00:00:00Z', last_signal_at: '2026-01-01T00:01:00Z' }
  const gone = { 'GET /workspaces/w/incidents/i1': old, 'GET /workspaces/w/logs': { logs: [], next_cursor: null } }
  open('/w/w/incidents/i1/logs', gone)
  // On the chart and in the list.
  await waitFor(() => expect(screen.getAllByText(/deleted after 7 days/)).toHaveLength(2))
  cleanup()
  open('/w/w/incidents/i1/traces/abc', { ...gone, 'GET /workspaces/w/traces/abc': () => refuse(404, 'Trace not found') })
  await waitFor(() => expect(screen.getAllByText(/deleted after 7 days/)).toHaveLength(2))
})

test('a server that takes long to answer is explained', async () => {
  vi.useFakeTimers()
  try {
    open('/', { 'GET /me': () => new Promise(() => {}) })
    expect(screen.queryByText(/wake up/)).toBeNull()
    await act(() => vi.advanceTimersByTimeAsync(5000))
    expect(screen.getByText(/wake up/)).toBeInTheDocument()
  } finally {
    vi.useRealTimers()
  }
})

test('the demo says its verdicts come from what was really broken, not from a person', async () => {
  const feedback = { correct: true, category: null, note: '', at: '2026-12-24T13:20:00Z', by: null }
  const judged = { ...run, feedback }
  const answers = {
    'GET /me': { user: visitor, workspaces: [demo] },
    'GET /workspaces/w/incidents/i1': { ...incident, investigations: [judged] },
    'GET /workspaces/w/investigations/r1': { ...judged, steps: [] },
  }
  open('/w/w/incidents/i1', answers)
  await screen.findByText('Right. This is how the sample shop was broken on purpose')
  cleanup()
  const none = { ...judged, status: 'inconclusive' as const, category: null, feedback: { ...feedback, correct: false, category: 'worker_crash' } }
  open('/w/w/incidents/i1', {
    ...answers,
    'GET /workspaces/w/incidents/i1': { ...incident, investigations: [none] },
    'GET /workspaces/w/investigations/r1': { ...none, steps: [] },
  })
  await screen.findByText('The sample shop was broken on purpose: crashing worker')
})

const boss = { id: 'b', name: 'Grace', email: 'grace@example.com', is_visitor: false, is_site_admin: true }
const account = {
  id: 'u2', name: 'Bob', email: 'bob@example.com', created_at: '2026-12-20T10:00:00Z', last_seen_at: null, disabled_at: null,
  is_visitor: false, is_site_admin: false, live_runs: false, workspace_count: 2, sessions: 1, reset_expires_at: null,
  workspaces: [{ id: 'w1', name: 'Bob’s own', role: 'owner', members: 1 }, { id: 'w2', name: 'Shared', role: 'viewer', members: 3 }],
}
const overview = {
  worker: { at: null, running: false, investigates: null, daily_cap_usd: null },
  investigations: { waiting: 0, waiting_since: null, failed: [] },
  spent_today_usd: '0.25', database: { bytes: 900 * 1024 * 1024, limit_bytes: 1024 * 1024 * 1024 },
  accounts: { total: 3, new: 1, disabled: 0 }, workspaces: 2, live_runs_open: false,
}
const asBoss = (answers: Record<string, Answer>) => ({ 'GET /me': { user: boss, workspaces: [] }, 'GET /admin/overview': overview, ...answers })

test('only a site admin finds the site admin’s pages', async () => {
  open('/admin/users')
  await screen.findByRole('heading', { name: 'There’s no page here' })
  expect(calls.some((c) => c.path.includes('/admin'))).toBe(false)
  cleanup()
  open('/w/w/incidents')
  await screen.findByRole('heading', { name: 'Incidents' })
  expect(screen.queryByRole('link', { name: 'Site admin' })).toBeNull()
  cleanup()
  open('/w/w/incidents', { 'GET /me': { user: boss, workspaces: [{ id: 'w', name: 'Shop', role: 'owner', is_demo: false }] } })
  expect(await screen.findByRole('link', { name: 'Site admin' })).toHaveAttribute('href', '/admin')
})

test('the overview says what needs attention', async () => {
  open('/admin', asBoss({}))
  await screen.findByText('Not running.')
  expect(screen.getByText('900 MB of 1 GB, 88% full')).toHaveClass('warn')
  cleanup()
  const worker = { at: '2026-12-30T10:00:00Z', running: true, investigates: true, daily_cap_usd: '5.00' }
  const failed = [{ id: 'i1', at: '2026-12-30T09:00:00Z', reason: 'The model’s API could not be reached.', workspace_id: 'w2', workspace: 'Shared' }]
  const investigations = { waiting: 2, waiting_since: '2026-12-20T10:00:00Z', failed }
  open('/admin', asBoss({ 'GET /admin/overview': { ...overview, worker, investigations } }))
  await screen.findByText('Running')
  expect(screen.getByText('$0.25 of $5.00')).toBeInTheDocument()
  expect(screen.getByText(/^2, the oldest from/)).toBeInTheDocument()
  expect(screen.getByText('Only for accounts you allow')).toBeInTheDocument()
  expect(screen.getByText('The model’s API could not be reached.')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Shared' })).toHaveAttribute('href', '/admin/workspaces/w2')
})

test('a reset link needs the admin’s own password, and is shown once made', async () => {
  open('/admin/users/u2', asBoss({
    'GET /admin/users/u2': account,
    'POST /admin/users/u2/reset-link': (b: { password: string }) => (b.password === 'right' ? { token: 'tok' } : refuse(403, 'That isn’t your password')),
  }))
  fireEvent.click(await screen.findByRole('button', { name: 'Create a reset link' }))
  const attempt = (password: string) => {
    fireEvent.change(screen.getByLabelText(/Your password/), { target: { value: password } })
    fireEvent.click(screen.getByRole('button', { name: 'Create the link' }))
  }
  attempt('wrong')
  expect(await screen.findByRole('alert')).toHaveTextContent('That isn’t your password')
  await waitFor(() => expect(screen.getByRole('button', { name: 'Create the link' })).toBeEnabled())
  attempt('right')
  expect(await screen.findByText(`${location.origin}/reset#tok`)).toBeInTheDocument()
})

test('turning an account off asks first, and deleting it says what goes along', async () => {
  const router = open('/admin/users/u2', asBoss({
    'GET /admin/users/u2': account,
    'GET /admin/users': { users: [], next_cursor: null },
    'PATCH /admin/users/u2': account,
    'POST /admin/users/u2/delete': () => new Response(null, { status: 204 }),
  }))
  fireEvent.click(await screen.findByRole('button', { name: 'Turn off' }))
  expect(calls.some((c) => c.method === 'PATCH')).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'Turn off Bob’s account' }))
  await waitFor(() => expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ disabled: true }))
  expect(screen.getByText(/Nobody else is in “Bob’s own”/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Delete this account' }))
  fireEvent.change(screen.getByLabelText(/Your password/), { target: { value: 'right' } })
  fireEvent.click(screen.getByRole('button', { name: 'Delete Bob’s account' }))
  await waitFor(() => expect(router.state.location.pathname).toBe('/admin/users'))
  expect(calls.find((c) => c.path.endsWith('/delete'))?.body).toEqual({ password: 'right' })
})

test('giving an account more asks for the password, and taking it away does not', async () => {
  const patched = () => calls.filter((c) => c.method === 'PATCH').map((c) => c.body)
  const fill = () => fireEvent.change(screen.getByLabelText(/Your password/), { target: { value: 'right' } })
  open('/admin/users/u2', asBoss({ 'GET /admin/users/u2': { ...account, disabled_at: '2026-12-29T10:00:00Z' }, 'PATCH /admin/users/u2': account }))
  fireEvent.click(await screen.findByRole('button', { name: 'Allow live investigations' }))
  expect(patched()).toEqual([])
  fill()
  fireEvent.click(screen.getByRole('button', { name: 'Allow Bob' }))
  await waitFor(() => expect(patched()).toEqual([{ live_runs: true, password: 'right' }]))
  await waitFor(() => expect(screen.queryByLabelText(/Your password/)).toBeNull())
  fireEvent.click(screen.getByRole('button', { name: 'Turn on again' }))
  fill()
  fireEvent.click(screen.getByRole('button', { name: 'Turn on Bob’s account' }))
  await waitFor(() => expect(patched()[1]).toEqual({ disabled: false, password: 'right' }))
  cleanup()
  calls = []
  open('/admin/users/u2', asBoss({ 'GET /admin/users/u2': { ...account, live_runs: true }, 'PATCH /admin/users/u2': account }))
  fireEvent.click(await screen.findByRole('button', { name: 'Stop allowing it' }))
  fireEvent.click(screen.getByRole('button', { name: 'Stop allowing Bob' }))
  await waitFor(() => expect(patched()).toEqual([{ live_runs: false }]))
})

test('another site admin is out of reach', async () => {
  open('/admin/users/u2', asBoss({ 'GET /admin/users/u2': { ...account, is_site_admin: true } }))
  await screen.findByText(/another site admin/)
  for (const name of [/reset link/i, /turn off/i, /delete/i, /sign out everywhere/i]) expect(screen.queryByRole('button', { name })).toBeNull()
})

test('a site admin pauses a workspace', async () => {
  const w = { id: 'w1', name: 'Shop', created_at: '2026-12-20T10:00:00Z', is_demo: false, ai_daily_cap_usd: '2.00', ai_paused: false, members: 1, owners: [account], records: 1200, incidents: 1, spent_usd: '0.31' }
  open('/admin/workspaces/w1', asBoss({ 'GET /admin/workspaces/w1': w, 'PATCH /admin/workspaces/w1': { ...w, ai_paused: true } }))
  fireEvent.click(await screen.findByRole('checkbox', { name: /Pause all/ }))
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await screen.findByText('Saved')
  expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ ai_daily_cap_usd: '2.00', ai_paused: true })
  // Pausing asks for nothing. Letting it spend more does.
  expect(screen.queryByLabelText(/Your password/)).toBeNull()
  fireEvent.change(screen.getByLabelText(/Most to spend/), { target: { value: '5.00' } })
  fireEvent.change(await screen.findByLabelText(/Your password/), { target: { value: 'right' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(calls.filter((c) => c.method === 'PATCH')[1]?.body).toEqual({ ai_daily_cap_usd: '5.00', ai_paused: true, password: 'right' }))
})

test('a reset link sets a new password without being signed in', async () => {
  window.location.hash = '#tok'
  try {
    open('/reset', { 'GET /me': () => refuse(401, 'Sign in first'), 'POST /auth/reset': () => new Response(null, { status: 204 }) })
    fireEvent.change(await screen.findByLabelText(/New password/), { target: { value: 'another horse 2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Change password' }))
    await screen.findByRole('heading', { name: 'Your password is changed' })
    expect(calls.find((c) => c.path === '/api/auth/reset')?.body).toEqual({ token: 'tok', password: 'another horse 2' })
  } finally {
    window.location.hash = ''
  }
})
