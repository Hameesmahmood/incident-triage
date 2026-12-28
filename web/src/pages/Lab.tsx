import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { api } from '../api'
import { Empty, ErrorNote, Icon, Loading } from '../components/ui'
import { useHere } from '../queries'
import type { Injection, Workspace } from '../types'
import { can, CATEGORIES, categoryName, clock, dayAndTime, duration, resultText } from '../words'

export default function Lab() {
  const { ws } = useHere()
  const client = useQueryClient()
  const key = ['lab', ws.id]
  const path = `/workspaces/${ws.id}/lab/injections`
  const lab = useQuery({
    queryKey: key,
    queryFn: () => api<{ available: boolean; injections: Injection[]; joins: { id: string; title: string } | null }>(path),
    refetchInterval: (q) => (q.state.data?.available ? 3000 : false),
  })
  const settings = useQuery({ queryKey: ['workspace', ws.id], queryFn: () => api<Workspace>(`/workspaces/${ws.id}`) })
  const [category, setCategory] = useState('')
  const [withRelease, setWithRelease] = useState(false)
  const refresh = () => client.invalidateQueries({ queryKey: key })
  const start = useMutation({
    mutationFn: (body: { category: string; with_release: boolean }) => api(path, { method: 'POST', body }),
    onSettled: refresh,
  })
  const stop = useMutation({ mutationFn: () => api(`${path}/active`, { method: 'DELETE' }), onSettled: refresh })

  const all = lab.data?.injections ?? []
  const running = all.find((i) => !i.ended_at)
  const joins = lab.data?.joins
  const mayBreak = can(ws.role, 'responder')
  const random = () => Object.keys(CATEGORIES)[Math.floor(Math.random() * Object.keys(CATEGORIES).length)]!

  return (
    <>
      <title>Lab</title>
      <h1>Lab</h1>
      <p className="lead">Break the sample shop on purpose, then see whether the investigator finds out what you did. It is never told.</p>
      <ErrorNote error={lab.error} retry={() => void lab.refetch()} />
      {lab.isPending ? (
        <Loading label="Loading the Lab" />
      ) : lab.data && !lab.data.available ? (
        <Empty title="The sample shop isn’t connected here">
          <p>The Lab works in the workspace the sample shop reports to, when the app runs on your own machine. The project’s README has the one command that starts both.</p>
        </Empty>
      ) : lab.data ? (
        <>
          {running ? (
            <section className="running" aria-live="polite">
              <div>
                <h2>{categoryName(running.category)} is running</h2>
                <p>
                  Started at {clock(running.started_at)} UTC.{' '}
                  {running.incident ? (
                    <>
                      It opened an incident: <Link to={`../incidents/${running.incident.id}`}>{running.incident.title}</Link>
                    </>
                  ) : (
                    'Its incident usually opens within a minute or two.'
                  )}
                </p>
              </div>
              {mayBreak && (
                <button type="button" className="primary" onClick={() => stop.mutate()} disabled={stop.isPending}>
                  Stop the failure
                </button>
              )}
              <ErrorNote error={stop.error} />
            </section>
          ) : (
            <form
              className="break"
              onSubmit={(e) => {
                e.preventDefault()
                start.mutate({ category, with_release: withRelease })
              }}
            >
              <fieldset disabled={!mayBreak || start.isPending}>
                <legend>Choose a failure</legend>
                {Object.entries(CATEGORIES).map(([id, c]) => (
                  <label key={id}>
                    <input type="radio" name="category" value={id} checked={category === id} onChange={() => setCategory(id)} required />
                    <span>
                      <strong>{c.name}</strong>
                      <small>{c.cause}</small>
                    </span>
                  </label>
                ))}
              </fieldset>
              <label className="tick">
                <input type="checkbox" checked={withRelease} onChange={(e) => setWithRelease(e.target.checked)} disabled={!mayBreak} />
                <span>
                  Put out a harmless release at the same moment
                  <small>It looks guilty. A careless investigator blames it.</small>
                </span>
              </label>
              {joins && (
                <p className="scope">
                  An incident is still open: <Link to={`../incidents/${joins.id}`}>{joins.title}</Link>. A new failure would join it, so resolve it first.
                </p>
              )}
              <ErrorNote error={start.error} />
              {mayBreak ? (
                <div className="actions">
                  <button type="submit" className="primary" disabled={start.isPending || !category}>
                    Break the shop
                  </button>
                  <button type="button" onClick={() => setCategory(random())} disabled={start.isPending}>
                    Choose for me
                  </button>
                </div>
              ) : (
                <p className="quiet">Breaking the shop needs the responder role.</p>
              )}
              {settings.data && !settings.data.auto_investigate && (
                <p className="quiet">
                  Investigations are started by hand in this workspace. <Link to="../settings">Change that in settings</Link>
                </p>
              )}
            </form>
          )}
          {all.length > 0 && (
            <section aria-labelledby="past-title">
              <h2 id="past-title">What was broken, and what the investigator said</h2>
              <table className="past">
                <thead>
                  <tr>
                    <th>Started (UTC)</th>
                    <th>What was broken</th>
                    <th>Ran for</th>
                    <th>Investigator’s answer</th>
                    <th>Incident</th>
                  </tr>
                </thead>
                <tbody>
                  {all.map((i) => (
                    <tr key={i.id}>
                      <td>{dayAndTime(i.started_at)}</td>
                      <td>
                        {categoryName(i.category)}
                        {i.with_release && <small>with a harmless release</small>}
                      </td>
                      <td>{i.ended_at ? duration(Date.parse(i.ended_at) - Date.parse(i.started_at)) : 'Running'}</td>
                      <td>
                        <Answer of={i} />
                      </td>
                      <td>{i.incident ? <Link to={`../incidents/${i.incident.id}`}>{i.incident.title}</Link> : <span className="quiet">{i.ended_at ? 'None opened' : 'None yet'}</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          )}
        </>
      ) : null}
    </>
  )
}

function Answer({ of }: { of: Injection }) {
  const run = of.incident?.investigation
  if (run?.status !== 'diagnosed') return <span className="quiet">{of.incident ? resultText(run ?? null) : of.ended_at ? 'Nothing to investigate' : 'Not noticed yet'}</span>
  const right = run.category === of.category
  return (
    <span className={right ? 'right' : 'wrong'}>
      <Icon name={right ? 'check' : 'cross'} /> {right ? 'Right' : `Wrong: ${categoryName(run.category).toLowerCase()}`}
    </span>
  )
}
