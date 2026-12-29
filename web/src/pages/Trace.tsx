import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'
import { api, ApiError } from '../api'
import { tree } from '../components/tree'
import { Empty, ErrorNote, Icon, Loading } from '../components/ui'
import { useInside, usePens } from '../queries'
import type { Span } from '../types'
import { clock, DELETED, duration, expired, plural } from '../words'
import { Attributes } from './Logs'

/** One request through every service it touched. */
export default function Trace() {
  const { ws, incident, base } = useInside()
  const { trace: id } = useParams()
  const [params] = useSearchParams()
  const [open, setOpen] = useState(params.get('span'))
  const pen = usePens(ws.id)
  const trace = useQuery({
    queryKey: ['trace', ws.id, id],
    queryFn: () => api<{ spans: Span[]; truncated: boolean }>(`/workspaces/${ws.id}/traces/${id}`),
  })
  if (trace.isPending) return <Loading label="Loading the trace" rows={8} />
  if (trace.error instanceof ApiError && trace.error.status === 404 && expired(incident.last_signal_at))
    return (
      <Empty title="This request is gone">
        <p>{DELETED}</p>
      </Empty>
    )
  if (!trace.data) return <ErrorNote error={trace.error} retry={() => void trace.refetch()} />

  const rows = tree(trace.data.spans)
  const start = Math.min(...rows.map((s) => Date.parse(s.started_at)))
  const whole = Math.max(1, Math.max(...rows.map((s) => Date.parse(s.started_at) + s.duration_ms)) - start)
  const failed = rows.filter((s) => s.status === 'error').length
  return (
    <section className="trace">
      <header>
        <h2>{rows[0]!.name}</h2>
        <p className="quiet">
          {clock(start, true)} UTC, {duration(whole)}, {plural(rows.length, 'span')}
          {failed > 0 && `, ${failed} failed`}
        </p>
        <Link to={`${base}/logs?trace=${id}`}>
          Logs of this request <Icon name="open" />
        </Link>
      </header>
      {trace.data.truncated && <p className="scope">This trace is very long. Only its first {rows.length.toLocaleString('en')} spans are shown.</p>}
      <div className="scale" aria-hidden="true">
        {[0, 0.25, 0.5, 0.75, 1].map((t) => (
          <span key={t}>{t ? duration(whole * t) : '0'}</span>
        ))}
      </div>
      <ol className="spans">
        {rows.map((s) => {
          const from = ((Date.parse(s.started_at) - start) / whole) * 100
          const wide = (s.duration_ms / whole) * 100
          return (
            <li key={s.span_id} className={s.status === 'error' ? 'bad' : undefined}>
              <button type="button" aria-expanded={open === s.span_id} onClick={() => setOpen(open === s.span_id ? null : s.span_id)}>
                <span className="who" style={{ paddingInlineStart: `${Math.min(s.depth, 8)}rem` }}>
                  <strong>{s.service}</strong> {s.name}
                </span>
                <span className="lane">
                  <i className={pen(s.service)} style={{ left: `${from}%`, width: `${wide}%` }} />
                  <span style={{ left: `${from + wide}%` }}>
                    {duration(s.duration_ms)}
                    {s.status === 'error' && <b>Failed</b>}
                  </span>
                </span>
              </button>
              {open === s.span_id && (
                <div className="more">
                  {s.status_message && <p>{s.status_message}</p>}
                  {s.events.map((e, i) => (
                    <div key={i}>
                      <h3>{e.name ?? 'Event'}</h3>
                      <Attributes of={e.attributes ?? {}} />
                    </div>
                  ))}
                  <Attributes of={s.attributes} />
                </div>
              )}
            </li>
          )
        })}
      </ol>
    </section>
  )
}
