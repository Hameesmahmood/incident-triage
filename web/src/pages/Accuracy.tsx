import { useQuery } from '@tanstack/react-query'
import { api } from '../api'
import { ErrorNote, Loading } from '../components/ui'
import { useHere } from '../queries'
import type { Accuracy as Data, Score, Tally } from '../types'
import { CATEGORIES, day, duration, finding, money, plural } from '../words'

const percent = (share: number) => `${Math.round(share * 100)}%`

export default function Accuracy() {
  const { ws } = useHere()
  const accuracy = useQuery({ queryKey: ['accuracy', ws.id], queryFn: () => api<Data>(`/workspaces/${ws.id}/accuracy`) })
  if (accuracy.isPending) return <Loading label="Loading accuracy" rows={8} />
  if (!accuracy.data) return <ErrorNote error={accuracy.error} retry={() => void accuracy.refetch()} />
  const { suite, team } = accuracy.data
  const cited = ({ evidence: e }: Score) => `${e.tied} of ${e.tied + e.unrelated}`
  return (
    <>
      <title>Accuracy</title>
      <h1>Accuracy</h1>
      <p className="lead">
        The AI investigator and a set of plain rules were given the same recorded failures of the sample shop, {plural(suite.recordings, 'recording')}
        {suite.passes > 1 && `, ${suite.passes} times over`}. {finding(suite)}
      </p>
      {suite.set === 'dev' && (
        <p className="scope">
          These are practice recordings. They were used to improve the investigator, so they flatter it. The final test, on recordings it has never seen, hasn’t been run yet.
        </p>
      )}
      <section className="overall" aria-labelledby="overall-title">
        <h2 id="overall-title">Right cause found</h2>
        <Range name="AI investigator" score={suite.agent} />
        <Range name="Plain rules" score={suite.rules} />
        <div className="range axis" aria-hidden="true">
          <span />
          <div>
            {[0, 25, 50, 75, 100].map((n) => (
              <span key={n} style={{ left: `${n}%` }}>
                {n}%
              </span>
            ))}
          </div>
          <span />
        </div>
        <p className="quiet">The bar is the 95% interval: where the true share probably lies, given so few recordings.</p>
      </section>
      <section aria-labelledby="kinds-title">
        <h2 id="kinds-title">By type of failure</h2>
        <table className="kinds">
          <thead>
            <tr>
              <th>What was broken</th>
              <th>AI investigator</th>
              <th>Plain rules</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(CATEGORIES).map(([id, c]) => (
              <tr key={id}>
                <td>{c.name}</td>
                <td>
                  <Pips of={suite.agent.by_category[id]} />
                </td>
                <td>
                  <Pips of={suite.rules.by_category[id]} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <dl className="facts">
          <div>
            <dt>Cost of an investigation</dt>
            <dd>{money(suite.agent.cost_usd)} on average. The rules are free.</dd>
          </div>
          <div>
            <dt>Time it takes</dt>
            <dd>{duration(suite.agent.seconds * 1000)} for the middle one</dd>
          </div>
          <div>
            <dt>Evidence that belonged to the failure</dt>
            <dd>
              {cited(suite.agent)} citations, not counting {suite.agent.evidence.contrast} that show what was normal before. The rules: {cited(suite.rules)}.
            </dd>
          </div>
          <div>
            <dt>Ended without an answer</dt>
            <dd>
              {suite.agent.inconclusive} of {suite.agent.runs}, counted as wrong
            </dd>
          </div>
        </dl>
        <p className="quiet">
          Measured on {day(suite.measured_at)} with {suite.agent.model}, code version {suite.commit}.
        </p>
      </section>
      <section aria-labelledby="team-title">
        <h2 id="team-title">In this workspace</h2>
        {team.judged ? (
          <>
            <p>
              {ws.is_demo
                ? `The sample shop was broken on purpose, so the right answers are known. The investigator got ${team.right} of ${team.judged}.`
                : `Your team checked ${team.judged} of ${plural(team.finished, 'finished investigation')} and found ${team.right} right.`}
              {team.cost_usd !== null && ` They cost ${money(team.cost_usd)} each on average.`}
            </p>
            <table className="kinds">
              <thead>
                <tr>
                  <th>What it really was</th>
                  <th>AI investigator</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(CATEGORIES)
                  .filter(([id]) => team.by_category[id])
                  .map(([id, c]) => (
                    <tr key={id}>
                      <td>{c.name}</td>
                      <td>
                        <Pips of={team.by_category[id]} />
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </>
        ) : (
          <p>
            {team.finished
              ? `Nobody has checked the ${plural(team.finished, 'finished investigation')} here yet. Open an incident and say whether the diagnosis was right.`
              : 'Nothing has been investigated here yet. Once it has, say on the incident whether the diagnosis was right, and the count appears here.'}
          </p>
        )}
      </section>
    </>
  )
}

function Range({ name, score }: { name: string; score: Score }) {
  const share = score.right / score.runs
  return (
    <div className="range" title={`${name}: ${percent(share)}, 95% interval ${percent(score.low)} to ${percent(score.high)}`}>
      <span>{name}</span>
      <div>
        <i style={{ left: `${score.low * 100}%`, right: `${(1 - score.high) * 100}%` }} />
        <b style={{ left: `${share * 100}%` }} />
      </div>
      <span>
        <strong>
          {score.right} of {score.runs}
        </strong>
        <small>
          {percent(score.low)} to {percent(score.high)}
        </small>
      </span>
    </div>
  )
}

/** One dot per run, because "2 of 2" is all a 100% would mean here. */
function Pips({ of }: { of: Tally | undefined }) {
  if (!of) return <span className="quiet">Not measured</span>
  const [right, total] = of
  return (
    <span className="pips">
      {total <= 16 && (
        <svg viewBox={`0 0 ${total * 14} 12`} width={total * 14} height="12" aria-hidden="true">
          {Array.from({ length: total }, (_, i) => (
            <circle key={i} cx={i * 14 + 6} cy="6" r="4.25" className={i < right ? 'on' : ''} />
          ))}
        </svg>
      )}
      {right} of {total}
    </span>
  )
}
