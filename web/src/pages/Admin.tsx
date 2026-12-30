import { useInfiniteQuery } from '@tanstack/react-query'
import { Link, NavLink, Outlet } from 'react-router'
import { api } from '../api'
import { Empty, ErrorNote, Icon, Loading } from '../components/ui'
import { useMe, useOverview } from '../queries'
import type { Overview as Now, SiteEntry } from '../types'
import { ago, bytes, dayAndTime, money, plural, siteDeed } from '../words'
import { Account, Missing } from './Shell'

const PAGES = [
  ['/admin', 'Overview', 'overview'],
  ['/admin/users', 'Users', 'users'],
  ['/admin/workspaces', 'Workspaces', 'workspaces'],
  ['/admin/history', 'History', 'history'],
] as const

/** Outside every workspace. The server decides who gets in; to everyone else this page isn't there. */
export default function Admin() {
  const me = useMe().data!
  if (!me.user.is_site_admin) return <Missing />
  return (
    <div className="shell">
      <a className="skip" href="#main">
        Skip to content
      </a>
      <header className="rail">
        <p className="where">
          <Icon name="admin" /> Site admin
        </p>
        <nav aria-label="Main">
          {PAGES.map(([path, name, icon]) => (
            <NavLink key={path} to={path} end={path === '/admin'}>
              <Icon name={icon} />
              <span>{name}</span>
            </NavLink>
          ))}
        </nav>
        <div className="foot">
          <Link to="/">
            <Icon name="back" /> Your workspaces
          </Link>
          <Account user={me.user} />
        </div>
      </header>
      <main id="main" tabIndex={-1}>
        <Outlet />
      </main>
    </div>
  )
}

function Worker({ worker: w }: { worker: Now['worker'] }) {
  if (!w.running)
    return (
      <>
        <span className="warn">Not running.</span> New failures aren’t detected and investigations wait.
        {w.at && ` It was last here ${ago(w.at)}.`}
      </>
    )
  if (!w.investigates)
    return (
      <>
        <span className="warn">Running without an AI key.</span> Incidents open, and investigations wait.
      </>
    )
  return (
    <span className="right">
      <Icon name="check" /> Running
    </span>
  )
}

export function Overview() {
  const overview = useOverview()
  const now = overview.data
  const full = now?.database.limit_bytes ? now.database.bytes / now.database.limit_bytes : 0
  return (
    <>
      <title>Site admin</title>
      <h1>Overview</h1>
      <ErrorNote error={overview.error} retry={() => void overview.refetch()} />
      {overview.isPending && <Loading label="Loading the overview" rows={6} />}
      {now && (
        <>
          <dl className="facts">
            <div>
              <dt>Background worker</dt>
              <dd>
                <Worker worker={now.worker} />
              </dd>
            </div>
            <div>
              <dt>Investigations waiting</dt>
              <dd>{now.investigations.waiting_since ? `${now.investigations.waiting}, the oldest since ${ago(now.investigations.waiting_since)}` : 'None'}</dd>
            </div>
            <div>
              <dt>Spent on AI today (UTC)</dt>
              <dd>
                {money(now.spent_today_usd)}
                {now.worker.daily_cap_usd !== null ? ` of ${money(now.worker.daily_cap_usd)}` : now.worker.running && ', with no limit for the whole site'}
              </dd>
            </div>
            <div>
              <dt>Database</dt>
              <dd className={full >= 0.8 ? 'warn' : undefined}>
                {bytes(now.database.bytes)}
                {now.database.limit_bytes && ` of ${bytes(now.database.limit_bytes)}, ${Math.round(full * 100)}% full`}
              </dd>
            </div>
            <div>
              <dt>Accounts</dt>
              <dd>
                <Link to="users">{now.accounts.total}</Link>
                {`, ${now.accounts.new} new in the last 7 days`}
                {now.accounts.disabled > 0 && `, ${now.accounts.disabled} turned off`}
              </dd>
            </div>
            <div>
              <dt>Workspaces</dt>
              <dd>
                <Link to="workspaces">{now.workspaces}</Link>, not counting the demo
              </dd>
            </div>
            <div>
              <dt>Live investigations</dt>
              <dd>{now.live_runs_open ? 'Open to everyone who signs in, as on a local installation' : 'Only for accounts you allow'}</dd>
            </div>
          </dl>
          <section>
            <h2>Failed investigations</h2>
            {now.investigations.failed.length ? (
              <table className="failures">
                <thead>
                  <tr>
                    <th>Workspace</th>
                    <th>Why</th>
                    <th className="number">When</th>
                  </tr>
                </thead>
                <tbody>
                  {now.investigations.failed.map((f) => (
                    <tr key={f.id}>
                      <td>
                        <Link to={`workspaces/${f.workspace_id}`}>{f.workspace}</Link>
                      </td>
                      <td>{f.reason ?? 'No reason was given'}</td>
                      <td className="number">
                        <time title={`${dayAndTime(f.at)} UTC`}>{ago(f.at)}</time>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="quiet">None in the last 7 days.</p>
            )}
          </section>
        </>
      )}
    </>
  )
}

export function Search({ words, search, by, name }: { words: string; search: (q: string) => void; by: string; name: string }) {
  return (
    <div className="filters">
      <form
        role="search"
        onSubmit={(e) => {
          e.preventDefault()
          search(String(new FormData(e.currentTarget).get('q')).trim())
        }}
      >
        <label>
          <span>{by}</span>
          <input key={words} name="q" type="search" defaultValue={words} maxLength={200} onChange={(e) => e.target.value || search('')} />
        </label>
        <button type="submit">
          <Icon name="search" /> {name}
        </button>
      </form>
    </div>
  )
}

export function NoMatch({ words, search }: { words: string; search: (q: string) => void }) {
  return (
    <Empty title="Nothing matches">
      <p>Nothing has “{words}” in it.</p>
      <button type="button" onClick={() => search('')}>
        Clear the search
      </button>
    </Empty>
  )
}

export function History() {
  const log = useInfiniteQuery({
    queryKey: ['admin', 'history'],
    initialPageParam: 0,
    queryFn: ({ pageParam }) => api<{ entries: SiteEntry[]; next_cursor: number | null }>(`/admin/history${pageParam ? `?cursor=${pageParam}` : ''}`),
    getNextPageParam: (last) => last.next_cursor,
  })
  const rows = log.data?.pages.flatMap((p) => p.entries)
  return (
    <div className="audit">
      <title>Admin history</title>
      <header>
        <h1>History</h1>
        <p className="quiet">What site admins did, here and on the command line. Entries can’t be changed or removed in the app.</p>
      </header>
      <ErrorNote error={log.error} retry={() => void log.refetch()} />
      {log.isPending && <Loading label="Loading the history" rows={6} />}
      {rows && (
        <table>
          <thead>
            <tr>
              <th>{plural(rows.length, 'action')}{log.hasNextPage && ' so far'}</th>
              <th className="number">When (UTC)</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((e) => (
              <tr key={e.id}>
                <td>
                  <strong>{e.actor}</strong> {siteDeed(e)}
                </td>
                <td className="number">
                  <time dateTime={e.at}>{dayAndTime(e.at)}</time>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {log.hasNextPage && (
        <div>
          <button type="button" onClick={() => void log.fetchNextPage()} disabled={log.isFetchingNextPage}>
            Show older actions
          </button>
        </div>
      )}
    </div>
  )
}
