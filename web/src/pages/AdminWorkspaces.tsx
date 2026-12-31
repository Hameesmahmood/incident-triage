import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { api } from '../api'
import { ErrorNote, Field, Icon, Loading, OwnPassword, WithPassword } from '../components/ui'
import { useList } from '../queries'
import type { SiteWorkspace } from '../types'
import { dayAndTime, money, plural } from '../words'
import { NoMatch, Search } from './Admin'

export function AdminWorkspaces() {
  const { list, rows, words, search } = useList<SiteWorkspace>('workspaces')
  return (
    <>
      <title>Workspaces</title>
      <h1>Workspaces</h1>
      <Search words={words} search={search} by="Name" name="Search workspaces" />
      <ErrorNote error={list.error} retry={() => void list.refetch()} />
      {list.isPending && <Loading label="Loading workspaces" rows={6} />}
      {rows?.length === 0 && (words ? <NoMatch words={words} search={search} /> : <p className="quiet">Nobody has created one yet.</p>)}
      {rows && rows.length > 0 && (
        <table className="rows">
          <thead>
            <tr>
              <th>Workspace</th>
              <th>Investigations</th>
              <th className="number">Members</th>
              <th className="number">Logs and traces</th>
              <th className="number">AI, last 30 days</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((w) => (
              <tr key={w.id}>
                <td className="title">
                  <Link to={w.id}>{w.name}</Link>
                  <small>{w.is_demo ? 'Everyone can look at it' : w.owners.map((o) => o.email).join(', ')}</small>
                </td>
                <td className={w.ai_paused ? 'warn' : undefined}>{w.ai_paused ? 'Paused' : `Up to ${money(w.ai_daily_cap_usd)} a day`}</td>
                <td className="number" data-label="Members">{w.members}</td>
                <td className="number" data-label="Records">{w.records.toLocaleString('en')}</td>
                <td className="number" data-label="AI, 30 days">{money(w.spent_usd)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {list.hasNextPage && (
        <button type="button" onClick={() => void list.fetchNextPage()} disabled={list.isFetchingNextPage}>
          Show older workspaces
        </button>
      )}
    </>
  )
}

export function AdminWorkspace() {
  const { id } = useParams()
  const workspace = useQuery({ queryKey: ['admin', 'workspaces', 'one', id], queryFn: () => api<SiteWorkspace>(`/admin/workspaces/${id}`) })
  const w = workspace.data
  return (
    <div className="settings">
      <title>{w?.name ?? 'Workspace'}</title>
      <Link className="back" to="/admin/workspaces">
        <Icon name="back" /> Workspaces
      </Link>
      <ErrorNote error={workspace.error} retry={() => void workspace.refetch()} />
      {workspace.isPending && <Loading label="Loading the workspace" />}
      {w && (
        <>
          <header>
            <h1>{w.name}</h1>
            <p className="facts">
              <span>Created {dayAndTime(w.created_at)} UTC</span>
              <span>{plural(w.members, 'member')}</span>
              <span>{plural(w.incidents, 'incident')}</span>
              <span>{plural(w.records, 'record')} of logs and traces</span>
              <span>{money(w.spent_usd)} on AI in the last 30 days</span>
            </p>
          </header>
          {w.is_demo ? <p>This is the demo that everyone can look at, so it stays as it is.</p> : <Manage key={w.id} w={w} />}
        </>
      )}
    </div>
  )
}

function Manage({ w }: { w: SiteWorkspace }) {
  const client = useQueryClient()
  const navigate = useNavigate()
  const path = `/admin/workspaces/${w.id}`
  const refresh = () => client.invalidateQueries({ queryKey: ['admin'] })
  const save = useMutation({ mutationFn: (body: object) => api(path, { method: 'PATCH', body }), onSuccess: refresh })
  const remove = useMutation({
    mutationFn: (password: string) => api(`${path}/delete`, { method: 'POST', body: { password } }),
    onSuccess: async () => {
      await navigate('/admin/workspaces')
      client.removeQueries({ queryKey: ['admin', 'workspaces', 'one', w.id] })
      void refresh()
      void client.invalidateQueries({ queryKey: ['me'] })
    },
  })
  const [more, setMore] = useState(false)
  const read = (e: FormEvent<HTMLFormElement>) => {
    const form = new FormData(e.currentTarget)
    return { ai_daily_cap_usd: String(form.get('cap')), ai_paused: form.get('paused') === 'on', password: form.get('password') ?? undefined }
  }
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    save.mutate(read(e), { onSuccess: () => setMore(false) })
  }
  const edited = (e: FormEvent<HTMLFormElement>) => {
    if (save.isSuccess) save.reset()
    const now = read(e)
    setMore(Number(now.ai_daily_cap_usd) > Number(w.ai_daily_cap_usd) || (w.ai_paused && !now.ai_paused))
  }
  return (
    <>
      <section>
        <h2>Investigations</h2>
        <form onSubmit={submit} onChange={edited}>
          <Field label="Most to spend in a day" hint="In US dollars. The workspace’s own admins can change it too.">
            <input name="cap" type="number" min="0" max="1000" step="0.01" required defaultValue={Number(w.ai_daily_cap_usd).toFixed(2)} />
          </Field>
          <label className="tick">
            <input name="paused" type="checkbox" defaultChecked={w.ai_paused} />
            <span>
              Pause all investigations here
              <small>Also stops the ones that are waiting. Only a site admin can undo it.</small>
            </span>
          </label>
          {more && <OwnPassword />}
          <p className="quiet">The workspace’s audit log shows what you change here, as done by this site’s admin.</p>
          <ErrorNote error={save.error} />
          <div className="actions">
            <button type="submit" className="primary" disabled={save.isPending}>
              Save
            </button>
            {save.isSuccess && (
              <span className="saved" role="status">
                <Icon name="check" /> Saved
              </span>
            )}
          </div>
        </form>
      </section>
      <section>
        <h2>{w.owners.length === 1 ? 'Owner' : 'Owners'}</h2>
        <ul>
          {w.owners.map((o) => (
            <li key={o.id}>
              <Link to={`/admin/users/${o.id}`}>{o.name}</Link> <span className="quiet">{o.email}</span>
            </li>
          ))}
        </ul>
        {!w.owners.length && <p className="quiet">Nobody owns it.</p>}
      </section>
      <section>
        <h2>Delete the workspace</h2>
        <p>
          This can’t be undone. It deletes {plural(w.incidents, 'incident')} and {plural(w.records, 'record')} of logs and traces for {w.members === 1 ? 'its only member' : `all ${w.members} members`}.
          The accounts stay.
        </p>
        <WithPassword ask="Delete this workspace" sure={`Delete “${w.name}”`} go={remove.mutateAsync} error={remove.error} />
      </section>
    </>
  )
}
