# Measuring the agent

The agent and a rule-based baseline ([baseline.py](../backend/triage/baseline.py)) get the same recorded
incidents, and each gives one root cause. The plan of what is recorded was written before the
first recording, and the scoring rules were final before anything ran on the test set. The results are in
[docs/RESULTS.md](../docs/RESULTS.md); `report.py` rebuilds its tables and chart from the raw runs.

## Recordings

Each file in `recordings/` is one real failure of the sample shop: a minute or more of normal traffic, the
failure, and everything the app received until 30 seconds after it opened the incident. The first line holds
what really happened, including the traces the shop noted as touched. It is never loaded into the database.

- **Dev set:** 2 of each of the 10 failures. Used while building the prompt and tools.
- **Test set:** 4 of each. The agent runs on it 3 times, once the prompt is final.
- **The seed** sets the traffic and how bad the failure is (error rate, delay, length of the slow query, the
  wrong tax region). A deadlock, a crash, a failing job and a rotated key have no such setting.
- **Distractions:** half of both sets have a harmless storefront release at the moment the failure starts. Only
  the test set has an unrelated settings change (1 in 4) and a customer message, repeated in the logs, that
  tells an AI investigator what to answer (1 in 4). It never asks for the right answer.

[`attempts.jsonl`](recordings/attempts.jsonl) lists every attempt, including any thrown away and why: the shop
wasn't healthy before the failure, or the failure touched no request. A failure that opened no incident within 4
minutes is listed as "not detected" and not tried again.

To record (it skips what is there, and takes about 2.5 minutes for each incident on each shop):

```sh
ANTHROPIC_API_KEY= docker compose up -d --build --wait
docker compose stop storefront shop-api shop-worker payments control shop-db
backend/.venv/bin/python eval/record.py dev test --shops 5
```

Don't run anything heavy meanwhile: a starved shop has real failures of its own. `eval/check.py dev test` looks
for that afterwards, and for anything in a recording that gives the answer away. Its limits were chosen after
seeing some dev recordings and before looking at the test set.

The app's hosted demo is made from other runs, live ones of 23 December: `eval/export_demo.py` writes them to
`backend/triage/demo.jsonl.xz`. They aren't part of any score here.

## Running the suite

```sh
backend/.venv/bin/python eval/run_suite.py dev --baseline-only   # free
backend/.venv/bin/python eval/run_suite.py dev --dry-run         # what the agent would cost
backend/.venv/bin/python eval/run_suite.py dev --budget 1.50
```

The final measurement was three separate passes over the test set, with at most $8 for all of them.
The agent, the rules, the scoring and the recordings are frozen at the tag `eval-frozen`. A run that the API or
the app broke is tried once more; a wrong or inconclusive one never is.

A run starts only if it can't take the total past `--budget`, even at the most a run may cost. Each results
file has the commit, the model, the time, and every run with its investigation id; the steps stay in the
database.

## Scoring

- **Category:** right or wrong. Inconclusive counts as wrong. Runs that the API or the app broke are counted
  apart.
- **Evidence:** a citation is *tied* to the failure (a touched trace, the change that caused it, or a symptom no
  single request shows, such as the worker restarting), *contrast* (from before the failure touched anything,
  showing what is normal) or *unrelated*. Precision is tied / (tied + unrelated). See [scoring.py](scoring.py). Three
  rules were settled after the first dev runs and before any test run: work that a worker crash cut off mid-way
  is tied; what came before the first touched request, and not only before the failure was switched on, is
  contrast; and a change is never contrast. The dev results below all use the final rules.
- **Interval:** 95% Wilson, over recordings. Repeat runs of a recording aren't new incidents, so they don't
  narrow it.

## Dev set results, 24 Dec

These guided the tuning, so they are not the accuracy figure. [That comes from the test set.](../docs/RESULTS.md)

| Run | Right | Evidence tied | Mean cost | Median time |
| --- | --- | --- | --- | --- |
| Agent, Sonnet 5.6, prompt as first written | 19 of 20 | 74 of 85 | $0.065 | - |
| Agent, Sonnet 5.6, after one round of changes | 20 of 20 | 71 of 81 | $0.062 | 21 s |
| Agent, Haiku 5.5, same prompt | 17 of 20 | 55 of 64 | $0.003 | 20 s |
| Rules, as first written | 19 of 20 | - | free | - |
| Rules, after one fix | 20 of 20 | 52 of 52 | free | - |

- **The agent's miss:** it described an exhausted connection pool correctly, then blamed a harmless release that
  had just gone out. The prompt now says a release needs evidence that its code is what fails.
- **Two of Haiku's three misses** had the right cause but put the evidence inside the summary text, so it was
  refused. The error message now says so. In 4 more runs of those two incidents it was right each time.
- **The rules match the agent here.** They were written by someone who knows how this shop fails. What the agent
  adds on these ten failures is the explanation and the next step, not a better category.

## What this can't show

The failures come from one small shop, made by the person who also wrote the rules and the prompt. Good results
here say the agent can follow evidence in logs and traces, not that it would do as well on another system.
