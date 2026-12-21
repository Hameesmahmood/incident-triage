import { afterEach, expect, test, vi } from 'vitest'
import { api, ApiError } from './api'

afterEach(() => vi.unstubAllGlobals())

test('sends the CSRF header and JSON body', async () => {
  const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ id: 1 }), { status: 201 }))
  vi.stubGlobal('fetch', fetch)

  expect(await api('/workspaces', { method: 'POST', body: { name: 'Ops' } })).toEqual({ id: 1 })
  const [url, init] = fetch.mock.calls[0]
  expect(url).toBe('/api/workspaces')
  expect(init.headers).toMatchObject({ 'x-requested-with': 'triage', 'content-type': 'application/json' })
  expect(init.body).toBe('{"name":"Ops"}')
})

test('turns the error shape into an ApiError', async () => {
  const body = { error: { type: 'forbidden', message: 'This needs the admin role or higher' } }
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status: 403 })))

  const err = (await api('/workspaces/x', { method: 'PATCH', body: {} }).catch((e) => e)) as ApiError
  expect(err).toBeInstanceOf(ApiError)
  expect([err.status, err.type, err.message]).toEqual([403, 'forbidden', 'This needs the admin role or higher'])
})
