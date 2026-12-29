import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { api } from '../api'
import { useHere } from '../queries'
import type { Run } from '../types'
import { CATEGORIES, categoryName, clock, evidenceLink } from '../words'
import { ErrorNote, Icon } from './ui'

const KIND = { log: 'Log', span: 'Span', trace: 'Trace', change: 'Change' }

export function Diagnosis({ ws, base, run, mayJudge }: { ws: string; base: string; run: Run; mayJudge: boolean }) {
  if (run.status === 'queued' || run.status === 'running')
    return (
      <section className="diagnosis">
        <h2>{run.status === 'queued' ? 'Waiting to be investigated' : 'Looking for the cause'}</h2>
        <p className="quiet">The answer appears here with its evidence. Each step shows up as it happens.</p>
      </section>
    )
  const cause = run.category ? (CATEGORIES[run.category]?.cause ?? run.category) : null
  return (
    <section className="diagnosis">
      <h2>{run.status === 'diagnosed' ? cause : run.status === 'inconclusive' ? 'The cause isn’t clear' : 'The investigation failed'}</h2>
      {run.status === 'diagnosed' && (
        <p className={`confidence ${run.confidence}`}>
          <svg viewBox="0 0 34 10" aria-hidden="true">
            {['low', 'medium', 'high'].map((level, i) => (
              <rect key={level} x={i * 12} y="1" width="10" height="8" rx="1.5" className={i <= ['low', 'medium', 'high'].indexOf(run.confidence!) ? 'on' : ''} />
            ))}
          </svg>
          {{ low: 'Low', medium: 'Medium', high: 'High' }[run.confidence!]} confidence, {categoryName(run.category).toLowerCase()}
        </p>
      )}
      {run.reason && <p>{run.reason}</p>}
      {run.summary && <p>{run.summary}</p>}
      {run.evidence.length > 0 && (
        <>
          <h3>Evidence</h3>
          <ul className="evidence">
            {run.evidence.map((e) => (
              <li key={`${e.kind}${e.id}`}>
                <Link to={evidenceLink(base, run.id, e)}>
                  <span className="kind">{KIND[e.kind]}</span>
                  <time>{clock(e.at)}</time>
                  <span>{e.shows}</span>
                  <Icon name="open" />
                </Link>
              </li>
            ))}
          </ul>
        </>
      )}
      {run.suggested_fix && (
        <>
          <h3>Suggested fix</h3>
          <p>{run.suggested_fix}</p>
        </>
      )}
      <Verdict key={run.id} ws={ws} run={run} mayJudge={mayJudge} />
    </section>
  )
}

/** The team's word on the diagnosis. It feeds the Accuracy page. */
function Verdict({ ws, run, mayJudge }: { ws: string; run: Run; mayJudge: boolean }) {
  const client = useQueryClient()
  const { is_demo } = useHere().ws
  const [asking, setAsking] = useState(false)
  const save = useMutation({
    mutationFn: (body: { correct: boolean; category?: string; note?: string }) =>
      api(`/workspaces/${ws}/investigations/${run.id}/feedback`, { method: 'PUT', body }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['incident', ws, run.incident_id] })
      setAsking(false)
    },
  })
  const given = run.feedback
  if (run.status === 'failed' || (!given && !mayJudge)) return null

  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const form = new FormData(e.currentTarget)
    save.mutate({ correct: false, category: String(form.get('category')) || undefined, note: String(form.get('note')) })
  }
  return (
    <div className="verdict">
      {given && !asking ? (
        <>
          <p>
            <Icon name={given.correct ? 'check' : 'cross'} />
            <span>
              {is_demo
                ? given.correct
                  ? 'Right. This is how the sample shop was broken on purpose'
                  : 'The sample shop was broken on purpose'
                : `${given.by ?? 'Someone'} ${given.correct ? 'confirmed this diagnosis' : run.status === 'diagnosed' ? 'marked this diagnosis wrong' : 'said what the cause was'}`}
              {given.category && `: ${categoryName(given.category).toLowerCase()}`}
              {given.note && <q>{given.note}</q>}
            </span>
          </p>
          {mayJudge && (
            <button type="button" className="link" onClick={() => setAsking(true)}>
              Change
            </button>
          )}
        </>
      ) : asking && mayJudge ? (
        <form onSubmit={submit}>
          <label className="field">
            <span>What was the cause?</span>
            <select name="category" defaultValue={given?.category ?? ''} autoFocus>
              <option value="">Not known yet</option>
              {Object.entries(CATEGORIES).map(([id, c]) => (
                <option key={id} value={id}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>What did it miss? (optional)</span>
            <textarea name="note" rows={2} maxLength={1000} defaultValue={given?.note} />
          </label>
          <ErrorNote error={save.error} />
          <div className="actions">
            <button type="submit" className="primary" disabled={save.isPending}>
              Save cause
            </button>
            {run.status === 'diagnosed' && given && !given.correct && (
              <button type="button" onClick={() => save.mutate({ correct: true })} disabled={save.isPending}>
                It was right
              </button>
            )}
            <button type="button" onClick={() => setAsking(false)}>
              Cancel
            </button>
          </div>
        </form>
      ) : (
        <>
          <p>{run.status === 'diagnosed' ? 'Was this the cause?' : 'Do you know what it was?'}</p>
          <div className="actions">
            {run.status === 'diagnosed' && (
              <button type="button" onClick={() => save.mutate({ correct: true })} disabled={save.isPending}>
                <Icon name="check" /> Yes, it was right
              </button>
            )}
            <button type="button" onClick={() => setAsking(true)} disabled={save.isPending}>
              {run.status === 'diagnosed' ? (
                <>
                  <Icon name="cross" /> No, it was wrong
                </>
              ) : (
                'Record the cause'
              )}
            </button>
          </div>
          <ErrorNote error={save.error} />
        </>
      )}
    </div>
  )
}
