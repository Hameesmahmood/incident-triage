import { useInfiniteQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { api } from '../api'
import { Empty, ErrorNote, Loading, SeverityMark, StatusMark } from '../components/ui'
import { useHere, useServices } from '../queries'
import type { Incident } from '../types'
import { ago, dayAndTime, resultText } from '../words'

const FILTERS = [
  ['', 'All'],
  ['open', 'Open'],
  ['acknowledged', 'Acknowledged'],
  ['resolved', 'Resolved'],
]

const stateOf = (i: Incident) => `${i.status}|${i.severity}|${i.investigation?.status}|${i.assignee?.id}`

/** Which rows changed since this list was first shown, so an update isn't missed while looking elsewhere. */
function useChanged(rows: Incident[] | undefined, view: string) {
  const [first, setFirst] = useState<{ view: string; seen: Map<string, string> } | null>(null)
  if (rows && first?.view !== view) setFirst({ view, seen: new Map(rows.map((r) => [r.id, stateOf(r)])) })
  if (!rows || first?.view !== view) return () => false
  const { seen } = first
  const newest = rows.findIndex((r) => seen.has(r.id))
  return (r: Incident, i: number) => (seen.has(r.id) ? seen.get(r.id) !== stateOf(r) : i < newest || newest < 0)
}

export default function Incidents() {
  const { ws } = useHere()
  const [params, setParams] = useSearchParams()
  const status = params.get('status') ?? ''
  const service = params.get('service') ?? ''
  const services = useServices(ws.id)
  const list = useInfiniteQuery({
    queryKey: ['incidents', ws.id, status, service],
    initialPageParam: '',
    queryFn: ({ pageParam }) => {
      const q = new URLSearchParams({ ...(status && { status }), ...(service && { service }), ...(pageParam && { cursor: pageParam }) })
      return api<{ incidents: Incident[]; next_cursor: string | null }>(`/workspaces/${ws.id}/incidents?${q}`)
    },
    getNextPageParam: (last) => last.next_cursor,
    refetchInterval: 5000,
  })
  const rows = list.data?.pages.flatMap((p) => p.incidents)
  const changed = useChanged(rows, `${status}|${service}`)
  const filter = (name: string, value: string) =>
    setParams((old) => {
      if (value) old.set(name, value)
      else old.delete(name)
      return old
    })

  return (
    <>
      <title>Incidents</title>
      <h1>Incidents</h1>
      <div className="filters">
        <div className="choices" role="group" aria-label="Status">
          {FILTERS.map(([value, name]) => (
            <button key={value} type="button" aria-pressed={status === value} onClick={() => filter('status', value!)}>
              {name}
            </button>
          ))}
        </div>
        <label>
          <span>Service</span>
          <select value={service} onChange={(e) => filter('service', e.target.value)}>
            <option value="">All services</option>
            {services.data?.map((s) => (
              <option key={s.name}>{s.name}</option>
            ))}
          </select>
        </label>
      </div>
      <ErrorNote error={list.error} retry={() => void list.refetch()} />
      {list.isPending ? (
        <Loading label="Loading incidents" rows={6} />
      ) : rows?.length ? (
        <table className="incidents">
          <thead>
            <tr>
              <th>Incident</th>
              <th>Severity</th>
              <th>Status</th>
              <th>Cause</th>
              <th>Assigned to</th>
              <th className="number">Opened</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((i, n) => (
              <tr key={i.id} className={changed(i, n) ? 'changed' : undefined}>
                <td className="title">
                  <Link to={i.id}>{i.title}</Link>
                  <small>
                    {i.services.join(', ')}
                    {changed(i, n) && <em>Updated</em>}
                  </small>
                </td>
                <td>
                  <SeverityMark severity={i.severity} />
                </td>
                <td>
                  <StatusMark status={i.status} />
                </td>
                <td className={i.investigation?.status === 'diagnosed' ? undefined : 'quiet'}>{resultText(i.investigation)}</td>
                <td className={i.assignee ? undefined : 'quiet'}>{i.assignee?.name ?? 'Nobody'}</td>
                <td className="number">
                  <time title={`${dayAndTime(i.opened_at)} UTC`}>{ago(i.opened_at)}</time>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : status || service ? (
        <Empty title="No incidents match">
          <p>Nothing fits these filters.</p>
          <button type="button" onClick={() => setParams({})}>
            Clear filters
          </button>
        </Empty>
      ) : rows ? (
        <Empty title={services.data?.length ? 'Nothing is broken' : 'No system is connected yet'}>
          {services.data?.length ? (
            <p>
              An incident opens by itself when requests start to fail or slow down. To see one now, break the sample shop in the{' '}
              <Link to="../lab">Lab</Link>.
            </p>
          ) : (
            <p>
              Send your logs and traces here and incidents open by themselves. <Link to="../settings#connect">Connect a system</Link>
            </p>
          )}
        </Empty>
      ) : null}
      {list.hasNextPage && (
        <button type="button" onClick={() => void list.fetchNextPage()} disabled={list.isFetchingNextPage}>
          Show older incidents
        </button>
      )}
    </>
  )
}
