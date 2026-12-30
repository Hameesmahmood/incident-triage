# incident-triage

An on-call app with an agent that investigates incidents. A sample shop sends its logs and traces to
the app; when something breaks, the app opens an incident and an agent searches the logs, reads the
traces and checks recent changes, then names the root cause with the evidence. Every failure is
injected on purpose, so the agent's accuracy is measured against a rule-based baseline.

Work in progress. The plan is in [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md).

## Run it locally

```sh
echo "ANTHROPIC_API_KEY=..." > .env     # optional: without it, investigations wait in the queue
docker compose up -d --build           # the API on :8000, the worker, and the sample shop reporting to it
cd web && npm install && npm run dev   # the web app, proxying /api to :8000
```

Open http://localhost:5173 and sign in as `demo@example.com` with the password `local demo only`. In the
**Lab**, pick one of ten failures and break the shop. An incident opens, usually within half a minute,
and its page shows every service's requests around it, the investigation step by step, and the logs and
traces each finding rests on. When you know the cause, say whether the agent was right: **Accuracy** keeps
count, next to how the agent and a set of plain rules did on recorded failures.

Investigations start by hand, because each one costs a few cents. In **Settings** a workspace can turn on
automatic ones, and set the most to spend in a day ($2.00 to start with). Settings also has members,
invite links, tokens for sending telemetry from your own services over OpenTelemetry, alerts to Slack or
a signed webhook ([Standard Webhooks](https://www.standardwebhooks.com)), and an audit log of who changed what.

**Site admin**, at the foot of the side menu, is for whoever runs the site: what the AI cost today, whether the
worker runs, how full the database is, every account and workspace, and a history of what site admins did. It
turns accounts off, makes password reset links, says who may start investigations, pauses a workspace and
deletes either. It shows totals, never what is inside someone else's workspace. The local demo account is a site
admin; elsewhere only a command run against the database makes one. Create the account yourself first, because
addresses aren't verified. The command says when the account was made:

```sh
cd backend && DATABASE_URL=... .venv/bin/python -m triage.site_admin grant someone@example.com   # or revoke, or reset
```

`reset` prints a link to choose a new password, for a site admin who is locked out.

Logs and traces are deleted after 7 days. Incidents, and what an investigation found, are kept.

To add the read-only demo that visitors open without an account, with eleven recorded failures and
their investigations:

```sh
docker compose run --rm seed python -m triage.seed_demo
```

`python3 shop/check_faults.py` runs all ten in turn and checks that their symptoms reach the app, that
the shop recovers, and that nothing in the telemetry names the answer.

When it runs somewhere public, these settings matter. The backend reads them from its environment:

| Setting | What it does |
| --- | --- |
| `APP_URL` | Where people open the app. Links in alerts start with it. |
| `COOKIE_SECURE=0` | Only for plain HTTP on your own machine. It also lets everyone start investigations, connect systems and add alerts; otherwise only the accounts a site admin allows may. |
| `AI_DAILY_CAP_USD` | The most all workspaces together may spend on AI in a day (UTC). |
| `PROXY_HOPS` | How many proxies a request from the web app passes, each adding to `X-Forwarded-For`. The limits on sign-ins and sign-ups count by the address this gives. |
| `DATABASE_LIMIT_MB` | How much the host lets the database hold, so that Site admin can show how full it is. |
| `CRON_SECRET` | Turns on `GET /api/cleanup` for whoever sends it as a bearer token. For hosts without a worker, to call once a day. |
| `RUN_WORKER_IN_API=1` | Runs the detector, the investigator, the alerts and the cleanup inside the API, for hosts that give one process. |

How the agent is measured, and how to run that: [eval/README.md](eval/README.md).

Backend tests need Docker (they start Postgres with Testcontainers):

```sh
cd backend && python3.13 -m venv .venv && .venv/bin/pip install -e ".[dev]" && .venv/bin/pytest
cd web && npm test
```
