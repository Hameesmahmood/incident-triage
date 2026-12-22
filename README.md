# incident-triage

An on-call app with an agent that investigates incidents. A sample shop sends its logs and traces to
the app; when something breaks, the app opens an incident and an agent searches the logs, reads the
traces and checks recent changes, then names the root cause with the evidence. Every failure is
injected on purpose, so the agent's accuracy is measured against a rule-based baseline.

Work in progress. The plan is in [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md).

## Run it locally

```sh
docker compose up -d --build           # the API on :8000 and the sample shop reporting to it
cd web && npm install && npm run dev   # the web app, proxying /api to :8000
```

The demo account is `demo@example.com` with the password `local demo only`. To cause a failure in the
shop, list the ten kinds and start one:

```sh
curl -H "Authorization: Bearer local-control-token" localhost:8100/faults
curl -H "Authorization: Bearer local-control-token" -H "Content-Type: application/json" \
     -d '{"category": "deadlock"}' localhost:8100/faults
curl -H "Authorization: Bearer local-control-token" -X DELETE localhost:8100/faults/active
```

`python3 shop/check_faults.py` runs all ten in turn and checks that their symptoms reach the app, that
the shop recovers, and that nothing in the telemetry names the answer.

Backend tests need Docker (they start Postgres with Testcontainers):

```sh
cd backend && python3.13 -m venv .venv && .venv/bin/pip install -e ".[dev]" && .venv/bin/pytest
```
