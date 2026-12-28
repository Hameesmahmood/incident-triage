import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState, type FormEvent } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { api } from '../api'
import { ErrorNote, Field, Icon, Loading } from '../components/ui'
import { useHere } from '../queries'
import type { Role, Workspace } from '../types'
import { ago, can, dayAndTime } from '../words'

type Member = { id: string; name: string; email: string; role: Role }
type Invite = { id: string; role: Role; created_by: string; expires_at: string }
type Token = { id: string; name: string; created_at: string; last_used_at: string | null }

const ROLES: Record<Role, string> = {
  viewer: 'Viewer: can look at everything',
  responder: 'Responder: works on incidents',
  admin: 'Admin: also manages people, systems and spending',
  owner: 'Owner: also manages admins',
}
const short = (r: Role) => r[0]!.toUpperCase() + r.slice(1)

export default function Settings() {
  const { ws } = useHere()
  const { hash } = useLocation()
  const settings = useQuery({ queryKey: ['workspace', ws.id], queryFn: () => api<Workspace>(`/workspaces/${ws.id}`) })
  const loaded = settings.isSuccess
  useEffect(() => {
    if (loaded && hash) document.getElementById(hash.slice(1))?.scrollIntoView()
  }, [loaded, hash])
  const admin = can(ws.role, 'admin')
  return (
    <div className="settings">
      <title>Settings</title>
      <h1>Settings</h1>
      <ErrorNote error={settings.error} retry={() => void settings.refetch()} />
      {settings.isPending && <Loading label="Loading settings" />}
      {settings.data && <General key={ws.id} now={settings.data} admin={admin} />}
      <Members admin={admin} />
      {admin && <Invites />}
      {admin && <Systems />}
    </div>
  )
}

function General({ now, admin }: { now: Workspace; admin: boolean }) {
  const client = useQueryClient()
  const save = useMutation({
    mutationFn: (body: object) => api<Workspace>(`/workspaces/${now.id}`, { method: 'PATCH', body }),
    onSuccess: async (saved) => {
      await client.cancelQueries({ queryKey: ['workspace', now.id] })
      client.setQueryData(['workspace', now.id], saved)
      void client.invalidateQueries({ queryKey: ['me'] })
    },
  })
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = new FormData(e.currentTarget)
    save.mutate({ name: form.get('name'), ai_daily_cap_usd: form.get('cap'), auto_investigate: form.get('auto') === 'on' })
  }
  return (
    <section>
      <h2>Workspace</h2>
      <form onSubmit={submit} onChange={() => save.isSuccess && save.reset()}>
        <fieldset disabled={!admin}>
          <Field label="Name">
            <input name="name" required maxLength={80} defaultValue={now.name} />
          </Field>
          <Field label="Most to spend on investigations in a day" hint="In US dollars. At the limit, new investigations stop and say why.">
            <input name="cap" type="number" min="0" max="1000" step="0.01" required defaultValue={Number(now.ai_daily_cap_usd).toFixed(2)} />
          </Field>
          <label className="tick">
            <input name="auto" type="checkbox" defaultChecked={now.auto_investigate} />
            <span>
              Investigate every new incident by itself
              <small>Each investigation costs a few cents.</small>
            </span>
          </label>
        </fieldset>
        {!admin && <p className="quiet">Only admins and owners can change these.</p>}
        <ErrorNote error={save.error} />
        {admin && (
          <div className="actions">
            <button type="submit" className="primary" disabled={save.isPending}>
              Save settings
            </button>
            {save.isSuccess && (
              <span className="saved" role="status">
                <Icon name="check" /> Saved
              </span>
            )}
          </div>
        )}
      </form>
    </section>
  )
}

function Members({ admin }: { admin: boolean }) {
  const { ws, me } = useHere()
  const client = useQueryClient()
  const navigate = useNavigate()
  const key = ['members', ws.id]
  const members = useQuery({ queryKey: key, queryFn: () => api<Member[]>(`/workspaces/${ws.id}/members`) })
  const refresh = async (_: unknown, m: { id: string }) => {
    await client.invalidateQueries({ queryKey: key })
    if (m.id === me.id) await client.invalidateQueries({ queryKey: ['me'] })
  }
  const change = useMutation({
    mutationFn: ({ id, role }: { id: string; role: Role }) => api(`/workspaces/${ws.id}/members/${id}`, { method: 'PATCH', body: { role } }),
    onSuccess: refresh,
  })
  const remove = useMutation({
    mutationFn: ({ id }: { id: string }) => api(`/workspaces/${ws.id}/members/${id}`, { method: 'DELETE' }),
    onSuccess: async (_, m) => {
      if (m.id === me.id) {
        await client.invalidateQueries({ queryKey: ['me'] })
        void navigate('/')
      } else await client.invalidateQueries({ queryKey: key })
    },
  })
  // The server decides; this only hides what it would refuse.
  const manages = (m: Member) => ws.role === 'owner' || (admin && !can(m.role, 'admin'))
  return (
    <section>
      <h2>People</h2>
      <ErrorNote error={members.error ?? change.error ?? remove.error} />
      {members.isPending && <Loading label="Loading people" rows={2} />}
      {members.data && (
        <table className="people">
          <thead>
            <tr>
              <th>Name</th>
              <th>Role</th>
              <th>
                <span className="hidden">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {members.data.map((m) => (
              <tr key={m.id}>
                <td>
                  {m.name}
                  {m.id === me.id && ' (you)'}
                  <small>{m.email}</small>
                </td>
                <td>
                  {manages(m) ? (
                    <select aria-label={`Role of ${m.name}`} value={change.isPending && change.variables.id === m.id ? change.variables.role : m.role} disabled={change.isPending} onChange={(e) => change.mutate({ id: m.id, role: e.target.value as Role })}>
                      {(ws.role === 'owner' ? (['viewer', 'responder', 'admin', 'owner'] as const) : (['viewer', 'responder'] as const)).map((r) => (
                        <option key={r} value={r}>
                          {short(r)}
                        </option>
                      ))}
                    </select>
                  ) : (
                    short(m.role)
                  )}
                </td>
                <td className="end">
                  {(manages(m) || m.id === me.id) && (
                    <Sure ask={m.id === me.id ? 'Leave' : 'Remove'} sure={m.id === me.id ? 'Leave this workspace' : `Remove ${m.name}`} busy={remove.isPending} go={() => remove.mutate({ id: m.id })} />
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}

function Invites() {
  const { ws } = useHere()
  const client = useQueryClient()
  const key = ['invites', ws.id]
  const path = `/workspaces/${ws.id}/invites`
  const invites = useQuery({ queryKey: key, queryFn: () => api<Invite[]>(path) })
  const refresh = () => client.invalidateQueries({ queryKey: key })
  const create = useMutation({ mutationFn: (role: string) => api<{ token: string }>(path, { method: 'POST', body: { role } }), onSuccess: refresh })
  const revoke = useMutation({ mutationFn: (id: string) => api(`${path}/${id}`, { method: 'DELETE' }), onSuccess: refresh })
  return (
    <section>
      <h2>Invites</h2>
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault()
          create.mutate(String(new FormData(e.currentTarget).get('role')))
        }}
      >
        <Field label="Role of the new person">
          <select name="role" defaultValue="responder">
            {(['viewer', 'responder', ...(ws.role === 'owner' ? (['admin'] as const) : [])] as const).map((r) => (
              <option key={r} value={r}>
                {ROLES[r]}
              </option>
            ))}
          </select>
        </Field>
        <button type="submit" disabled={create.isPending}>
          Create invite link
        </button>
      </form>
      <ErrorNote error={invites.error ?? create.error ?? revoke.error} />
      {create.data && <Secret text={`${location.origin}/invite#${create.data.token}`} note="Send this link to one person. It works once, for 7 days, and isn’t shown again." />}
      {invites.data && invites.data.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Open invites</th>
              <th>Expires</th>
              <th>
                <span className="hidden">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {invites.data.map((i) => (
              <tr key={i.id}>
                <td>
                  {short(i.role)}
                  <small>Created by {i.created_by}</small>
                </td>
                <td>{dayAndTime(i.expires_at)}</td>
                <td className="end">
                  <button type="button" className="link" onClick={() => revoke.mutate(i.id)} disabled={revoke.isPending}>
                    Cancel invite
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}

function Systems() {
  const { ws } = useHere()
  const client = useQueryClient()
  const key = ['tokens', ws.id]
  const path = `/workspaces/${ws.id}/ingest-tokens`
  const tokens = useQuery({ queryKey: key, queryFn: () => api<Token[]>(path) })
  const refresh = () => client.invalidateQueries({ queryKey: key })
  const create = useMutation({ mutationFn: (name: string) => api<{ token: string }>(path, { method: 'POST', body: { name } }), onSuccess: refresh })
  const revoke = useMutation({ mutationFn: (id: string) => api(`${path}/${id}`, { method: 'DELETE' }), onSuccess: refresh })
  return (
    <section id="connect">
      <h2>Connected systems</h2>
      <p>Anything that speaks OpenTelemetry can send its logs and traces here. Give each system a token of its own.</p>
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault()
          const form = e.currentTarget
          create.mutate(String(new FormData(form).get('name')), { onSuccess: () => form.reset() })
        }}
      >
        <Field label="Name of the system">
          <input name="name" required maxLength={80} />
        </Field>
        <button type="submit" disabled={create.isPending}>
          Create token
        </button>
      </form>
      <ErrorNote error={tokens.error ?? create.error ?? revoke.error} />
      {create.data && (
        <Secret
          text={[
            `OTEL_EXPORTER_OTLP_ENDPOINT=${location.origin}`,
            'OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf',
            `OTEL_EXPORTER_OTLP_HEADERS=authorization=Bearer%20${create.data.token}`,
          ].join('\n')}
          note="Set these where the system runs. The token isn’t shown again."
        />
      )}
      {tokens.data && tokens.data.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>System</th>
              <th>Last heard from</th>
              <th>
                <span className="hidden">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {tokens.data.map((t) => (
              <tr key={t.id}>
                <td>
                  {t.name}
                  <small>Connected {dayAndTime(t.created_at)}</small>
                </td>
                <td className={t.last_used_at ? undefined : 'quiet'}>{t.last_used_at ? ago(t.last_used_at) : 'Never'}</td>
                <td className="end">
                  <Sure ask="Disconnect" sure={`Disconnect ${t.name}`} busy={revoke.isPending} go={() => revoke.mutate(t.id)} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}

/** Asks once more in place, for what can't be undone. */
function Sure({ ask, sure, busy, go }: { ask: string; sure: string; busy: boolean; go: () => void }) {
  const [asked, setAsked] = useState(false)
  if (!asked)
    return (
      <button type="button" className="link" onClick={() => setAsked(true)}>
        {ask}
      </button>
    )
  return (
    <span className="sure">
      <button type="button" className="danger" autoFocus disabled={busy} onClick={go}>
        {sure}
      </button>
      <button type="button" className="link" onClick={() => setAsked(false)}>
        Keep
      </button>
    </span>
  )
}

function Secret({ text, note }: { text: string; note: string }) {
  const [copied, setCopied] = useState<boolean | null>(null)
  return (
    <div className="secret" role="status">
      <p>{note}</p>
      <pre>{text}</pre>
      <button type="button" onClick={() => void navigator.clipboard.writeText(text).then(() => setCopied(true), () => setCopied(false))}>
        <Icon name={copied ? 'check' : 'copy'} /> {copied ? 'Copied' : 'Copy'}
      </button>
      {copied === false && <p>Copying didn’t work. Select the text and copy it yourself.</p>}
    </div>
  )
}
