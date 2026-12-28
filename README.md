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
**Lab**, pick one of ten failures and break the shop. An incident opens, usually within a minute or two,
and its page shows every service's requests around it, the investigation step by step, and the logs and
traces each finding rests on. When you know the cause, say whether the agent was right: **Accuracy** keeps
count, next to how the agent and a set of plain rules did on recorded failures.

Investigations start by hand, because each one costs a few cents. In **Settings** a workspace can turn on
automatic ones, and set the most to spend in a day ($2.00 to start with). Settings also has members,
invite links, and tokens for sending telemetry from your own services over OpenTelemetry.

`python3 shop/check_faults.py` runs all ten in turn and checks that their symptoms reach the app, that
the shop recovers, and that nothing in the telemetry names the answer.

How the agent is measured, and how to run that: [eval/README.md](eval/README.md).

Backend tests need Docker (they start Postgres with Testcontainers):

```sh
cd backend && python3.13 -m venv .venv && .venv/bin/pip install -e ".[dev]" && .venv/bin/pytest
cd web && npm test
```
