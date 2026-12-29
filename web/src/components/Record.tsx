import { useQuery } from '@tanstack/react-query'
import { useCallback, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { api } from '../api'
import type { Activity, IncidentDetail } from '../types'
import { clock, DELETED, duration, expired, plural } from '../words'
import { across, height, lanes, marks } from './recordShape'
import { usePens, useServices } from '../queries'
import { ErrorNote } from './ui'

// A row is 50 high: 40 for the strokes, and room below for the foot that marks one that failed.
const TALL = 40
const ROW = 50
const NAMED = 6
const QUARTERS = [0, 25, 50, 75, 100]
// About how wide a letter of a label is, in pixels.
const LETTER = 7

/** Every service's requests around the incident, on one clock, with what happened along the way. */
export function Record({ ws, incident, cited, viewing }: { ws: string; incident: IncidentDetail; cited: string[]; viewing?: string }) {
  const activity = useQuery({
    queryKey: ['activity', ws, incident.id, incident.last_signal_at],
    queryFn: () => api<Activity>(`/workspaces/${ws}/incidents/${incident.id}/activity`),
    placeholderData: (previous) => previous,
  })
  const services = useServices(ws)
  if (activity.error) return <ErrorNote error={activity.error} retry={() => void activity.refetch()} />
  // Inks first, or every service would be drawn grey and then change.
  if (!activity.data || services.isPending) return <div className="record waiting" role="status" aria-label="Loading requests" />
  if (!activity.data.services.length && expired(incident.last_signal_at)) return <p className="scope">{DELETED}</p>
  return <Plot ws={ws} a={activity.data} incident={incident} cited={cited} viewing={viewing} />
}

function Plot({ ws, a, incident, cited, viewing }: { ws: string; a: Activity; incident: IncidentDetail; cited: string[]; viewing?: string }) {
  const pen = usePens(ws)
  const [at, setAt] = useState<number | null>(null)
  const [byKey, setByKey] = useState(false)
  const [wide, setWide] = useState(800)
  const measure = useCallback((labels: HTMLOListElement | null) => {
    if (!labels) return
    const watch = new ResizeObserver(([box]) => setWide(box!.contentRect.width))
    watch.observe(labels)
    return () => watch.disconnect()
  }, [])
  const steps = Math.ceil((Date.parse(a.end) - Date.parse(a.start)) / 1000 / a.bucket_seconds)
  const placed = marks(a, incident).map((m) => ({ ...m, x: across(a, m.at) }))
  // Every change keeps its line, but only the ones nearest the opening are named, or the names would bury the chart.
  const opened = Date.parse(incident.opened_at)
  const near = placed.filter((m) => m.kind === 'change').sort((x, y) => Math.abs(x.at - opened) - Math.abs(y.at - opened))
  const unnamed = new Set(near.slice(NAMED))
  const named = placed.filter((m) => !unnamed.has(m))
  const lane = lanes(named, (LETTER / wide) * 100)
  const inside = (x: number) => x >= 0 && x <= 100

  const point = (e: PointerEvent<HTMLDivElement>) => {
    setByKey(false)
    const box = e.currentTarget.getBoundingClientRect()
    setAt(Math.max(0, Math.min(steps - 1, Math.floor(((e.clientX - box.left) / box.width) * steps))))
  }
  const keys = (e: KeyboardEvent) => {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key]
    if (e.key === 'Escape') setAt(null)
    if (!move) return
    e.preventDefault()
    setByKey(true)
    setAt((n) => Math.max(0, Math.min(steps - 1, (n ?? Math.floor(steps / 2)) + move)))
  }

  const reading = a.services.map((s) => {
    const read = at === null ? s.buckets : s.buckets.filter((b) => b.n === at)
    const sum = (k: 'requests' | 'failed') => read.reduce((n, b) => n + b[k], 0)
    const failed = sum('failed')
    return {
      service: s.service,
      slowest: read.length ? duration(Math.max(...read.map((b) => b.slowest_ms))) : null,
      count: read.length ? plural(sum('requests'), 'request') : 'No requests',
      failed: failed ? `${failed.toLocaleString('en')} failed` : null,
    }
  })
  const moment = at === null ? null : clock(Date.parse(a.start) + at * a.bucket_seconds * 1000)

  return (
    <figure className="record">
      <figcaption>
        <h2>
          Requests by service <small>All times are UTC</small>
        </h2>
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
      <ol ref={measure} className="labels" style={{ height: `${(Math.max(-1, ...lane) + 1) * 1.375}rem` }}>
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
        <div className="rules" aria-hidden="true">
          {QUARTERS.map((q) => (
            <i key={q} style={{ left: `${q}%` }} />
          ))}
        </div>
        {a.services.map((s) => (
          <svg key={s.service} viewBox={`0 0 ${steps} ${ROW}`} preserveAspectRatio="none" className={pen(s.service)} aria-hidden="true">
            <path className="rest" d={`M0 ${TALL / 2}H${steps}`} />
            {[false, true].map((failed) => (
              <path
                key={String(failed)}
                className={failed ? 'failed' : 'fine'}
                d={s.buckets
                  .filter((b) => b.failed > 0 === failed)
                  .map((b) => {
                    const half = (height(b.slowest_ms, failed) * TALL) / 2
                    return `M${b.n + 0.5} ${(TALL / 2 - half).toFixed(1)}v${(half * 2).toFixed(1)}${failed ? `M${b.n + 0.5} ${(TALL / 2 + half + 4).toFixed(1)}v5` : ''}`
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
      </div>
      <div className="ticks" aria-hidden="true">
        {QUARTERS.map((q) => (
          <time key={q} style={{ left: `${q}%` }}>
            {clock(Date.parse(a.start) + ((Date.parse(a.end) - Date.parse(a.start)) * q) / 100)}
          </time>
        ))}
      </div>
      <div className={moment ? 'readout' : 'readout resting'}>
        <p>
          {moment ? <time>{moment}</time> : <strong>Whole record</strong>} {moment ? 'slowest request in each service' : 'Point at a moment to read it.'}
        </p>
        <ul>
          {reading.map((x) => (
            <li key={x.service} className={pen(x.service)}>
              <span>{x.service}</span> {x.slowest && <strong>{x.slowest}</strong>} {x.count}
              {x.failed && <strong className="failed">, {x.failed}</strong>}
            </li>
          ))}
        </ul>
      </div>
      {/* Only the keys announce: a pointer passes too many moments. */}
      <p className="hidden" role="status">
        {byKey && moment && `${moment}. ${reading.map((x) => `${x.service}: ${x.slowest ?? ''} ${x.count} ${x.failed ?? ''}`).join('. ')}`}
      </p>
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
              const first = s.buckets.find((b) => b.first_failed)?.first_failed
              const sum = (k: 'requests' | 'failed') => s.buckets.reduce((n, b) => n + b[k], 0)
              return (
                <tr key={s.service}>
                  <td>{s.service}</td>
                  <td className="number">{sum('requests')}</td>
                  <td className="number">{sum('failed')}</td>
                  <td className="number">{duration(Math.max(...s.buckets.map((b) => b.slowest_ms)))}</td>
                  <td className="number">{first ? clock(first) : 'None'}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </details>
    </figure>
  )
}
