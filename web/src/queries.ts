import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { useOutletContext, useSearchParams } from 'react-router'
import { api } from './api'
import type { IncidentDetail, Me, Overview, Run, Step } from './types'

export type Here = { ws: Me['workspaces'][number]; me: Me['user'] }
/** The workspace in the address and the person signed in. */
export const useHere = () => useOutletContext<Here>()

/** What the pages inside an incident share: the incident and the investigation being looked at. */
export type Inside = Here & { incident: IncidentDetail; run: (Run & { steps?: Step[] }) | undefined; base: string }
export const useInside = () => useOutletContext<Inside>()

export const useMe = () => useQuery({ queryKey: ['me'], queryFn: () => api<Me>('/me'), retry: false })

export const isActive = (run: { status: string } | null | undefined) =>
  run?.status === 'queued' || run?.status === 'running'

export const useIncident = (ws: string, id: string) =>
  useQuery({
    queryKey: ['incident', ws, id],
    queryFn: () => api<IncidentDetail>(`/workspaces/${ws}/incidents/${id}`),
    // Teammates act on it too, and the detector adds to it while it lasts.
    refetchInterval: (q) => (q.state.data?.status === 'resolved' && !isActive(q.state.data.investigations[0]) ? false : 5000),
  })

/** An investigation and its steps. While it runs, each poll asks only for the steps it doesn't have yet. */
export function useRun(ws: string, id: string | undefined) {
  const client = useQueryClient()
  const key = ['run', ws, id]
  const run = useQuery({
    queryKey: key,
    enabled: id !== undefined,
    queryFn: async () => {
      const have = client.getQueryData<Run & { steps: Step[] }>(key)?.steps ?? []
      const next = await api<Run & { steps: Step[] }>(
        `/workspaces/${ws}/investigations/${id}?after_step=${have.at(-1)?.n ?? 0}`,
      )
      return { ...next, steps: [...have, ...next.steps] }
    },
    refetchInterval: (q) => (isActive(q.state.data) ? 1000 : false),
  })
  const status = run.data?.status
  useEffect(() => {
    // The incident carries the result too; don't wait for its own next poll.
    if (status && !isActive({ status })) void client.invalidateQueries({ queryKey: ['incident', ws] })
  }, [status, client, ws])
  return run
}

export const useServices = (ws: string) =>
  useQuery({
    queryKey: ['services', ws],
    queryFn: () => api<{ name: string; first_seen: string; last_seen: string }[]>(`/workspaces/${ws}/services`),
    staleTime: 60_000,
  })

/** Each service keeps one ink wherever it is drawn, by the order they first reported in, so a new one recolours
 * nothing. Past the fourth they share a neutral one; all are labelled. */
export function usePens(ws: string) {
  const services = [...(useServices(ws).data ?? [])].sort((a, b) => a.first_seen.localeCompare(b.first_seen) || a.name.localeCompare(b.name))
  return (service: string) => {
    const i = services.findIndex((s) => s.name === service)
    return i >= 0 && i < 4 ? `pen-${i}` : 'pen-rest'
  }
}

/* The site admin's pages. */
export const useOverview = () => useQuery({ queryKey: ['admin', 'overview'], queryFn: () => api<Overview>('/admin/overview'), refetchInterval: 15_000 })

/** One of the two long lists, searched by the words in the address. */
export function useList<T>(what: 'users' | 'workspaces') {
  const [params, setParams] = useSearchParams()
  const words = params.get('q') ?? ''
  const list = useInfiniteQuery({
    queryKey: ['admin', what, words],
    initialPageParam: '',
    queryFn: ({ pageParam }) =>
      api<{ next_cursor: string | null } & Record<typeof what, T[]>>(`/admin/${what}?${new URLSearchParams({ ...(words && { q: words }), ...(pageParam && { cursor: pageParam }) })}`),
    getNextPageParam: (last) => last.next_cursor,
  })
  const rows = list.data?.pages.flatMap((p) => p[what])
  return { list, rows, words, search: (q: string) => setParams(q ? { q } : {}) }
}
