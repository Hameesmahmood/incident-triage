# incident-triage

An on-call app with an agent that investigates incidents. A sample shop sends its logs and traces to
the app; when something breaks, the app opens an incident and an agent searches the logs, reads the
traces and checks recent changes, then names the root cause with the evidence. Every failure is
injected on purpose, so the agent's accuracy is measured against a rule-based baseline.

Work in progress. The plan is in [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md).

## Run it locally

```sh
docker compose up --build          # Postgres and the API on :8000
cd web && npm install && npm run dev   # the web app, proxying /api to :8000
```

Backend tests need Docker (they start Postgres with Testcontainers):

```sh
cd backend && python3.13 -m venv .venv && .venv/bin/pip install -e ".[dev]" && .venv/bin/pytest
```
