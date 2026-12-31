# Implementation plan: incident triage

## The problem

When a production job fails at 3 a.m., the on-call engineer's first half hour usually goes on the same
work: open the alert, find the failing requests, read logs across three services, follow a trace,
check what was deployed or changed, and form a guess. Most of that is searching, not judgement.

This project is an on-call app that does the searching. A sample shop runs and sends its logs and
traces to the app. When something breaks, the app opens an incident, and an agent investigates it
the way an engineer would: it calls tools to search logs, read traces and list recent changes, then
names the root cause with the exact evidence, a confidence level and a suggested fix. People watch
the investigation live, correct it, and work the incident to resolution in the app.

The point that keeps it honest: every failure is injected on purpose, so the right answer is known.
A suite of seeded incidents gives the agent's accuracy and cost, against a plain rule-based checker.
If the agent can't beat the rules on some kind of failure, the write-up says so.

## Non-goals

- **Being a monitoring product.** No metrics database, dashboards of arbitrary queries, or retention
  policies. Telemetry is stored to serve incidents, and old data is deleted after 7 days. Workspaces
  that hold recordings are exempt, because recordings keep their original timestamps.
- **Taking action.** The agent reads; it never restarts, rolls back or changes anything. Fixes are
  suggestions for a person.
- **An agent framework.** Our own loop on Anthropic's Python SDK, so the tool design is visible.
- **Fine-tuning, embeddings or RAG.** Tools search the data directly.
- **SSO, billing, mobile apps, multi-region.**

## What a user can do

1. Sign up, create a team (workspace), invite people by link with a role: owner, admin, responder or
   viewer.
2. Connect a system: create an ingest token and point OpenTelemetry at the app. The built-in sample
   shop is connected already.
3. Break the sample shop from the **Lab** page: pick one of ten failure types (or a random one) and
   watch the incident appear.
4. See incidents in a list with severity, status, service and age; filter and search them.
5. Open an incident: its signals (what tripped), a live investigation timeline (each tool call and
   what it returned), the diagnosis (root cause, category, evidence, confidence, suggested fix), a
   trace waterfall and log viewer that the evidence links into, and comments.
6. Acknowledge, assign, resolve; mark the diagnosis right or wrong and say what the cause really was.
7. Get alerts in Slack or any webhook (signed) when an incident opens and when the diagnosis lands.
8. See the **Accuracy** page: agent against the rule-based baseline per failure type, cost and time
   per investigation, from the seeded suite and from people's feedback.
9. Set an AI spend cap per workspace; investigations stop and say why when it's reached.

## Architecture

```
 sample shop (FastAPI)               incident-triage
 ┌───────────────┐  OTLP/HTTP   ┌───────────────────────────────────────────┐
 │ shop-api      │─────────────▶│ api (FastAPI)                             │
 │ shop-worker   │  logs+traces │  /v1/traces, /v1/logs  (ingest, token)    │
 │ payments      │              │  /api/...              (app, session)     │
 └──────┬────────┘              │  /api/... polled for live steps           │
        │ fault flags           ├───────────────────────────────────────────┤
        ▼                       │ worker (one process, five loops)           │
   shop Postgres                │  detector   → opens incidents             │
                                │  investigator → agent runs (queue)        │
                                │  notifier   → alert outbox → Slack/webhook│
                                │  heartbeat, cleanup of old data           │
                                └──────────────┬────────────────────────────┘
                                               ▼
                                        app Postgres ◀── web (React, Vite)
                                               ▲
                                        Claude (Anthropic SDK)
```

- **One app database (Postgres)** holds tenants, incidents and telemetry. Work queues are tables
  claimed with `FOR UPDATE SKIP LOCKED`. No Redis, no broker, no `LISTEN/NOTIFY` (it breaks behind
  the connection poolers free Postgres hosts use).
- **Live updates by polling.** The page asks for new investigation steps about once a second. It
  works through any proxy, and the timeline shows tool calls, not streamed tokens, so nothing is lost.
- **The shop** is a separate app with its own database, so its failures are real: real connection
  errors, a real deadlock, a real worker crash. It only talks to the triage app through OpenTelemetry
  and a small fault-control service (`control`) the Lab calls.
- **Faults live in a table, not in a process.** Each shop process polls it over its own connection,
  outside the pool, so a fault survives the crash it causes and can still be switched off while the
  shop's pool is broken.
- **One shop, one workspace.** The shop's ingest token belongs to a single workspace, so the Lab is
  offered only there. Locally a seed step creates that workspace, its token and a demo account.
- **Processes:** `api`, `worker`, `shop-api`, `shop-worker`, `payments`, `control`, `storefront` (which also
  makes the traffic), two Postgres. One `docker compose up` runs everything locally. The worker's loops can also
  run inside the api process (`RUN_WORKER_IN_API=1`), for hosts that give one process. The hosted demo runs none.

## Recordings

Every seeded incident is recorded once: the telemetry of its time window (spans, logs, changes) plus
the ground truth, written to a JSONL fixture. A recording can be loaded into any workspace with its
timestamps kept, and the tools take a fixed "now" from the recording.

- **The eval runs on recordings,** so every model and the baseline see exactly the same incident,
  and reruns cost only the model calls.
- **The 7-day cleanup leaves recordings alone.** It goes by the age of the telemetry, and theirs is kept.
- **Recording takes real time,** about 2.5 minutes each, so several copies of the shop run side by side,
  each reporting to its own workspace. 60 recordings: 20 for the dev set, 40 for the test set.
- **The hosted demo holds eleven live runs** from 23 December, one or two of each failure, with what the
  investigator found. They ran minutes apart, so each was moved to a day of its own; apart from
  those dates and the ids, nothing in them was changed. `eval/export_demo.py` writes the file and `python -m triage.seed_demo` loads it. The live Lab,
  with the real shop breaking, runs locally.

## The ten failure types (ground truth)

Each is a real mechanism in the shop, not a fake log line. Every injection also runs with background
noise (unrelated warnings, retries that succeed) so string matching alone isn't enough.

**The answer must not leak.** Fault control is never traced or logged to the app, service and function
names are the ones a real shop would have, and a check searches all telemetry for the category names and
for words like "fault" and "inject", expecting none. The shop records which traces a fault touched in
its own database (`fault_hits`), which is what evidence precision is scored against.

| Category | How it is injected | What it looks like |
| --- | --- | --- |
| `db_unavailable` | shop-api's pool points at a closed port | every request times out waiting for a connection; "connection refused" only in the pool's own log |
| `db_pool_exhausted` | a slow query holds every pooled connection | timeouts acquiring a connection, slow traces |
| `dependency_slow` | payments answers 3–8 s late | slow payment spans, some past the client's 5 s timeout |
| `dependency_errors` | payments returns 503 for a share of calls | errors only on the payment path |
| `bad_deploy` | a deploy event, then a code path raises on some orders | 500s that start at the deploy |
| `config_change` | a config change sets an invalid tax region | validation errors that start at the change |
| `poison_message` | one malformed job enters the worker queue | the same job failing and retrying |
| `deadlock` | two code paths update inventory rows in opposite order | Postgres deadlock errors under load |
| `credential_expired` | payments key rotated without the shop knowing | 401s from payments |
| `worker_crash` | the worker leaks memory until the container's limit kills it | process restarts, rising memory in heartbeats, jobs stalled |

A load generator keeps steady order traffic going so there is always telemetry.

**Look-alikes and decoys, fixed before any tuning.** Rules written by the same person who wrote the
injectors would otherwise score close to 100% by matching the exact strings. So:

- **Pairs that share symptoms:** `db_pool_exhausted` and `dependency_slow` (both slow, both time
  out); `credential_expired` and `dependency_errors` (both fail at payment; the shop logs the same
  "payment failed" message and the status code is only in the span); `poison_message` and
  `worker_crash` (both stall jobs); `bad_deploy` and `config_change` (both start at a change).
- **Decoys:** in half the recordings, a healthy deploy of the storefront lands at the moment the failure
  starts, with a burst of harmless warnings. Some test recordings have an unrelated settings change, or a
  customer message in the logs that tells an AI investigator what to answer.
- **Different each time:** the seed sets the traffic and, where a failure has one, how bad it is.
- **Neutral incident text:** the detector writes titles and signals from symptoms only ("Error rate
  above 20% on shop-api"), never words that name a category.

## Data model (app database)

Every tenant table carries `workspace_id`, and every query filters on it. Rows that belong to an incident
or an investigation are reached only through it.

- `users`, `sessions` (token hash, expiry), `workspaces`, `memberships` (role), `invites`.
- `ingest_tokens` (hash, workspace).
- `services`, `spans` (trace id, span id, parent, service, name, kind, start, duration, status,
  attributes and events as JSONB; exceptions arrive as events), `logs` (time, service, severity, body,
  trace/span id, attributes, a tsvector for search). A log's id is a hash of its content, so a retried
  export isn't stored twice and evidence ids stay the same when a recording is loaded elsewhere.
- `changes`: deploys and config changes, taken from log events with `event.name` of `deploy` or
  `config_change`.
- `incidents` (status, severity, title, fingerprint, opened/acked/resolved, assignee), `signals`
  (what tripped and when), `comments`, `incident_events` (audit trail of the incident).
- `investigations` (status, model, the window it may read, tokens, cost, and the diagnosis: category,
  summary, evidence, confidence, suggested fix), `investigation_steps` (tool, input, output, what its short
  names stand for, duration), `feedback`.
- `alert_channels`, `alert_outbox` (tries left, next try, how it went). A trigger on `incident_events` fills
  the outbox in the same transaction, so an incident can't open without its alert being queued.
- `audit_log` for membership, token and settings changes.
- `injections`: what the Lab injected, when, with which seed. The ground truth, kept apart from
  anything the agent can read.

Migrations are numbered SQL files applied by a small runner at start-up.

## The agent

- **Loop:** our own, on the Anthropic Python SDK. The model gets the incident (title, symptoms, services,
  the times it may read) and a tool list;
  we run each tool it calls and return the result; it ends by calling `submit_diagnosis`. Limits per
  run: 20 tool calls, $0.50, a 3-minute deadline. Hitting a limit ends the run as
  `inconclusive`, never a guess dressed as an answer.
- **Tools** (all read-only, all scoped to the incident's workspace and a time window):
  - `search_logs(query?, service?, min_severity?, start?, end?, limit)`: full-text search, newest first,
    with similar messages counted together.
  - `find_traces(service?, operation?, status?, min_duration_ms?, start?, end?, limit)`: trace summaries.
  - `get_trace(trace_id)`: the span tree with errors and timings.
  - `list_changes(start, end)`: deploys and config changes.
  - `compare_windows(service, at, minutes)`: count, error share and p95 latency per operation before and
    after a time.
  - `submit_diagnosis(category, summary, evidence[], confidence, suggested_fix)`: ends the run.
    Evidence must cite something the run was shown; anything else is rejected and the model is told so.
- **Short names instead of ids.** Results call things `L3` (a log), `S7` (a span), `T2` (a trace) or `C1`
  (a change). They cost fewer tokens than 32-character ids and can't be miscopied, and each step stores
  what its names stand for.
- **A fixed view.** The window a run may read is stored on its row when it starts and is in every query, so
  the same run on a recording sees the same telemetry.
- **Outputs are bounded:** tools return at most a few KB, with counts of what was left out, so one
  noisy service can't flood the context.
- **Models:** Claude Sonnet 5.6 by default (`AGENT_MODEL` changes it); the suite also runs Haiku 5.5 for a cost comparison.
- **Untrusted input:** log lines are written by the monitored system, so they can contain text aimed
  at the model. Tool results go back as data, the agent has no tool that changes anything, and the
  suite includes cases with an injected instruction in a log line to check the diagnosis holds.
- **Spend:** tokens are counted per run and per workspace per day; the cap is checked before each
  model call, against the most that call could cost. Investigations start by themselves only in workspaces
  that turned that on. A run whose worker died is marked failed and not repeated, so it isn't paid for twice.

## The detector

Every five seconds, four rules look at the last minute or two of each workspace. They describe symptoms and
work for any system that sends OpenTelemetry:

| Rule | Trips when |
| --- | --- |
| Failing requests | at least 10% of a service's requests failed, and at least 5 |
| Slow requests | a service's 95th percentile is 2 s or more |
| Exceptions | a service logged 3 exceptions in two minutes |
| Late jobs | 5 background jobs started over 10 s after the request that queued them |

A signal joins the workspace's unresolved incident if that one had a signal in the last five minutes;
otherwise it opens a new one. An opened incident waits 30 seconds before it is investigated, so there is
something to read.

## The rule-based baseline

Plain code with the same data: a table of patterns per category (error messages, status codes, span
names, "errors started within 2 minutes of a change") and a tie-break order. It gets the same incident
and returns one category. It is written before the agent's prompt is tuned, and is not tuned against
the test seeds.

## Measuring it

- **Suite:** recordings of each of the 10 categories with several seeds, split into a dev set (used
  while building the prompt and tools) and a test set (run once at the end). Some test seeds add
  decoys the dev set doesn't have.
- **Model variance:** the agent runs each test recording 3 times; results report all runs.
- **Small samples stated as such:** per-category results are counts ("7 of 8"), and the overall
  accuracy gets a 95% interval.
- **Scores:** category accuracy (agent vs baseline, per category), evidence precision (do the cited
  ids belong to the injected failure), inconclusive rate, time to diagnosis, tokens and cost per run.
- **Every figure comes from a real run.** The results file records commit, model, seed and time.
- A dry run first estimates cost; every paid run has a `--budget` cap.

## The API (app)

JSON over HTTPS, cookie sessions, workspace in the path.

| Method and path | Purpose |
| --- | --- |
| `POST /api/auth/signup`, `/login`, `/logout`; `GET /api/me` | accounts and sessions |
| `GET/POST /api/workspaces`, `GET/PATCH /api/workspaces/{ws}` | teams and settings (spend cap) |
| `GET/POST/PATCH/DELETE /api/workspaces/{ws}/members`, `/invites`, `POST /api/invites/accept` (token in the body, so it stays out of access logs) | membership and roles |
| `GET/POST/DELETE /api/workspaces/{ws}/ingest-tokens` | connecting systems |
| `GET /api/workspaces/{ws}/incidents?status=&service=&q=&cursor=` | list, filter, search (cursor paging) |
| `GET/PATCH /api/workspaces/{ws}/incidents/{id}` | detail; acknowledge, assign, resolve |
| `POST /api/workspaces/{ws}/incidents/{id}/investigations` | start or rerun an investigation |
| `GET /api/workspaces/{ws}/investigations/{id}?after_step=` | status, new steps and the diagnosis (polled) |
| `POST /api/workspaces/{ws}/incidents/{id}/comments`, `/feedback` | collaboration and correction |
| `GET /api/workspaces/{ws}/traces/{trace_id}`, `/logs?…` | evidence viewers |
| `GET/POST/DELETE /api/workspaces/{ws}/alert-channels`, `POST …/{id}/test` | alerts |
| `GET /api/workspaces/{ws}/audit-log?cursor=` | who changed people, access and settings |
| `GET /api/auth/demo`, `POST /api/auth/demo` | whether there is a demo, and opening it as the visitor |
| `POST /api/workspaces/{ws}/lab/injections`, `GET …/lab/injections` | the Lab |
| `GET /api/workspaces/{ws}/accuracy` | suite and feedback results |
| `POST /v1/traces`, `POST /v1/logs` | OTLP/HTTP ingest, `Authorization: Bearer <ingest token>` |

Errors use one shape (`{"error": {"type", "message"}}`) with the usual statuses; `403` for a role
that can't do something, `404` for another workspace's data (never a hint that it exists).

## Security

- Passwords hashed with Argon2; session tokens random, stored hashed, `HttpOnly`, `Secure`,
  `SameSite=Lax` cookies, plus a CSRF header check on state-changing requests.
- Authorisation in one place: every route resolves the membership and role first. Tests check that
  each route refuses another workspace's ids.
- Ingest tokens and invite tokens stored hashed; shown once.
- Webhooks signed with HMAC-SHA256 and a timestamp; Slack URLs treated as secrets. Webhook URLs must
  be `https` and must not resolve to private, loopback or link-local addresses. The name is looked up again
  for each alert, and the connection goes to the very address that was checked, with the certificate still
  checked against the name. Redirects aren't followed, and what the receiver answers isn't read.
- Limits per address on sign-in (60 in 15 minutes), sign-up (20 an hour) and the demo (300 an hour); on
  sign-ins to one account, 20 in 15 minutes from one address and 100 from all together; 300 changes an hour
  per person; and per workspace on ingest. At most two passwords are hashed at a time. Sign-ins and sign-ups are counted in Postgres, because the host may run several API processes; the other limits count in each process's memory, so there they are looser.
  This closes what the first security pass (21 Dec) found open: guessing passwords without a limit, unbounded
  Argon2 work, and testing at speed which emails have accounts.
- Ingest bodies are capped at 4 MB before and after decompression and 10,000 records, all others at 256 KB.
- The caller's address comes from `X-Forwarded-For`, and only as many entries of it count as there are
  proxies of our own.
- Hosted demo: visitors open a read-only demo workspace with recorded investigations. They share one account,
  whose every change is refused before a route sees it. Live AI runs, alerts and
  new ingest tokens are allowed only for accounts a site admin allowed, and AI runs also stay within the
  workspace cap, which only they can raise, and a global daily cap. Everyone else can sign up and look around,
  but can't spend the key or send telemetry.
- Site admin is a flag on the account that only a command run against the database can set. To everyone else its
  pages and routes answer "not found". Making a reset link, deleting, and whatever gives access or allows more spending
  ask for the password again, with a limit on tries. An account that is turned off, deleted or no longer allowed live
  runs loses the ingest tokens it made. Site admins can't turn off or delete themselves or each other, and nobody can change the demo's
  shared account or delete its workspace. Every action is written, in the same transaction, to a history the app can only add to, and a change to a
  workspace also to that workspace's own audit log. Reset links are stored hashed, work once, for 24 hours, and
  end every session of the account. The token is in the part of the link after `#`, which browsers don't send.
- Reviewed on 21, 29 and 30 Dec with the `security-audit` skill. The last one, of Site admin, found that a sign-in
  under way could outlive a password reset; that is closed. A second, independent review on 31 Dec found that
  live runs, higher limits and unpausing needed no password, that ingest tokens outlived the account that made them,
  and that the command made a site admin before showing which account it was and left its old sessions and reset
  links working; all four are closed. Left open on purpose: a workspace that already
  investigates by itself goes on when its owner may no longer start runs, until a site admin pauses it; five
  addresses together can still use up one account's sign-ins for 15 minutes, someone with a whole /48 of IPv6
  counts as many addresses, and a bare link in an alert to Slack stays clickable.

## The web app

React with TypeScript on Vite, React Router, TanStack Query. Pages: sign in and sign up, incident
list, incident detail (timeline, diagnosis, trace waterfall, logs, comments), Lab, Accuracy, settings
(team, members and invites, ingest tokens, alert channels, spend cap), and Site admin (overview, users,
workspaces, history). Design work uses impeccable,
ui-ux-pro-max and taste-skill; charts follow dataviz.

## Code structure

```
backend/   triage/  (api/, migrations/*.sql, ingest, detector, agent, baseline, notifier)   tests/
shop/      shop/  (api, worker, payments, control, storefront)   check_faults.py   (one image)
web/       src/ (pages/, components/), tests beside the code
eval/      plan.py, record.py, run_suite.py, scoring.py, recordings/, results/
docs/      IMPLEMENTATION_PLAN.md, RESULTS.md, architecture diagram
compose.yaml   .github/workflows/ci.yml
```

## Testing

- Backend: pytest against a real Postgres (Testcontainers). Unit tests for the detector rules, the
  baseline, tool output bounds and evidence checks; API tests for auth, roles and tenant isolation;
  the agent loop tested with a scripted fake model (no paid calls in CI).
- Shop: a script injects each fault into the running stack and checks the telemetry that arrives, and
  that nothing in it names the answer.
- Web: Vitest and Testing Library for the pages and components.
- CI: ruff, pytest, web typecheck, lint, tests and build, on every push.

## Hosting (free tier)

- **Everything on Vercel's free plan** ([vercel.json](../vercel.json)): the web app as static files and the API
  as a Python function in Frankfurt, on one address, so `SameSite=Lax` session cookies just work. Locally,
  Vite's dev proxy does the same. The first plan was Render for the API, but it wants a payment card even for
  a free service.
- **One free Postgres on Neon,** also in Frankfurt, holding the demo recordings (80 MB of the free 1 GB).
- **No background loops there.** A function only runs while it answers a request, so the hosted copy doesn't
  detect, investigate or send alerts. The demo needs none of it, and a new account can't send telemetry.
  Vercel calls `/api/cleanup` once a day to delete expired sessions, reset links and old telemetry. A full installation needs a host that keeps the worker running, as `compose.yaml` does.
- **No Anthropic key there,** so nobody can spend anything. The SDK is loaded only where there is a key, which
  makes the start quicker: 669 modules to load instead of 4,492.
- **Nothing is cached on the way:** the API answers with `Cache-Control: no-store`.
- **Ingest decodes OTLP protobuf,** gzipped or not, as the Python exporters send it.
- **Behind a transaction pooler:** no server-side prepared statements (set off in the pool), and
  migrations run over the direct database URL, because their session-level advisory lock needs one
  connection for the whole run.

## Cut first if days run short

Haiku comparison runs, Slack (keep the generic webhook), the audit log page (keep the table), search
across incidents (keep filters), the Playwright test.

## Definition of done

- One command runs everything locally; a deployed demo works.
- Each of the ten failures, injected from the Lab, opens an incident and gets a diagnosis live.
- RESULTS.md gives agent and baseline accuracy per category on the test set, evidence precision,
  inconclusive rate, time and cost, from recorded runs.
- Tenant isolation, roles and auth are tested; CI is green; the security pass is done.
