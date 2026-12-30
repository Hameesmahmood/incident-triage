import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { Link, Navigate, NavLink, Outlet, useLocation, useNavigate, useParams } from 'react-router'
import { api, ApiError } from '../api'
import { ErrorNote, Icon } from '../components/ui'
import { useMe, type Here } from '../queries'
import type { Me } from '../types'

const LAST = 'triage.workspace'
const lastWorkspace = () => {
  try {
    return localStorage.getItem(LAST)
  } catch {
    return null // Storage can be blocked. The first workspace does then.
  }
}

/** Sends people who aren't signed in to do that, and back to where they were going afterwards. */
export function SignedIn() {
  const me = useMe()
  const here = useLocation()
  if (me.isPending) return <Waiting />
  if (me.error instanceof ApiError && me.error.status === 401)
    return <Navigate to="/signin" replace state={{ next: here.pathname + here.search + here.hash }} />
  if (!me.data)
    return (
      <main className="alone">
        <ErrorNote error={me.error} retry={() => void me.refetch()} />
      </main>
    )
  return <Outlet context={me.data} />
}

/** The first answer can take long: free hosts stop a server that nobody uses. */
function Waiting() {
  const [long, setLong] = useState(false)
  useEffect(() => {
    const timer = setTimeout(() => setLong(true), 4000)
    return () => clearTimeout(timer)
  }, [])
  return (
    <main className="alone">
      <p role="status">{long && 'Still waiting for the server. It sleeps when nobody uses it, and can take a minute to wake up.'}</p>
    </main>
  )
}

export function Home() {
  const me = useMe().data!
  // The demo is everyone's to look at, so only its visitor starts there.
  const own = me.workspaces.filter((w) => !w.is_demo || me.user.is_visitor)
  const known = own.find((w) => w.id === lastWorkspace()) ?? own[0]
  return <Navigate to={known ? `/w/${known.id}/incidents` : '/new'} replace />
}

export const Missing = () => (
  <main className="alone">
    <h1>There’s no page here</h1>
    <Link to="/">Go to your incidents</Link>
  </main>
)

export function Account({ user }: { user: Me['user'] }) {
  const navigate = useNavigate()
  const client = useQueryClient()
  const signOut = useMutation({
    mutationFn: () => api('/auth/logout', { method: 'POST' }),
    onSuccess: () => {
      client.clear()
      void navigate('/signin')
    },
  })
  return (
    <div className="account">
      <span title={user.email}>{user.name}</span>
      <button type="button" onClick={() => signOut.mutate()} disabled={signOut.isPending}>
        Sign out
      </button>
    </div>
  )
}

export default function Shell() {
  const me = useMe().data!
  const { ws: id } = useParams()
  const navigate = useNavigate()
  const ws = me.workspaces.find((w) => w.id === id)
  useEffect(() => {
    try {
      if (ws) localStorage.setItem(LAST, ws.id)
    } catch {
      // Only a convenience.
    }
  }, [ws])
  if (!ws)
    return (
      <main className="alone">
        <h1>You don’t have access to this workspace</h1>
        <p>It may have been removed, or you may need an invite from its owner.</p>
        <Link to="/">Go to your workspace</Link>
      </main>
    )
  const pages = [
    ['incidents', 'Incidents'],
    ['lab', 'Lab'],
    ['accuracy', 'Accuracy'],
    ['settings', 'Settings'],
  ] as const
  return (
    <div className="shell">
      <a className="skip" href="#main">
        Skip to content
      </a>
      <header className="rail">
        <select
          className="workspace"
          aria-label="Workspace"
          value={ws.id}
          onChange={(e) => void navigate(e.target.value === 'new' ? '/new' : `/w/${e.target.value}/incidents`)}
        >
          {me.workspaces.map((w) => (
            <option key={w.id} value={w.id}>
              {w.name}
            </option>
          ))}
          {!me.user.is_visitor && <option value="new">New workspace…</option>}
        </select>
        <nav aria-label="Main">
          {pages.map(([path, name]) => (
            <NavLink key={path} to={`/w/${ws.id}/${path}`}>
              <Icon name={path} />
              <span>{name}</span>
            </NavLink>
          ))}
        </nav>
        <div className="foot">
          {me.user.is_site_admin && (
            <Link to="/admin">
              <Icon name="admin" /> Site admin
            </Link>
          )}
          <Account user={me.user} />
        </div>
      </header>
      <main id="main" tabIndex={-1}>
        {ws.is_demo && (
          <div className="scope">
            <p>This demo is read-only. Its investigations are real: an earlier version of the investigator ran them on 23 December 2026. The dates are spread out, so that each failure stands alone.</p>
            {me.user.is_visitor && <Link to="/signup">Create an account</Link>}
          </div>
        )}
        <Outlet key={ws.id} context={{ ws, me: me.user } satisfies Here} />
      </main>
    </div>
  )
}
