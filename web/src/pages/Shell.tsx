import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { Link, Navigate, NavLink, Outlet, useLocation, useNavigate, useParams } from 'react-router'
import { api, ApiError } from '../api'
import { ErrorNote, Icon } from '../components/ui'
import { useMe, type Here } from '../queries'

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
  if (me.isPending) return <div className="booting" role="status" aria-label="Loading" />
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

export function Home() {
  const { data } = useMe()
  const known = data?.workspaces.find((w) => w.id === lastWorkspace()) ?? data?.workspaces[0]
  return <Navigate to={known ? `/w/${known.id}/incidents` : '/new'} replace />
}

export default function Shell() {
  const me = useMe().data!
  const { ws: id } = useParams()
  const navigate = useNavigate()
  const client = useQueryClient()
  const signOut = useMutation({
    mutationFn: () => api('/auth/logout', { method: 'POST' }),
    onSuccess: () => {
      client.clear()
      void navigate('/signin')
    },
  })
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
          <option value="new">New workspace…</option>
        </select>
        <nav aria-label="Main">
          {pages.map(([path, name]) => (
            <NavLink key={path} to={`/w/${ws.id}/${path}`}>
              <Icon name={path} />
              <span>{name}</span>
            </NavLink>
          ))}
        </nav>
        <div className="account">
          <span title={me.user.email}>{me.user.name}</span>
          <button type="button" onClick={() => signOut.mutate()} disabled={signOut.isPending}>
            Sign out
          </button>
        </div>
      </header>
      <main id="main" tabIndex={-1}>
        <Outlet key={ws.id} context={{ ws, me: me.user } satisfies Here} />
      </main>
    </div>
  )
}
