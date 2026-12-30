import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { Link, useLocation, useNavigate } from 'react-router'
import { api } from '../api'
import { ErrorNote, Field, Loading } from '../components/ui'
import { useMe } from '../queries'
import type { Role, Workspace } from '../types'
import { aRole } from '../words'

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
  const demo = useAccountForm('/auth/demo')
  const has = useQuery({ queryKey: ['has-demo'], queryFn: () => api<{ available: boolean }>('/auth/demo') })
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
      <p className="quiet">Forgot your password? Ask whoever runs this site for a reset link.</p>
      <p>
        New here?{' '}
        <Link to="/signup" state={{ next }}>
          Create an account
        </Link>
      </p>
      {has.data?.available && (
        <section className="demo">
          <p>You can also look around without an account.</p>
          <button type="button" onClick={() => demo.send.mutate({})} disabled={demo.send.isPending}>
            Open the demo
          </button>
          <ErrorNote error={demo.send.error} />
        </section>
      )}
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

export function Reset() {
  // After the #, as with an invite, so that the token stays out of every server's logs.
  const [token] = useState(() => window.location.hash.slice(1))
  const client = useQueryClient()
  const save = useMutation({
    mutationFn: (password: string) => api('/auth/reset', { method: 'POST', body: { token, password } }),
    onSuccess: () => client.clear(),
  })
  if (save.isSuccess)
    return (
      <main className="alone">
        <About />
        <h1>Your password is changed</h1>
        <p>You were signed out everywhere. Sign in with the new one.</p>
        <Link to="/signin">Sign in</Link>
      </main>
    )
  return (
    <main className="alone">
      <About />
      <h1>Choose a new password</h1>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate(String(new FormData(e.currentTarget).get('password')))
        }}
      >
        <Field label="New password" hint="At least 10 characters.">
          <input name="password" type="password" autoComplete="new-password" required minLength={10} maxLength={256} autoFocus />
        </Field>
        <ErrorNote error={save.error} />
        <button className="primary" disabled={save.isPending}>
          Change password
        </button>
      </form>
    </main>
  )
}

export function NewWorkspace() {
  const demo = useMe().data?.workspaces.find((w) => w.is_demo)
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
      {demo && <Link to={`/w/${demo.id}/incidents`}>Look at the demo first</Link>}
    </main>
  )
}

export function Invite() {
  // The token sits after the #, which browsers never send, so it stays out of every server's logs.
  const [token] = useState(() => window.location.hash.slice(1))
  const visitor = useMe().data?.user.is_visitor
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
    enabled: !visitor,
    retry: false,
    refetchOnWindowFocus: false,
  })
  return (
    <main className="alone">
      <About />
      {visitor ? (
        <>
          <h1>Create an account to join</h1>
          <p>You’re looking at the demo, which can’t join a workspace.</p>
          <Link to="/signup" state={{ next: `/invite#${token}` }}>
            Create an account
          </Link>
        </>
      ) : invite.isPending ? (
        <Loading label="Looking up the invite" rows={2} />
      ) : invite.data ? (
        <>
          <h1>Join {invite.data.workspace}</h1>
          <p>
            {invite.data.invited_by} invited you as {aRole(invite.data.role)}. The link works once.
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
