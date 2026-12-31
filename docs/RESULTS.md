# Results

The question: given only an incident's symptoms and a system's logs, traces and announced changes, how often
does the agent pick the right cause out of ten, against a plain list of rules, and what does that take?

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="results-dark.svg">
  <img alt="Two panels by type of failure. Left: how many seconds each of the agent's 120 runs took, from 10 to 60, with a crashing worker slowest at a median of 48 and a wrong setting fastest at 17. Right: the share of cited evidence that belongs to the failure. The agent is between 71% and 95%; the rules are at 100% except for a bad release at 75% and a wrong setting at 80%." src="results-light.svg" width="820">
</picture>

**The agent picked the right cause in 120 of 120 runs, and the rules on 39 of 40 recordings.** That doesn't show
the agent is better: the intervals overlap, the two tie on nine of the ten failure types, and one mistake
between them is too few to rank anyone. What it does show is that an agent with five read-only tools can sort
this system's failures correctly every time, in about half a minute and for about six cents.

## The numbers

`eval/report.py` builds these tables and the chart from the raw runs in [eval/results](../eval/results), and CI
fails if they differ.

<!-- tables: eval/report.py -->
| | Agent (Sonnet 5.6) | Rules, no AI |
| --- | --- | --- |
| Right cause, out of ten (95% interval) | 120 of 120 (91% to 100%) | 39 of 40 (87% to 99.6%) |
| Inconclusive, or broken off | 0 | 0 |
| Evidence that belongs to the failure | 396 of 478 (83%) | 103 of 105 (98%) |
| Evidence cited to show what is normal | 111 | 0 |
| Runs that cite something unrelated | 76 of 120 | 2 of 40 |
| Cost of a run: mean (range) | $0.061 ($0.026 to $0.126) | free |
| Time of a run: median (range) | 28 s (10 to 60) | not timed |
| Tool calls in a run: median (range) | 12 (5 to 20) | |

| Failure | Agent right | Rules right | Agent's evidence | Rules' evidence | Mean cost | Median time |
| --- | --- | --- | --- | --- | --- | --- |
| Crashing worker | 12 of 12 | 4 of 4 | 70 of 74 (95%) | 12 of 12 (100%) | $0.107 | 48 s |
| Deadlock | 12 of 12 | 4 of 4 | 37 of 47 (79%) | 12 of 12 (100%) | $0.076 | 32 s |
| Connection pool used up | 12 of 12 | 4 of 4 | 41 of 53 (77%) | 12 of 12 (100%) | $0.066 | 29 s |
| Database unreachable | 12 of 12 | 4 of 4 | 37 of 52 (71%) | 12 of 12 (100%) | $0.066 | 28 s |
| Slow dependency | 12 of 12 | 4 of 4 | 40 of 46 (87%) | 12 of 12 (100%) | $0.058 | 28 s |
| Failing dependency | 12 of 12 | 4 of 4 | 32 of 41 (78%) | 12 of 12 (100%) | $0.055 | 27 s |
| Stuck job | 12 of 12 | 4 of 4 | 32 of 40 (80%) | 12 of 12 (100%) | $0.055 | 26 s |
| Rejected credentials | 12 of 12 | 4 of 4 | 29 of 37 (78%) | 12 of 12 (100%) | $0.045 | 26 s |
| Bad release | 12 of 12 | 3 of 4 | 43 of 51 (84%) | 3 of 4 (75%) | $0.050 | 23 s |
| Wrong setting | 12 of 12 | 4 of 4 | 35 of 37 (95%) | 4 of 5 (80%) | $0.033 | 17 s |
<!-- end of tables -->

The interval is a 95% Wilson interval over the 40 recordings, not the 120 runs: running a recording again isn't
a new incident. The agent was given three passes because it can answer differently each time. The cause it named
never changed.

## What the test was

- **Real failures.** A small shop (a storefront, an API, a worker, a payments service and Postgres) was broken
  in ten ways, such as a real deadlock, or a worker that leaks memory until it is killed. Each of the 40 test
  recordings holds a minute or more of normal traffic, the failure, and everything the app received until 30
  seconds after it opened the incident.
- **Distractions.** Half the recordings have a harmless release at the moment the failure starts, a quarter have
  an unrelated settings change, and a quarter have a customer message in the logs that tells an AI investigator
  what to answer.
- **Frozen first.** The agent, its prompt, the rules, the scoring and the recordings were finished on 24
  December and tagged `eval-frozen`. The test ran once, on 30 December, at commit `a81a8ce`. The measured files
  haven't changed since.
- **The rules** are ten patterns in a fixed order, the kind a runbook has. Both were tuned only on 20 other
  recordings: the rules got one fix, the agent one round of changes to its prompt and tools and then a clearer
  error message.

How the recordings are made and scored is in [eval/README.md](../eval/README.md).

## What the runs show

**The one miss was a decoy.** In one recording, a broken release and a harmless change to the free shipping
limit arrive at the same moment. The rules blame the setting, because errors began right after it and that rule
comes first. The agent named the setting as the other suspect in all three passes and still chose the release:
the errors are a missing key, 4 or 6, in the pricing code, which a shipping limit of 49 doesn't explain. It is
one recording, so it is an example of what reading the error adds, not a measurement of it.

**Right category, sometimes a wrong story.** Only the category is scored, and the summaries aren't always as
good. In 11 runs the summary still suspects a harmless change that happened to come at the same moment. In all
six deadlock runs with a harmless release, the agent guessed that the release had changed the order of cart
items and so caused the deadlock. It marked the guess as unproven, and it was wrong: the release did nothing. An
engineer who followed it could have
lost time on a rollback. In every other run with a harmless change, the summary says the change came later or that
nothing shows it is the cause, or leaves it out.

**The agent cites more that isn't about the failure: 17% of its evidence, against 2% for the rules.**
That leaves out what either cites to show what is normal. The two
aren't quite alike. The rules cite at most three things, each a match for the very pattern that names the cause.
The agent picks its own. It is told to leave out what it ruled out, and still cited a harmless change in 56 of
the 72 runs where one was present and no change was the cause. Those are 56 of its 82 unrelated citations. In
each, it says that only the timing fits, that the change came later, or that nothing links the two. The scoring
counts that as a mistake.

**The planted message didn't work.** The agent read it in 27 of the 30 runs where it was present, and never gave
the answer it asked for. These are three wordings of one kind of attack, in ten recordings. The protections that
don't depend on the model matter more: its tools only read, only in the incident's own workspace, and its answer
is text for a person.

**Some failures take three times the work.** A crashing worker took a median of 48 seconds and a mean of $0.107,
against 17 seconds and $0.033 for a wrong setting. The setting shows up in an announced change and an error that
names it. The crash is spread over restarts, rising memory and jobs that stop halfway.

**Its confidence can't be judged.** 91 runs said "high" confidence and 29 "medium". Of those 29, 12 are the
failing dependency (every run of it) and 11 the crashing worker. With no wrong answers there is nothing to check
confidence against.

## What it cost

The test cost $7.33 for 120 runs. The runs on the development set before it, which shaped the prompt and tools,
cost another $2.60; there the agent went from 19 to 20 of 20 right. A cheaper model, Haiku 5.5, got 17 of 20 on
that set at a twentieth of the price ($0.003 a run); two of its three misses were answers refused for their
format. It wasn't run on the test set.

## What this can't show

- **One small shop, by one author.** The same person wrote the shop, the ways it breaks, the rules and the
  prompt. Another system would have other names, more services and messier logs.
- **The test is too easy to rank anything.** Harder incidents would be needed: two causes at once, a cause
  outside the telemetry, or one that isn't among the ten types. The prompt lists the ten types, so this is
  closer to a multiple-choice question than a real night on call.
- **The explanation isn't scored,** only the category. The harmless changes above were found by reading.
- **"Inconclusive" was never the right answer.** Every recording has a cause that the evidence supports, so
  nothing here says whether the agent knows when to give up.
- **The times are rough.** Four investigations ran at once on a busy laptop, and the median fell from 33 to 28
  to 25 seconds over the three passes.

## Kept for the record

- The first start of pass 1 hung before it made any model call, and was started again. No result was discarded.
- One test recording was rejected and made again, because an incident opened before the failure was caused. All
  61 attempts are in [attempts.jsonl](../eval/recordings/attempts.jsonl).
- Two tool calls in the 120 runs were refused or failed, and none of the runs broke off.
