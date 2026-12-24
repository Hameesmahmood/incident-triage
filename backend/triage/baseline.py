"""The bar the agent has to clear: a fixed list of rules, the kind an on-call runbook has.

Each rule is one pattern and the fewest matches that count. The first that matches wins, so the order goes
from symptoms with one likely cause to symptoms that many causes share.
"""

from datetime import datetime
from uuid import UUID

from psycopg import AsyncConnection

_SPAN = (
    "SELECT 'span' AS kind, span_id AS id, trace_id, started_at AS at FROM spans"
    " WHERE workspace_id = %(ws)s AND started_at >= %(from)s"
    " AND started_at + duration_ms * interval '1 ms' <= %(as_of)s AND "
)
_LOG = (
    "SELECT 'log' AS kind, id, trace_id, at FROM logs WHERE workspace_id = %(ws)s"
    " AND at >= %(from)s AND at <= %(as_of)s AND "
)
_LOG_TEXT = (
    "(body || ' ' || coalesce(attributes ->> 'exception.type', '')"
    " || ' ' || coalesce(attributes ->> 'exception.message', ''))"
)
_RAISED = (
    "EXISTS (SELECT 1 FROM jsonb_array_elements(events) e WHERE"
    " concat(e -> 'attributes' ->> 'exception.type', ' ', e -> 'attributes' ->> 'exception.message') ~* '{}')"
)
# A call to another service, not to a database.
_CALL = "kind = 'client' AND NOT attributes ? 'db.system.name' AND "
_STATUS = "(attributes ->> 'http.response.status_code') "

# An error that first appeared in a service within two minutes of a change to that service. A change can be
# announced a moment after it takes effect.
_AFTER_CHANGE = """
SELECT 'change' AS kind, c.id, NULL AS trace_id, c.at FROM changes c
WHERE c.workspace_id = %(ws)s AND c.at >= %(from)s AND c.at <= %(as_of)s AND c.kind = '{kind}'
  AND EXISTS (
    SELECT 1 FROM logs l WHERE l.workspace_id = c.workspace_id AND l.service = c.service
      AND l.at >= %(from)s AND l.at <= %(as_of)s AND l.severity IN ('error', 'fatal')
      AND l.attributes ? 'exception.type'
    GROUP BY l.attributes ->> 'exception.type'
    HAVING count(*) >= 3 AND min(l.at) >= c.at - interval '5 seconds'
       AND min(l.at) < c.at + interval '2 minutes')
"""

RULES: list[tuple[str, int, str]] = [
    ("deadlock", 1, _SPAN + _RAISED.format("deadlock")),
    (
        "db_unavailable",
        1,
        _LOG + f"{_LOG_TEXT} ~* 'connection refused|could not connect|no route to host|is starting up'",
    ),
    ("credential_expired", 5, _SPAN + _CALL + _STATUS + "IN ('401', '403')"),
    ("db_pool_exhausted", 3, _SPAN + _RAISED.format("pool ?timeout|get a connection|too many clients")),
    # The same process announcing itself again and again.
    (
        "worker_crash",
        2,
        _LOG + "body ~* '\\mstarted\\M' AND (service, body) IN (SELECT service, body FROM logs"
        " WHERE workspace_id = %(ws)s AND at >= %(from)s AND at <= %(as_of)s GROUP BY 1, 2"
        " HAVING count(*) BETWEEN 2 AND 20)",
    ),
    ("poison_message", 1, _SPAN + "kind = 'consumer' AND (attributes ->> 'job.attempt')::int >= 3"),
    ("config_change", 1, _AFTER_CHANGE.format(kind="config_change")),
    ("bad_deploy", 1, _AFTER_CHANGE.format(kind="deploy")),
    ("dependency_slow", 5, _SPAN + _CALL + "duration_ms >= 2000"),
    ("dependency_errors", 5, _SPAN + _CALL + _STATUS + "LIKE '5__'"),
]


async def diagnose(conn: AsyncConnection, ws: UUID, window_start: datetime, as_of: datetime) -> dict:
    """The first rule that matches, and the latest three things that matched it."""
    args = {"ws": ws, "from": window_start, "as_of": as_of}
    for category, fewest, sql in RULES:
        rows = await (await conn.execute(f"{sql} ORDER BY at DESC", args)).fetchall()
        if len(rows) >= fewest:
            return {
                "category": category,
                "evidence": [{**r, "at": r["at"].isoformat()} for r in rows[:3]],
            }
    return {"category": "inconclusive", "evidence": []}
