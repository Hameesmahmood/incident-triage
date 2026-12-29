import { useInfiniteQuery } from '@tanstack/react-query'
import { useEffect, useRef, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router'
import { api } from '../api'
import { Empty, ErrorNote, Icon, Loading } from '../components/ui'
import { useInside, usePens, useServices } from '../queries'
import type { Log } from '../types'
import { clock, DELETED, expired } from '../words'

const LEVELS = ['fatal', 'error', 'warn', 'info', 'debug']
const shift = (at: string, seconds: number) => new Date(Date.parse(at) + seconds * 1000).toISOString()

/** The logs around an incident, newest first. `at` starts the list at a moment and `log` picks out one line. */
export default function Logs() {
  const { ws, incident, base } = useInside()
  const [params, setParams] = useSearchParams()
  const services = useServices(ws.id)
  const pen = usePens(ws.id)
  const [q, service, severity, trace, at, log] = ['q', 'service', 'severity', 'trace', 'at', 'log'].map((k) => params.get(k) ?? '')
  const filters = {
    ...(q && { q }),
    ...(service && { service }),
    ...(severity && { severity }),
    ...(trace && { trace_id: trace }),
    start: shift(incident.opened_at, -30 * 60),
    end: at ? shift(at, 2) : shift(incident.last_signal_at, 60),
  }
  const list = useInfiniteQuery({
    queryKey: ['logs', ws.id, filters],
    initialPageParam: '',
    queryFn: ({ pageParam }) =>
      api<{ logs: Log[]; next_cursor: string | null }>(
        `/workspaces/${ws.id}/logs?${new URLSearchParams({ ...filters, limit: '100', ...(pageParam && { cursor: pageParam }) })}`,
      ),
    getNextPageParam: (last) => last.next_cursor,
  })
  const rows = list.data?.pages.flatMap((p) => p.logs)
  const picked = useRef<HTMLLIElement>(null)
  const found = rows?.some((r) => r.id === log)
  useEffect(() => {
    if (found) picked.current?.scrollIntoView({ block: 'start' })
  }, [found, log])

  const filter = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const next = new URLSearchParams()
    for (const [k, v] of new FormData(e.currentTarget)) if (v) next.set(k, String(v))
    if (trace) next.set('trace', trace)
    setParams(next)
  }

  return (
    <section className="logs">
      <form className="filters" key={params.toString()} onSubmit={filter} role="search">
        <label>
          <span>Search</span>
          <input name="q" type="search" defaultValue={q} maxLength={200} placeholder="Words in the message" />
        </label>
        <label>
          <span>Service</span>
          <select name="service" defaultValue={service} onChange={(e) => e.target.form!.requestSubmit()}>
            <option value="">All services</option>
            {services.data?.map((s) => (
              <option key={s.name}>{s.name}</option>
            ))}
          </select>
        </label>
        <label>
          <span>Level</span>
          <select name="severity" defaultValue={severity} onChange={(e) => e.target.form!.requestSubmit()}>
            <option value="">All levels</option>
            {LEVELS.map((l) => (
              <option key={l} value={l}>
                {l}
              </option>
            ))}
          </select>
        </label>
        <button type="submit">
          <Icon name="search" /> Search logs
        </button>
      </form>
      {(at || trace) && (
        <p className="scope">
          {trace ? 'Only logs from one trace.' : `Logs up to ${clock(at)}, where the evidence is.`}{' '}
          <button type="button" className="link" onClick={() => setParams({})}>
            Show all logs of this incident
          </button>
        </p>
      )}
      <ErrorNote error={list.error} retry={() => void list.refetch()} />
      {list.isPending ? (
        <Loading label="Loading logs" rows={12} />
      ) : rows?.length ? (
        <ol className="lines">
          {rows.map((r) => (
            <li key={r.id} ref={r.id === log ? picked : undefined} className={r.id === log ? 'picked' : undefined}>
              <details open={r.id === log} onToggle={(e) => e.currentTarget.querySelectorAll('[data-end]').forEach(toEnd)}>
                <summary>
                  <time>{clock(r.at, true)}</time>
                  <span className={`level ${r.severity}`}>{r.severity}</span>
                  <span className={`service ${pen(r.service)}`}>{r.service}</span>
                  <span className="body">{r.body}</span>
                </summary>
                <div className="more">
                  <Attributes of={r.attributes} />
                  {r.trace_id && !trace && (
                    <Link to={`${base}/traces/${r.trace_id}`}>
                      See the whole request <Icon name="open" />
                    </Link>
                  )}
                </div>
              </details>
            </li>
          ))}
        </ol>
      ) : rows && !q && !service && !severity && expired(incident.last_signal_at) ? (
        <Empty title="These logs are gone">
          <p>{DELETED}</p>
        </Empty>
      ) : rows ? (
        <Empty title="No logs match">
          <p>Try fewer words, or another service or level.</p>
        </Empty>
      ) : null}
      {list.hasNextPage && (
        <button type="button" onClick={() => void list.fetchNextPage()} disabled={list.isFetchingNextPage}>
          Show older logs
        </button>
      )}
    </section>
  )
}

const toEnd = (e: Element | null) => {
  if (e) e.scrollTop = e.scrollHeight
}

/** Whatever a service attached, as plain text: it comes from outside and is only ever shown. */
export function Attributes({ of }: { of: { [key: string]: unknown } }) {
  const entries = Object.entries(of)
  if (!entries.length) return <p className="quiet">Nothing else was sent with it.</p>
  return (
    <dl className="attributes">
      {entries.map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          {String(v).startsWith('Traceback') ? (
            // Python names the line that failed last, so that is where a traceback opens.
            <dd className="long" tabIndex={0} ref={toEnd} data-end="">
              {String(v)}
            </dd>
          ) : (
            <dd>{typeof v === 'string' ? v : JSON.stringify(v)}</dd>
          )}
        </div>
      ))}
    </dl>
  )
}
