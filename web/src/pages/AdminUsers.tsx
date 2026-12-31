import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from 'react-router'
import { api } from '../api'
import { ErrorNote, Icon, Loading, Secret, Sure, WithPassword } from '../components/ui'
import { useList, useMe, useOverview } from '../queries'
import type { Account, AccountDetail } from '../types'
import { ago, day, dayAndTime, plural } from '../words'
import { NoMatch, Search } from './Admin'

const state = (u: Account) => (u.is_visitor ? 'Shared by the demo' : u.disabled_at ? 'Turned off' : u.is_site_admin ? 'Site admin' : 'Active')
const seen = (u: Account) => (u.last_seen_at ? ago(u.last_seen_at) : 'Not yet')

export function AdminUsers() {
  const { list, rows, words, search } = useList<Account>('users')
  return (
    <>
      <title>Users</title>
      <h1>Users</h1>
      <Search words={words} search={search} by="Name or email" name="Search users" />
      <ErrorNote error={list.error} retry={() => void list.refetch()} />
      {list.isPending && <Loading label="Loading users" rows={6} />}
      {rows?.length === 0 && <NoMatch words={words} search={search} />}
      {rows && rows.length > 0 && (
        <table className="rows">
          <thead>
            <tr>
              <th>User</th>
              <th>State</th>
              <th className="number">Workspaces</th>
              <th className="number">Last active</th>
              <th className="number">Joined</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((u) => (
              <tr key={u.id}>
                <td className="title">
                  <Link to={u.id}>{u.name}</Link>
                  <small>{u.email}</small>
                </td>
                <td className={u.disabled_at ? 'warn' : undefined}>
                  {state(u)}
                  {u.live_runs && <small>May run live investigations</small>}
                </td>
                <td className="number" data-label="Workspaces">{u.workspace_count}</td>
                <td className="number" data-label="Last active">{seen(u)}</td>
                <td className="number" data-label="Joined">{day(u.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {list.hasNextPage && (
        <button type="button" onClick={() => void list.fetchNextPage()} disabled={list.isFetchingNextPage}>
          Show older accounts
        </button>
      )}
    </>
  )
}

export function AdminUser() {
  const { id } = useParams()
  const user = useQuery({ queryKey: ['admin', 'users', 'one', id], queryFn: () => api<AccountDetail>(`/admin/users/${id}`) })
  const u = user.data
  return (
    <div className="settings">
      <title>{u?.name ?? 'User'}</title>
      <Link className="back" to="/admin/users">
        <Icon name="back" /> Users
      </Link>
      <ErrorNote error={user.error} retry={() => void user.refetch()} />
      {user.isPending && <Loading label="Loading the account" />}
      {u && (
        <>
          <header>
            <h1>{u.name}</h1>
            <p className="facts">
              <span>{u.email}</span>
              <span className={u.disabled_at ? 'warn' : undefined}>{state(u)}</span>
              <span>Joined {dayAndTime(u.created_at)} UTC</span>
              <span>Last active: {seen(u).toLowerCase()}</span>
            </p>
          </header>
          {u.is_visitor ? <p>Everyone who opens the demo shares this account. It can look at the demo and nothing else, so it stays as it is.</p> : <Manage u={u} />}
        </>
      )}
    </div>
  )
}

function Manage({ u }: { u: AccountDetail }) {
  const me = useMe().data!.user
  const client = useQueryClient()
  const navigate = useNavigate()
  const open = useOverview().data?.live_runs_open
  const path = `/admin/users/${u.id}`
  const refresh = () => client.invalidateQueries({ queryKey: ['admin'] })
  const change = useMutation({ mutationFn: (body: { disabled?: boolean; live_runs?: boolean; password?: string }) => api(path, { method: 'PATCH', body }), onSuccess: refresh })
  const signOut = useMutation({
    mutationFn: () => api(`${path}/sign-out`, { method: 'POST' }),
    // Your own session ends too, and the app then asks you to sign in.
    onSuccess: () => (u.id === me.id ? client.invalidateQueries({ queryKey: ['me'] }) : refresh()),
  })
  const link = useMutation({ mutationFn: (password: string) => api<{ token: string }>(`${path}/reset-link`, { method: 'POST', body: { password } }), onSuccess: refresh })
  const remove = useMutation({
    mutationFn: (password: string) => api(`${path}/delete`, { method: 'POST', body: { password } }),
    onSuccess: async () => {
      await navigate('/admin/users')
      client.removeQueries({ queryKey: ['admin', 'users', 'one', u.id] })
      void refresh()
    },
  })
  const another = u.is_site_admin && u.id !== me.id
  const alone = u.workspaces.filter((w) => w.members === 1)
  return (
    <>
      {u.is_site_admin && <p className="scope">{another ? 'This is another site admin. Their account' : 'This is your own account. It'} can only be turned off or deleted after site admin is taken away on the command line.</p>}
      <section>
        <h2>Access</h2>
        {u.live_runs ? (
          <p>
            May run live investigations, connect systems, add alerts and use the Lab. Taking that away also disconnects the systems they connected. A workspace that investigates by itself goes on: pause it to stop that.{' '}
            <Sure ask="Stop allowing it" sure={`Stop allowing ${u.name}`} busy={change.isPending} go={() => change.mutate({ live_runs: false })} />
          </p>
        ) : (
          <>
            <p>{open ? 'On this installation everyone may run live investigations.' : 'May not run live investigations, which cost a few cents each. Allowing it also lets them connect systems, add alerts and use the Lab.'}</p>
            <WithPassword ask="Allow live investigations" sure={`Allow ${u.name}`} look="primary" go={(password) => change.mutateAsync({ live_runs: true, password })} error={change.variables?.live_runs && change.error} />
          </>
        )}
        <ErrorNote error={(!change.variables?.password && change.error) || signOut.error} />
        {!another && (
          <p>
            {u.sessions ? `${plural(u.sessions, 'open session')}.` : 'Not signed in anywhere.'}{' '}
            {u.sessions > 0 && <Sure ask="Sign out everywhere" sure={`Sign out ${u.name} everywhere`} busy={signOut.isPending} go={() => signOut.mutate()} />}
          </p>
        )}
        {!u.is_site_admin && (
          u.disabled_at ? (
            <>
              <p>Turned off {ago(u.disabled_at)}. They can’t sign in.</p>
              <WithPassword ask="Turn on again" sure={`Turn on ${u.name}’s account`} look="primary" go={(password) => change.mutateAsync({ disabled: false, password })} error={change.variables?.disabled === false && change.error} />
            </>
          ) : (
            <p>
              Turning the account off signs them out, keeps them out and disconnects the systems they connected. Nothing is deleted.{' '}
              <Sure ask="Turn off" sure={`Turn off ${u.name}’s account`} busy={change.isPending} go={() => change.mutate({ disabled: true })} />
            </p>
          )
        )}
      </section>
      {!another && !u.disabled_at && (
        <section>
          <h2>Password</h2>
          <p>A reset link lets {u.id === me.id ? 'you' : u.name} choose a new password. The old one works until then.{u.reset_expires_at && ` The last link is unused and works until ${dayAndTime(u.reset_expires_at)} UTC. A new one replaces it.`}</p>
          {link.data ? (
            <Secret text={`${location.origin}/reset#${link.data.token}`} note={`Send this to ${u.name} only: whoever opens it can take over the account. It works once, for 24 hours, and isn’t shown again.`} />
          ) : (
            <WithPassword ask="Create a reset link" sure="Create the link" go={link.mutateAsync} error={link.error} />
          )}
        </section>
      )}
      <section>
        <h2>Workspaces</h2>
        {u.workspaces.length ? (
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Role</th>
                <th className="number">Members</th>
              </tr>
            </thead>
            <tbody>
              {u.workspaces.map((w) => (
                <tr key={w.id}>
                  <td>
                    <Link to={`/admin/workspaces/${w.id}`}>{w.name}</Link>
                  </td>
                  <td>{w.role[0]!.toUpperCase() + w.role.slice(1)}</td>
                  <td className="number">{w.members}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="quiet">None.</p>
        )}
      </section>
      {!u.is_site_admin && (
        <section>
          <h2>Delete the account</h2>
          <p>
            This can’t be undone.
            {alone.length > 0 && ` Nobody else is in ${alone.map((w) => `“${w.name}”`).join(', ')}, so everything in there is deleted too.`} What {u.name} wrote in shared workspaces stays, without the name.
          </p>
          <WithPassword ask="Delete this account" sure={`Delete ${u.name}’s account`} go={remove.mutateAsync} error={remove.error} />
        </section>
      )}
    </>
  )
}
