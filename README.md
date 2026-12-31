# incident-triage

An on-call app with an AI agent that investigates incidents. Services send it their logs and traces. When
something breaks, the app opens an incident from the symptoms alone; the agent searches the logs, reads traces
and recent changes, and names the root cause with the records it rests on. A sample shop that can be broken in
ten real ways comes with it, so the agent's accuracy is measured, next to plain rules.

[![CI](https://github.com/Hameesmahmood/incident-triage/actions/workflows/ci.yml/badge.svg)](https://github.com/Hameesmahmood/incident-triage/actions/workflows/ci.yml)

**[Open the live demo](https://incident-triage-opal.vercel.app)** and choose "Open the demo": no account needed.
It is read-only, with eleven recorded failures and what an earlier version of the agent made of each: it
diagnosed ten and left one open.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/incident-dark.png">
  <img alt="An incident in the demo, shop-api keeps raising exceptions. A strip for each of four services shows the requests around the incident, with failures in red, when the failures began, when the incident opened, and the evidence the agent cited. Below is its finding: transactions are blocking each other, a deadlock, with high confidence." src="docs/incident-light.png" width="820">
</picture>

**On 40 recorded failures it hadn't been tuned on, the agent (Claude Sonnet 5.6) picked the right cause, out of
ten, in 120 of 120 runs, in a median of 28 seconds and for 6 cents a run.** Ten plain rules got 39 of the 40,
for free. So on failures as clear as these the agent isn't shown to be better. Its explanations are weaker than
its answers: in 11 runs it still suspected a harmless release or setting. [Every result, how it was measured,
and what it can't show](docs/RESULTS.md).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/results-dark.svg">
  <img alt="Two panels by type of failure. Left: how many seconds each of the agent's 120 runs took, from 10 to 60, with a crashing worker slowest at a median of 48 and a wrong setting fastest at 17. Right: the share of cited evidence that belongs to the failure. The agent is between 71% and 95%; the rules are at 100% except for a bad release at 75% and a wrong setting at 80%." src="docs/results-light.svg" width="820">
</picture>

## The problem

When a service breaks at night, whoever is on call first has to find out what broke: search the logs, open a few
traces, check what was released. An agent can do that reading, but its answer is only useful if a tired person
can check it quickly and knows how often it is wrong. So here every finding links to the log line, trace or
change it rests on, and the accuracy page shows the rules next to the agent, also where the rules do as well.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture-dark.svg">
  <img alt="The sample shop sends logs and traces to the API, which stores them in Postgres. Three parts of the worker use Postgres: the detector opens incidents, the investigator asks Claude for the next step and reads through read-only tools, and the notifier sends due alerts to Slack or a webhook. The web app talks to the API." src="docs/architecture-light.svg" width="820">
</picture>

The hosted demo is the web app, the API and Postgres only. The worker, the shop and the Anthropic key run
locally, so nothing there detects, investigates or spends money.

## What it does

- **Opens incidents** from failing or slow requests, repeated exceptions and late jobs. It says what is wrong
  and never why, so it can't hand the agent the answer.
- **Investigates** with five read-only tools: search logs, find traces, read a trace, list changes, compare two
  time windows. You can follow the steps as they happen.
- **Shows its work:** the cause, how sure the agent is, what to do next, and each piece of evidence as a link to
  the real record. People mark the answer right or wrong.
- **The Lab** breaks the shop on purpose: a deadlock, a used-up connection pool, a leaking worker, a bad release
  and six more. The shop really breaks; none of the log lines are staged.
- **Teams:** workspaces with four roles, invites, comments, assignment, an audit log, a daily AI limit, and
  alerts to Slack or a signed webhook.
- **Site admin** for whoever runs it: accounts, workspaces, spending and database size.

## Run it locally

You need Docker and Node 24, and Python 3.13 for the checks and the backend tests.

```sh
echo "ANTHROPIC_API_KEY=..." > .env     # optional: without it, investigations wait in the queue
docker compose up -d --build           # the API on :8000, the worker, and the sample shop reporting to it
cd web && npm install && npm run dev   # the web app, passing /api on to :8000
```

Open http://localhost:5173 and sign in as `demo@example.com` with the password `local demo only`. In the
**Lab**, pick a failure and break the shop. An incident opens, usually within half a minute. Investigations
start by hand, because each costs a few cents; **Settings** can turn on automatic ones, and sets the most to
spend in a day ($2.00 to start with). Your own services can report to it over OpenTelemetry, with a token from
Settings.

```sh
docker compose run --rm seed python -m triage.seed_demo   # adds the read-only demo that visitors see
python3.13 shop/check_faults.py                           # breaks the shop in all ten ways and checks what arrives

cd backend && python3.13 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest                                          # needs Docker
.venv/bin/python ../eval/report.py --check                # rebuilds the published figures from the raw runs
cd ../web && npm test
```

CI runs all the tests, breaks the shop in all ten ways, and checks the published figures. None of it needs a
key. Running the measurement again does: [eval/README.md](eval/README.md).

## Design decisions

- **The agent can only cite what it was shown.** Every log line, span and change a tool returns gets a short
  name, and a diagnosis that cites any other name is refused. So a citation always points to a real record,
  though it can still be the wrong one.
- **The telemetry is treated as hostile.** Logs hold text from strangers. The agent's tools run in read-only
  transactions, see only the incident's workspace and time, and the result is text for a person. In the test, a
  planted message told the agent what to answer; it read it in 27 runs and followed it in none.
- **Hard limits, kept by the code and not the prompt:** 20 tool calls, 3 minutes and $0.50 a run, plus a daily
  limit for each workspace and, if you set one, for the whole site.
- **Its own loop on Anthropic's SDK, no agent framework.** The limits, the refusals and the recorded steps are
  the product here, so they shouldn't be hidden in a library.
- **Postgres does everything:** telemetry, the queue (`FOR UPDATE SKIP LOCKED`), alerts and the limits on
  sign-ins. One thing to run and back up, at the price of not scaling to a large company's logs.
- **Live updates by polling once a second.** It works through any proxy, and the steps are tool calls, not
  streamed words, so nothing is lost.
- **Measured on recordings.** Each failure was recorded once, and the agent and the rules see the same data at
  the same moment. The recordings, the prompt and the scoring were frozen before the test.

## Putting it somewhere public

Sign-up is open, but a new account can't start investigations, connect systems or add alerts until a site admin
allows it. Only a command run against the database makes a site admin. Create the account in the app first:
addresses aren't verified, so the command shows when the account was made and asks whether that was you.

```sh
cd backend && DATABASE_URL=... .venv/bin/python -m triage.site_admin grant someone@example.com   # or revoke, or reset
```

`reset` prints a link to choose a new password, for a site admin who is locked out; set `APP_URL` for it too.
Logs, traces and changes are deleted after 7 days; incidents, and what an investigation found, are kept.

| Setting | What it does |
| --- | --- |
| `APP_URL` | Where people open the app. Links in alerts start with it. |
| `COOKIE_SECURE=0` | Only for plain HTTP on your own machine. It also lets everyone start investigations, connect systems and add alerts; otherwise only the accounts a site admin allows may. |
| `AI_DAILY_CAP_USD` | The most all workspaces together may spend on AI in a day (UTC). |
| `PROXY_HOPS` | How many proxies a request from the web app passes, each adding to `X-Forwarded-For`. The limits on sign-ins and sign-ups count by the address this gives. |
| `DATABASE_LIMIT_MB` | How much the host lets the database hold, so that Site admin can show how full it is. |
| `CRON_SECRET` | Turns on `GET /api/cleanup` for whoever sends it as a bearer token. For hosts without a worker, to call once a day. |
| `RUN_WORKER_IN_API=1` | Runs the detector, the investigator, the alerts and the cleanup inside the API, for hosts that give one process. |

## Limits

- **One small shop, made by the author of the rules and the prompt.** The results say the agent can follow
  evidence in this system, not that it would do as well in yours.
- **Only the category is scored, not the explanation.** Reading the runs showed some wrong guesses about the
  trigger.
- **Ten types of failure, and the prompt lists them.** Two causes at once, or a cause that leaves no trace in
  the telemetry, were never tested, and neither was knowing when to give up.
- **Two unrelated failures at the same time become one incident.**
- **Email addresses aren't verified,** and the app sends no email. Invites and reset links are passed on by
  hand.
- **Not built:** single sign-on, metrics (it reads logs and traces only), and acting on a diagnosis. It suggests
  a fix and leaves it to you.

## Layout

```
backend/    the API, the worker, the agent and the rules (Python, FastAPI, psycopg), with their tests
web/        the web app (React, TypeScript, Vite), with its tests
shop/       the sample shop and the ten ways to break it
eval/       60 recordings, the scoring, every run's raw results, and the scripts that made them
docs/       results, the implementation plan, the pictures
```

## License

MIT
