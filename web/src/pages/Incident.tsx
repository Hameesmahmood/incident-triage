import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { Link, NavLink, Outlet, useLocation, useParams, useSearchParams } from 'react-router'
import { api } from '../api'
import { Diagnosis } from '../components/Diagnosis'
import { History } from '../components/History'
import { Record } from '../components/Record'
import { Steps } from '../components/Steps'
import { ErrorNote, Icon, Loading, SeverityMark, StatusMark } from '../components/ui'
import { isActive, useHere, useIncident, useInside, useRun, type Inside } from '../queries'
import type { IncidentDetail, Run, Status } from '../types'
import { look } from '../seen'
import { can, dayAndTime, resultText } from '../words'

export default function Incident() {
  const here = useHere()
  const { id, trace } = useParams()
  const [params] = useSearchParams()
  const ws = here.ws.id
  const incident = useIncident(ws, id!)
  const latest = incident.data?.investigations[0]
  const wanted = incident.data?.investigations.find((r) => r.id === params.get('run')) ?? latest
  const live = useRun(ws, wanted?.id)

  useEffect(() => {
    if (incident.data) look(ws, incident.data)
  }, [ws, incident.data])

  if (incident.isPending) return <Loading label="Loading the incident" rows={8} />
  if (!incident.data)
    return (
      <>
        <Link to={`/w/${ws}/incidents`} className="back">
          <Icon name="back" /> Incidents
        </Link>
        <ErrorNote error={incident.error} retry={() => void incident.refetch()} />
      </>
    )
  const i = incident.data
  const base = `/w/${ws}/incidents/${i.id}`
  // Feedback comes with the incident, the steps and live status with the run.
  const run = wanted && { ...wanted, ...live.data, feedback: wanted.feedback }
  const viewing = params.get('at') ?? run?.evidence.find((e) => e.trace_id && e.trace_id === trace)?.at

  return (
    <article className="incident">
      <title>{i.title}</title>
      <Link to={`/w/${ws}/incidents`} className="back">
        <Icon name="back" /> Incidents
      </Link>
      <header>
        <div>
          <h1>{i.title}</h1>
          <p className="facts">
            <SeverityMark severity={i.severity} />
            <StatusMark status={i.status} />
            <span>Opened {dayAndTime(i.opened_at)} UTC</span>
          </p>
        </div>
        {can(here.ws.role, 'responder') && <Actions ws={ws} incident={i} />}
      </header>
      <ErrorNote error={incident.error ?? live.error} />
      <Record ws={ws} incident={i} cited={run?.evidence.map((e) => e.at) ?? []} viewing={viewing} />
      <nav className="tabs" aria-label="Incident">
        <NavLink to={base} end>
          Findings
        </NavLink>
        <NavLink to={`${base}/logs`}>Logs</NavLink>
        {trace && (
          <NavLink to={`${base}/traces/${trace}`} aria-current="page">
            Trace
          </NavLink>
        )}
      </nav>
      <Outlet context={{ ...here, incident: i, run, base } satisfies Inside} />
    </article>
  )
}

function Actions({ ws, incident }: { ws: string; incident: IncidentDetail }) {
  const client = useQueryClient()
  const members = useQuery({
    queryKey: ['members', ws],
    queryFn: () => api<{ id: string; name: string }[]>(`/workspaces/${ws}/members`),
    staleTime: 60_000,
  })
  const path = `/workspaces/${ws}/incidents/${incident.id}`
  const change = useMutation({
    mutationFn: (body: { status?: Status; assignee_id?: string | null }) => api<IncidentDetail>(path, { method: 'PATCH', body }),
    onSuccess: async (now) => {
      // A read that began before this change would otherwise land after it and put the old state back.
      await client.cancelQueries({ queryKey: ['incident', ws, incident.id] })
      client.setQueryData(['incident', ws, incident.id], now)
    },
  })
  const next = { open: ['acknowledged', 'Acknowledge'], acknowledged: ['resolved', 'Resolve'], resolved: ['open', 'Reopen'] } as const
  const [to, name] = next[incident.status]
  const choosing = change.isPending ? change.variables.assignee_id : undefined
  return (
    <div className="act">
      <label>
        <span>Assigned to</span>
        <select value={(choosing === undefined ? incident.assignee?.id : choosing) ?? ''} disabled={change.isPending} onChange={(e) => change.mutate({ assignee_id: e.target.value || null })}>
          <option value="">Nobody</option>
          {incident.assignee && !members.data?.some((m) => m.id === incident.assignee!.id) && (
            <option value={incident.assignee.id}>{incident.assignee.name}</option>
          )}
          {members.data?.map((m) => (
            <option key={m.id} value={m.id}>
              {m.name}
            </option>
          ))}
        </select>
      </label>
      {incident.status === 'open' && (
        <button type="button" disabled={change.isPending} onClick={() => change.mutate({ status: 'resolved' })}>
          Resolve
        </button>
      )}
      <button type="button" className={incident.status === 'resolved' ? undefined : 'primary'} disabled={change.isPending} onClick={() => change.mutate({ status: to })}>
        {name}
      </button>
      <ErrorNote error={change.error} />
    </div>
  )
}

export function Findings() {
  const { ws, incident, run, base } = useInside()
  const [params, setParams] = useSearchParams()
  const at = params.get('at')
  const { key } = useLocation()
  useEffect(() => {
    // A cited change is shown on the chart, which may have scrolled away.
    if (at) document.querySelector('.record')?.scrollIntoView({ block: 'nearest' })
  }, [at, key])
  const client = useQueryClient()
  const start = useMutation({
    mutationFn: () => api<Run>(`/workspaces/${ws.id}/incidents/${incident.id}/investigations`, { method: 'POST' }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['incident', ws.id, incident.id] })
      setParams({})
    },
  })
  const mayAct = can(ws.role, 'responder')
  const busy = isActive(incident.investigations[0])
  const steps = (
    <aside key="steps">
      {mayAct && !busy && (
        <button type="button" className={run ? undefined : 'primary'} onClick={() => start.mutate()} disabled={start.isPending}>
          {run ? 'Investigate again' : 'Investigate'}
        </button>
      )}
      {incident.investigations.length > 1 && (
        <label className="field">
          <span>Investigation</span>
          <select value={run?.id} onChange={(e) => setParams({ run: e.target.value })}>
            {incident.investigations.map((r) => (
              <option key={r.id} value={r.id}>
                {dayAndTime(r.created_at)}, {resultText(r).toLowerCase()}
              </option>
            ))}
          </select>
        </label>
      )}
      <ErrorNote error={start.error} />
      {run && <Steps run={run} steps={run.steps ?? []} />}
    </aside>
  )
  const rest = (
    <div key="rest" className="rest">
      <section className="tripped" aria-labelledby="tripped-title">
        <h2 id="tripped-title">What raised the alarm</h2>
        <ul>
          {incident.signals.map((s) => (
            <li key={s.rule + s.service}>
              <strong>{s.service}</strong> {s.detail}
            </li>
          ))}
        </ul>
      </section>
      <History ws={ws.id} incident={incident} mayWrite={mayAct} />
    </div>
  )
  return (
    <div className="findings">
      {run ? (
        <Diagnosis ws={ws.id} base={base} run={run} mayJudge={mayAct} />
      ) : (
        <section className="diagnosis">
          <h2>Not investigated yet</h2>
          <p className="quiet">The investigator reads the logs, traces and recent changes around this incident and says what it thinks went wrong, with the evidence.</p>
        </section>
      )}
      {/* What is happening now comes before the history, for the keyboard and on phones too. */}
      {!run || busy ? [steps, rest] : [rest, steps]}
    </div>
  )
}
