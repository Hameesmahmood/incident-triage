import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { FormEvent } from 'react'
import { api } from '../api'
import type { IncidentDetail } from '../types'
import { dayAndTime, resultText } from '../words'
import { ErrorNote } from './ui'

function happened(e: IncidentDetail['events'][number]): string {
  switch (e.kind) {
    case 'opened':
      return 'Incident opened'
    case 'assigned':
      return e.detail.to === e.actor ? `${e.actor} took this incident` : `${e.actor ?? 'Someone'} assigned it to ${e.detail.to}`
    case 'unassigned':
      return `${e.actor ?? 'Someone'} removed the assignee`
    case 'investigation_requested':
      return `${e.actor ?? 'Someone'} asked for an investigation`
    case 'investigated':
      return `Investigation finished: ${resultText({ status: e.detail.status as 'diagnosed', category: e.detail.category ?? null, confidence: null }).toLowerCase()}`
    default:
      return `${e.actor ?? 'Someone'} ${e.kind} it`
  }
}

/** What people said and did, in one list, oldest first. */
export function History({ ws, incident, mayWrite }: { ws: string; incident: IncidentDetail; mayWrite: boolean }) {
  const client = useQueryClient()
  const send = useMutation({
    mutationFn: (body: string) => api(`/workspaces/${ws}/incidents/${incident.id}/comments`, { method: 'POST', body: { body } }),
    onSuccess: () => client.invalidateQueries({ queryKey: ['incident', ws, incident.id] }),
  })
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = e.currentTarget
    send.mutate(String(new FormData(form).get('body')), { onSuccess: () => form.reset() })
  }
  const items = [
    ...incident.events.map((e) => ({ key: `e${e.id}`, at: e.at, event: happened(e), comment: null })),
    ...incident.comments.map((c) => ({ key: c.id, at: c.created_at, event: null, comment: c })),
  ].sort((a, b) => Date.parse(a.at) - Date.parse(b.at))
  return (
    <section className="history" aria-labelledby="history-title">
      <h2 id="history-title">History and comments</h2>
      <ol>
        {items.map((i) => (
          <li key={i.key} className={i.comment ? 'comment' : undefined}>
            {i.comment ? (
              <>
                <strong>{i.comment.author ?? 'Former member'}</strong> <time>{dayAndTime(i.at)}</time>
                <p>{i.comment.body}</p>
              </>
            ) : (
              <>
                {i.event} <time>{dayAndTime(i.at)}</time>
              </>
            )}
          </li>
        ))}
      </ol>
      {mayWrite && (
        <form onSubmit={submit}>
          <label className="field">
            <span>Add a comment</span>
            <textarea name="body" rows={3} required maxLength={5000} />
          </label>
          <ErrorNote error={send.error} />
          <button type="submit" disabled={send.isPending}>
            Post comment
          </button>
        </form>
      )}
    </section>
  )
}
