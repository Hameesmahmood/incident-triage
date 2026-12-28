import type { Run, Step } from '../types'
import { clock, duration, plural } from '../words'
import { isActive } from '../queries'

const TOOLS: Record<string, string> = {
  list_changes: 'Listed releases and setting changes',
  search_logs: 'Searched the logs',
  find_traces: 'Looked for traces',
  get_trace: 'Read a trace',
  compare_windows: 'Compared before and after',
  submit_diagnosis: 'Gave its diagnosis',
}

/** A time as the agent wrote it. The server reads one without a zone as UTC, where the browser would read it as local. */
const utc = (at: string) => (/(Z|[+-]\d\d:?\d\d)$/i.test(at) ? clock(at) : (/\d\d:\d\d:\d\d/.exec(at)?.[0] ?? at))

/** The words of a tool call that say what it was after. The time range is left to the full input below. */
const asked = (input: Step['input']) =>
  Object.entries(input ?? {})
    .filter(([k, v]) => v !== null && !['start', 'end', 'limit'].includes(k))
    .map(([k, v]) => `${k.replaceAll('_', ' ')} ${k === 'at' ? utc(String(v)) : String(v)}`)
    .join(', ')

/** What the agent did, step by step, each with what it got back. Grows while the run is live. */
export function Steps({ run, steps }: { run: Run; steps: Step[] }) {
  const calls = steps.filter((s) => s.kind === 'tool')
  const took = run.started_at && run.finished_at ? Date.parse(run.finished_at) - Date.parse(run.started_at) : null
  return (
    <section className="steps" aria-labelledby="steps-title">
      <h2 id="steps-title">{isActive(run) ? 'The investigation so far' : 'How it was investigated'}</h2>
      <p className="quiet">
        {isActive(run)
          ? run.status === 'queued'
            ? 'Waiting for the investigator to pick this up. It starts within seconds when one is running.'
            : `${plural(calls.length, 'lookup')} so far`
          : `${plural(calls.filter((s) => s.tool !== 'submit_diagnosis').length, 'lookup')}${took === null ? '' : ` in ${duration(took)}`}`}
      </p>
      <ol aria-live={isActive(run) ? 'polite' : undefined}>
        {steps.map((s) =>
          s.kind === 'note' ? (
            <li key={s.n} className="note">
              {s.output.length > 240 ? (
                <details>
                  <summary>{s.output}</summary>
                </details>
              ) : (
                s.output
              )}
            </li>
          ) : (
            <li key={s.n} className={s.is_error ? 'refused' : undefined}>
              <details>
                <summary>
                  <span>{s.is_error && s.tool === 'submit_diagnosis' ? 'Diagnosis sent back for changes' : (TOOLS[s.tool ?? ''] ?? s.tool)}</span>
                  {s.is_error && s.tool !== 'submit_diagnosis' && <small className="failed">This lookup failed</small>}
                  {s.tool !== 'submit_diagnosis' && asked(s.input) && <small>{asked(s.input)}</small>}
                </summary>
                {/* What it read is other systems' text. It is only ever shown as text. */}
                <pre tabIndex={0}>{s.output}</pre>
              </details>
            </li>
          ),
        )}
        {run.status === 'running' && <li className="working"><i aria-hidden="true" /> Working</li>}
      </ol>
    </section>
  )
}
