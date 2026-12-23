"""Opens incidents from symptoms in the telemetry.

A signal says what is wrong, never why: no exception names or log text, because those can be the answer the
investigation is meant to find. Every rule takes the time to look from, so it runs the same on a recording.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

SEVERITIES = ("minor", "major", "critical")
# One cause shows up in several services within moments, so a new signal joins an incident that still has
# recent ones. shortcut: two unrelated failures at once become one incident, until services can be grouped.
SAME_INCIDENT = timedelta(minutes=5)
# Lets the evidence build up before the agent looks.
INVESTIGATE_AFTER = timedelta(seconds=30)
LOOKBACK = timedelta(minutes=30)

# Spans count once they have ended, as they would have at that moment.
_ENDED = "started_at + duration_ms * interval '1 ms' <= %(now)s"

_REQUESTS = f"""
SELECT service, count(*) AS total, count(*) FILTER (WHERE status = 'error') AS failed,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95
FROM spans
WHERE workspace_id = %(ws)s AND kind = 'server'
  AND started_at > greatest(%(now)s - interval '1 minute', %(since)s::timestamptz) AND {_ENDED}
GROUP BY service HAVING count(*) >= 10 ORDER BY failed DESC, service
"""  # noqa: S608

_EXCEPTIONS = """
SELECT service, count(*) AS total FROM logs
WHERE workspace_id = %(ws)s AND severity IN ('error', 'fatal') AND attributes ? 'exception.type'
  AND at > greatest(%(now)s - interval '2 minutes', %(since)s::timestamptz) AND at <= %(now)s
GROUP BY service HAVING count(*) >= 3 ORDER BY total DESC, service
"""

# How long after the request that queued it a job got its turn.
_LATE_JOBS = """
SELECT job.service, count(*) AS total, max(extract(epoch FROM job.started_at - cause.started_at)) AS worst
FROM spans job JOIN spans cause ON cause.workspace_id = job.workspace_id
    AND cause.trace_id = job.trace_id AND cause.span_id = job.parent_id
WHERE job.workspace_id = %(ws)s AND job.kind = 'consumer'
  AND job.started_at > greatest(%(now)s - interval '1 minute', %(since)s::timestamptz)
  AND job.started_at + job.duration_ms * interval '1 ms' <= %(now)s
  AND job.started_at - cause.started_at > interval '10 seconds'
GROUP BY job.service HAVING count(*) >= 5 ORDER BY job.service
"""


@dataclass(frozen=True)
class Signal:
    rule: str
    service: str
    severity: str
    title: str
    detail: str


async def detect(conn: AsyncConnection, ws: UUID, now: datetime, since: datetime | None) -> list[Signal]:
    """What is wrong at `now`, using nothing from before `since`."""
    args = {"ws": ws, "now": now, "since": since}
    found = []
    for r in await (await conn.execute(_REQUESTS, args)).fetchall():
        service, share = r["service"], r["failed"] / r["total"]
        if share >= 0.1 and r["failed"] >= 5:
            found.append(
                Signal(
                    "failing_requests",
                    service,
                    "critical" if share >= 0.5 else "major",
                    f"Requests to {service} are failing",
                    f"{r['failed']} of {r['total']} requests failed in a minute",
                )
            )
        if r["p95"] >= 2000:
            found.append(
                Signal(
                    "slow_requests",
                    service,
                    "major",
                    f"Requests to {service} are slow",
                    f"The slowest 5% of {r['total']} requests took over {r['p95'] / 1000:.1f} s",
                )
            )
    for r in await (await conn.execute(_EXCEPTIONS, args)).fetchall():
        found.append(
            Signal(
                "exceptions",
                r["service"],
                "minor",
                f"{r['service']} keeps raising exceptions",
                f"{r['total']} exceptions logged in two minutes",
            )
        )
    for r in await (await conn.execute(_LATE_JOBS, args)).fetchall():
        found.append(
            Signal(
                "late_jobs",
                r["service"],
                "minor",
                f"Background jobs in {r['service']} are running late",
                f"{r['total']} jobs started over 10 s late in a minute, the worst after {r['worst']:.0f} s",
            )
        )
    return found


async def detect_all(pool: AsyncConnectionPool, now: datetime) -> None:
    """One pass over every workspace that has sent something lately."""
    async with pool.connection() as conn:
        active = await (
            await conn.execute(
                "SELECT DISTINCT workspace_id FROM services WHERE last_seen > %s",
                [now - timedelta(minutes=5)],
            )
        ).fetchall()
    for row in active:
        async with pool.connection() as conn:
            await _detect_one(conn, row["workspace_id"], now)


async def _detect_one(conn: AsyncConnection, ws: UUID, now: datetime) -> None:
    # Two processes looking at once would open the same incident twice. Held until the commit.
    locked = await (
        await conn.execute(
            "SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0)) AS got", [f"detect {ws}"]
        )
    ).fetchone()
    if not locked["got"]:
        return
    # What led to an incident that people have since resolved must not open the next one.
    last = await (
        await conn.execute("SELECT max(resolved_at) AS at FROM incidents WHERE workspace_id = %s", [ws])
    ).fetchone()
    signals = await detect(conn, ws, now, last["at"])
    if signals:
        await _record(conn, ws, now, signals)


async def _record(conn: AsyncConnection, ws: UUID, now: datetime, signals: list[Signal]) -> None:
    signals = sorted(signals, key=lambda s: SEVERITIES.index(s.severity), reverse=True)
    worst = signals[0]
    incident = await (
        await conn.execute(
            "UPDATE incidents SET last_signal_at = %(now)s,"
            " severity = CASE WHEN array_position(%(order)s, severity) < array_position(%(order)s, %(new)s)"
            " THEN %(new)s ELSE severity END WHERE id = ("
            " SELECT id FROM incidents WHERE workspace_id = %(ws)s AND status <> 'resolved'"
            " AND last_signal_at > %(recent)s ORDER BY opened_at DESC LIMIT 1) RETURNING id",
            {
                "now": now,
                "order": list(SEVERITIES),
                "new": worst.severity,
                "ws": ws,
                "recent": now - SAME_INCIDENT,
            },
        )
    ).fetchone()
    if incident is None:
        incident = await (
            await conn.execute(
                "INSERT INTO incidents (workspace_id, title, severity, opened_at, last_signal_at)"
                " VALUES (%s, %s, %s, %s, %s) RETURNING id",
                [ws, worst.title, worst.severity, now, now],
            )
        ).fetchone()
        await conn.execute(
            "INSERT INTO incident_events (incident_id, at, kind) VALUES (%s, %s, 'opened')",
            [incident["id"], now],
        )
        await conn.execute(
            "INSERT INTO investigations (workspace_id, incident_id, window_start, not_before)"
            " SELECT id, %s, %s, now() + %s FROM workspaces WHERE id = %s AND auto_investigate",
            [incident["id"], now - LOOKBACK, INVESTIGATE_AFTER, ws],
        )
    for s in signals:
        await conn.execute(
            "INSERT INTO signals (incident_id, rule, service, detail, first_seen, last_seen)"
            " VALUES (%(id)s, %(rule)s, %(service)s, %(detail)s, %(now)s, %(now)s)"
            " ON CONFLICT (incident_id, rule, service)"
            " DO UPDATE SET detail = excluded.detail, last_seen = excluded.last_seen",
            {
                "id": incident["id"],
                "rule": s.rule,
                "service": s.service,
                "detail": s.detail,
                "now": now,
            },
        )
