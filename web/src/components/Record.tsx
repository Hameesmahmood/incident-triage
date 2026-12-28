import { useQuery } from '@tanstack/react-query'
import { useState, type KeyboardEvent, type PointerEvent } from 'react'
import { api } from '../api'
import type { Activity, IncidentDetail } from '../types'
import { clock, duration, plural } from '../words'
import { across, height, lanes, marks } from './recordShape'
import { usePens } from '../queries'
import { ErrorNote } from './ui'

const TALL = 40
const NAMED = 6

/** Every service's requests around the incident, on one clock, with what happened along the way. */
export function Record({ ws, incident, cited, viewing }: { ws: string; incident: IncidentDetail; cited: string[]; viewing?: string }) {
  const activity = useQuery({
    queryKey: ['activity', ws, incident.id, incident.last_signal_at],
    queryFn: () => api<Activity>(`/workspaces/${ws}/incidents/${incident.id}/activity`),
    placeholderData: (previous) => previous,
  })
  if (activity.error) return <ErrorNote error={activity.error} retry={() => void activity.refetch()} />
  if (!activity.data) return <div className="record waiting" role="status" aria-label="Loading requests" />
  return <Plot ws={ws} a={activity.data} incident={incident} cited={cited} viewing={viewing} />
}

function Plot({ ws, a, incident, cited, viewing }: { ws: string; a: Activity; incident: IncidentDetail; cited: string[]; viewing?: string }) {
  const pen = usePens(ws)
  const [at, setAt] = useState<number | null>(null)
  const steps = Math.ceil((Date.parse(a.end) - Date.parse(a.start)) / 1000 / a.bucket_seconds)
  const placed = marks(a, incident).map((m) => ({ ...m, x: across(a, m.at) }))
  // Every change keeps its line, but only the ones nearest the opening are named, or the names would bury the chart.
  const opened = Date.parse(incident.opened_at)
  const near = placed.filter((m) => m.kind === 'change').sort((x, y) => Math.abs(x.at - opened) - Math.abs(y.at - opened))
  const unnamed = new Set(near.slice(NAMED))
  const named = placed.filter((m) => !unnamed.has(m))
  const lane = lanes(named)
  const inside = (x: number) => x >= 0 && x <= 100
  const ticks = [0, 1, 2, 3, 4].map((i) => Date.parse(a.start) + ((Date.parse(a.end) - Date.parse(a.start)) * i) / 4)

  const point = (e: PointerEvent<HTMLDivElement>) => {
    const box = e.currentTarget.getBoundingClientRect()
    setAt(Math.max(0, Math.min(steps - 1, Math.floor(((e.clientX - box.left) / box.width) * steps))))
  }
  const keys = (e: KeyboardEvent) => {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key]
    if (e.key === 'Escape') setAt(null)
    if (!move) return
    e.preventDefault()
    setAt((n) => Math.max(0, Math.min(steps - 1, (n ?? Math.floor(steps / 2)) + move)))
  }

  return (
    <figure className="record">
      <figcaption>
        <h2>Requests by service</h2>
        <span className="key">
          <span>
            <i className="tall" /> Taller is slower
          </span>
          <span>
            <i className="failed" /> Failed
          </span>
          {unnamed.size > 0 && <span>{plural(unnamed.size, 'other change')} marked, not named</span>}
          {cited.length > 0 && (
            <span>
              <i className="cited" /> Cited as evidence
            </span>
          )}
        </span>
      </figcaption>
      <ol className="labels" style={{ height: `${(Math.max(-1, ...lane) + 1) * 1.375}rem` }}>
        {named.map((m, i) => (
          <li
            key={i}
            className={`${m.kind}${m.x > 50 ? ' left' : ''}`}
            style={m.x > 50 ? { right: `${100 - m.x}%`, top: `${lane[i]! * 1.375}rem` } : { left: `${m.x}%`, top: `${lane[i]! * 1.375}rem` }}
          >
            {m.label} <time>{clock(m.at)}</time>
          </li>
        ))}
      </ol>
      <div className="names" aria-hidden="true">
        {a.services.map((s) => (
          <span key={s.service} className={pen(s.service)}>
            {s.service}
          </span>
        ))}
      </div>
      <div
        className="plot"
        tabIndex={0}
        role="group"
        aria-label="Requests by service over time. Use the left and right arrow keys to read a moment."
        onPointerMove={point}
        onPointerLeave={() => setAt(null)}
        onKeyDown={keys}
        onBlur={() => setAt(null)}
      >
        {a.services.map((s) => (
          <svg key={s.service} viewBox={`0 0 ${steps} ${TALL}`} preserveAspectRatio="none" className={pen(s.service)} aria-hidden="true">
            <path className="rest" d={`M0 ${TALL / 2}H${steps}`} />
            {[false, true].map((failed) => (
              <path
                key={String(failed)}
                className={failed ? 'failed' : 'fine'}
                d={s.buckets
                  .filter((b) => b.failed > 0 === failed)
                  .map((b) => {
                    const half = (height(b.slowest_ms, failed) * TALL) / 2
                    return `M${b.n + 0.5} ${(TALL / 2 - half).toFixed(1)}v${(half * 2).toFixed(1)}`
                  })
                  .join('')}
              />
            ))}
          </svg>
        ))}
        <div className="over" aria-hidden="true">
          {placed.map((m, i) => (
            <i key={i} className={m.kind} style={{ left: `${m.x}%` }} />
          ))}
          {viewing && inside(across(a, viewing)) && <i className="viewing" style={{ left: `${across(a, viewing)}%` }} />}
          {at !== null && <i className="cursor" style={{ left: `${((at + 0.5) / steps) * 100}%` }} />}
          {cited.map((t) => across(a, t)).filter(inside).map((x, i) => (
            <b key={i} style={{ left: `${x}%` }} />
          ))}
        </div>
        {at !== null && (
          <div className={`readout${at > steps / 2 ? ' left' : ''}`} style={at > steps / 2 ? { right: `${100 - (at / steps) * 100}%` } : { left: `${((at + 1) / steps) * 100}%` }}>
            <time>{clock(Date.parse(a.start) + at * a.bucket_seconds * 1000)}</time>
            {a.services.map((s) => {
              const b = s.buckets.find((x) => x.n === at)
              return (
                <span key={s.service} className={pen(s.service)}>
                  <strong>{b ? duration(b.slowest_ms) : 'Nothing'}</strong> {s.service}
                  {b ? `, ${b.failed ? `${b.failed} of ${b.requests} failed` : plural(b.requests, 'request')}` : ''}
                </span>
              )
            })}
          </div>
        )}
      </div>
      <div className="ticks" aria-hidden="true">
        {ticks.map((t) => (
          <time key={t}>{clock(t)}</time>
        ))}
      </div>
      <details className="as-table">
        <summary>Show as a table</summary>
        <table>
          <thead>
            <tr>
              <th>Service</th>
              <th className="number">Requests</th>
              <th className="number">Failed</th>
              <th className="number">Slowest</th>
              <th className="number">First failure</th>
            </tr>
          </thead>
          <tbody>
            {a.services.map((s) => {
              const failed = s.buckets.filter((b) => b.failed)
              const sum = (k: 'requests' | 'failed') => s.buckets.reduce((n, b) => n + b[k], 0)
              return (
                <tr key={s.service}>
                  <td>{s.service}</td>
                  <td className="number">{sum('requests')}</td>
                  <td className="number">{sum('failed')}</td>
                  <td className="number">{duration(Math.max(...s.buckets.map((b) => b.slowest_ms)))}</td>
                  <td className="number">{failed[0] ? clock(Date.parse(a.start) + failed[0].n * a.bucket_seconds * 1000) : 'None'}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </details>
    </figure>
  )
}
