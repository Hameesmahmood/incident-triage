import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api } from '../api'
import { ErrorNote, Field, Icon, Secret, Sure } from '../components/ui'
import { useHere } from '../queries'
import type { Channel } from '../types'
import { ago, clock } from '../words'

const HINTS = {
  slack: 'The incoming webhook Slack gives you for one of its channels. It starts with https://hooks.slack.com/',
  webhook: 'Each alert is sent there as JSON, signed so that the receiver can tell it came from here.',
}

/** Where the workspace's alerts go, and how the latest one went. */
export default function Alerts() {
  const { ws } = useHere()
  const client = useQueryClient()
  const key = ['alert-channels', ws.id]
  const path = `/workspaces/${ws.id}/alert-channels`
  const [kind, setKind] = useState<Channel['kind']>('slack')
  const channels = useQuery({
    queryKey: key,
    queryFn: () => api<Channel[]>(path),
    refetchInterval: (q) => (q.state.data?.some((c) => c.last && !c.last.sent && !c.last.error) ? 1000 : false),
  })
  const refresh = () => client.invalidateQueries({ queryKey: key })
  const add = useMutation({ mutationFn: (body: object) => api<{ secret?: string }>(path, { method: 'POST', body }), onSuccess: refresh })
  const test = useMutation({ mutationFn: (id: string) => api(`${path}/${id}/test`, { method: 'POST' }), onSuccess: refresh })
  const remove = useMutation({ mutationFn: (id: string) => api(`${path}/${id}`, { method: 'DELETE' }), onSuccess: refresh })
  return (
    <section id="alerts">
      <h2>Alerts</h2>
      <p>Get a message when an incident opens, and another when its investigation ends.</p>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          const form = e.currentTarget
          add.mutate(Object.fromEntries(new FormData(form)), {
            onSuccess: () => {
              form.reset()
              setKind('slack')
            },
          })
        }}
      >
        <Field label="Send to">
          <select name="kind" defaultValue="slack" onChange={(e) => setKind(e.target.value as Channel['kind'])}>
            <option value="slack">Slack</option>
            <option value="webhook">A webhook</option>
          </select>
        </Field>
        <Field label="Name of the channel">
          <input name="name" required maxLength={80} />
        </Field>
        <Field label="Address" hint={HINTS[kind]}>
          <input name="url" type="url" required maxLength={2000} autoComplete="off" />
        </Field>
        <button type="submit" disabled={add.isPending}>
          Add channel
        </button>
      </form>
      <ErrorNote error={channels.error ?? add.error ?? test.error ?? remove.error} />
      {add.data?.secret && <Secret text={add.data.secret} note="The receiver checks the signature of each alert with this secret, as Standard Webhooks describes. It isn’t shown again." />}
      {channels.data && channels.data.length > 0 && (
        <table className="channels">
          <thead>
            <tr>
              <th>Channel</th>
              <th>Latest alert</th>
              <th>
                <span className="hidden">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {channels.data.map((c) => (
              <tr key={c.id}>
                <td>
                  {c.name}
                  <small>
                    {c.kind === 'slack' ? 'Slack' : c.host}
                    {c.added_by && `, added by ${c.added_by}`}
                  </small>
                </td>
                <td>
                  <Latest of={c.last} />
                </td>
                <td className="end">
                  <button type="button" className="link" onClick={() => test.mutate(c.id)} disabled={test.isPending}>
                    Send a test
                  </button>{' '}
                  <Sure ask="Remove" sure={`Remove ${c.name}`} busy={remove.isPending} go={() => remove.mutate(c.id)} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}

function Latest({ of }: { of: Channel['last'] }) {
  if (!of) return <span className="quiet">Nothing sent yet</span>
  const what = of.test ? 'test' : 'alert'
  if (of.sent)
    return (
      <>
        <span className="right">
          <Icon name="check" /> {of.test ? 'Test delivered' : 'Delivered'}
        </span>
        <small>{ago(of.at)}</small>
      </>
    )
  if (!of.error) return <span className="quiet">Sending the {what}</span>
  return (
    <>
      <span className="wrong">
        <Icon name="cross" /> The {what} wasn’t delivered.
      </span>{' '}
      {of.error}
      <small>{of.next_try ? `Next try at ${clock(of.next_try).slice(0, 5)} UTC` : ago(of.at)}</small>
    </>
  )
}
