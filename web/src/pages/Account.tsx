import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { Link, useLocation, useNavigate } from 'react-router'
import { api } from '../api'
import { ErrorNote, Field, Loading } from '../components/ui'
import type { Role, Workspace } from '../types'

/** Only ever a path of our own, so a crafted link can't send someone elsewhere after signing in. */
const nextOf = (state: unknown): string => {
  const next = (state as { next?: unknown } | null)?.next
  return typeof next === 'string' && /^\/(?![/\\])/.test(next) ? next : '/'
}

function useAccountForm(path: string) {
  const client = useQueryClient()
  const navigate = useNavigate()
  const next = nextOf(useLocation().state)
  const send = useMutation({
    mutationFn: (body: object) => api(path, { method: 'POST', body }),
    onSuccess: () => {
      client.clear()
      void navigate(next, { replace: true })
    },
  })
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    send.mutate(Object.fromEntries(new FormData(e.currentTarget)))
  }
  return { send, submit, next }
}

const About = () => (
  <p className="about">
    <img src="/favicon.svg" alt="" width="32" height="32" />
    <span>
      <strong>Incident triage</strong>
      An AI investigator finds what broke and shows its evidence.
    </span>
  </p>
)

export function SignIn() {
  const { send, submit, next } = useAccountForm('/auth/login')
  return (
    <main className="alone">
      <About />
      <h1>Sign in</h1>
      <form onSubmit={submit}>
        <Field label="Email">
          <input name="email" type="email" autoComplete="username" required autoFocus />
        </Field>
        <Field label="Password">
          <input name="password" type="password" autoComplete="current-password" required />
        </Field>
        <ErrorNote error={send.error} />
        <button className="primary" disabled={send.isPending}>
          {send.isPending ? 'Signing in' : 'Sign in'}
        </button>
      </form>
      <p>
        New here?{' '}
        <Link to="/signup" state={{ next }}>
          Create an account
        </Link>
      </p>
    </main>
  )
}

export function SignUp() {
  const { send, submit, next } = useAccountForm('/auth/signup')
  return (
    <main className="alone">
      <About />
      <h1>Create an account</h1>
      <form onSubmit={submit}>
        <Field label="Your name" hint="Your team sees it on incidents and comments.">
          <input name="name" autoComplete="name" required maxLength={100} autoFocus />
        </Field>
        <Field label="Email">
          <input name="email" type="email" autoComplete="username" required />
        </Field>
        <Field label="Password" hint="At least 10 characters.">
          <input name="password" type="password" autoComplete="new-password" required minLength={10} maxLength={256} />
        </Field>
        <ErrorNote error={send.error} />
        <button className="primary" disabled={send.isPending}>
          {send.isPending ? 'Creating account' : 'Create account'}
        </button>
      </form>
      <p>
        Already have one?{' '}
        <Link to="/signin" state={{ next }}>
          Sign in
        </Link>
      </p>
    </main>
  )
}

export function NewWorkspace() {
  const client = useQueryClient()
  const navigate = useNavigate()
  const create = useMutation({
    mutationFn: (name: string) => api<Workspace>('/workspaces', { method: 'POST', body: { name } }),
    onSuccess: async (ws) => {
      await client.invalidateQueries({ queryKey: ['me'] })
      void navigate(`/w/${ws.id}/settings#connect`)
    },
  })
  return (
    <main className="alone">
      <h1>Create a workspace</h1>
      <p>A workspace holds one team’s incidents, systems and people.</p>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          create.mutate(String(new FormData(e.currentTarget).get('name')))
        }}
      >
        <Field label="Workspace name">
          <input name="name" required maxLength={80} autoFocus />
        </Field>
        <ErrorNote error={create.error} />
        <button className="primary" disabled={create.isPending}>
          Create workspace
        </button>
      </form>
      <p>Joining a team that’s already here? Open the invite link they sent you.</p>
    </main>
  )
}

export function Invite() {
  // The token sits after the #, which browsers never send, so it stays out of every server's logs.
  const [token] = useState(() => window.location.hash.slice(1))
  const client = useQueryClient()
  const navigate = useNavigate()
  const join = useMutation({
    mutationFn: () => api<{ workspace_id: string }>('/invites/accept', { method: 'POST', body: { token } }),
    onSuccess: async ({ workspace_id }) => {
      await client.invalidateQueries({ queryKey: ['me'] })
      void navigate(`/w/${workspace_id}/incidents`, { replace: true })
    },
  })
  const invite = useQuery({
    queryKey: ['invite', token],
    queryFn: () => api<{ workspace: string; role: Role; invited_by: string }>('/invites/preview', { method: 'POST', body: { token } }),
    retry: false,
    refetchOnWindowFocus: false,
  })
  return (
    <main className="alone">
      <About />
      {invite.isPending ? (
        <Loading label="Looking up the invite" rows={2} />
      ) : invite.data ? (
        <>
          <h1>Join {invite.data.workspace}</h1>
          <p>
            {invite.data.invited_by} invited you as {invite.data.role === 'admin' ? 'an' : 'a'} {invite.data.role}. The link works once.
          </p>
          <ErrorNote error={join.error} />
          <button type="button" className="primary" onClick={() => join.mutate()} disabled={join.isPending}>
            Accept invite
          </button>
        </>
      ) : (
        <>
          <h1>This invite can’t be used</h1>
          <ErrorNote error={invite.error} />
          <p>Ask whoever sent it for a new link.</p>
        </>
      )}
      <Link to="/">Go to your workspaces</Link>
    </main>
  )
}
