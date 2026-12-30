import re
from datetime import timedelta
from math import ceil
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import BaseModel, StringConstraints

from triage.auth import AI_PAUSED, NO_LIVE_RUNS, CurrentMember, Db, require_live_runs
from triage.categories import CATEGORIES
from triage.cursors import read_cursor, write_cursor
from triage.detector import LOOKBACK
from triage.errors import ApiError, not_found

router = APIRouter(prefix="/api/workspaces/{ws}")

Status = Literal["open", "acknowledged", "resolved"]
Category = Literal[tuple(CATEGORIES)]

# What the activity chart covers around an incident, and in how many steps.
ACTIVITY_BEFORE, ACTIVITY_AFTER = timedelta(minutes=5), timedelta(minutes=1)
ACTIVITY_LONGEST = timedelta(minutes=30)
ACTIVITY_BUCKETS = 180

_COLUMNS = (
    "i.id, i.title, i.severity, i.status, i.opened_at, i.last_signal_at, i.acknowledged_at, i.resolved_at,"
    " CASE WHEN u.id IS NOT NULL THEN jsonb_build_object('id', u.id, 'name', u.name) END AS assignee,"
    " ARRAY(SELECT DISTINCT service FROM signals s WHERE s.incident_id = i.id ORDER BY service) AS services,"
    " (SELECT jsonb_build_object('status', r.status, 'category', r.category, 'confidence', r.confidence)"
    " FROM investigations r WHERE r.incident_id = i.id ORDER BY r.created_at DESC LIMIT 1) AS investigation"
)
# What a search looks through.
_TEXT = (
    "concat_ws(' ', i.title, (SELECT string_agg(s.service, ' ') FROM signals s WHERE s.incident_id = i.id),"
    " (SELECT string_agg(concat_ws(' ', r.category, r.summary, r.suggested_fix), ' ') FROM investigations r"
    " WHERE r.incident_id = i.id),"
    " (SELECT string_agg(c.body, ' ') FROM comments c WHERE c.incident_id = i.id))"
)
_FROM = " FROM incidents i LEFT JOIN users u ON u.id = i.assignee_id"
_RUN_COLUMNS = (
    "id, incident_id, status, model, created_at, started_at, finished_at, window_start, as_of, input_tokens,"
    " cache_write_tokens, cache_read_tokens, output_tokens, cost_usd, reason, category, summary, confidence,"
    " suggested_fix, evidence,"
    " (SELECT jsonb_build_object('correct', f.correct, 'category', f.category, 'note', f.note, 'at', f.at,"
    " 'by', fu.name) FROM feedback f LEFT JOIN users fu ON fu.id = f.user_id"
    " WHERE f.investigation_id = investigations.id) AS feedback"
)


class IncidentChanges(BaseModel):
    status: Status | None = None
    # Sent as null to unassign, so "not sent" and "null" differ.
    assignee_id: UUID | None = None


class NewComment(BaseModel):
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]


class Feedback(BaseModel):
    correct: bool
    category: Category | None = None
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""


@router.get("/incidents")
async def list_incidents(
    m: CurrentMember,
    conn: Db,
    status: Status | None = None,
    service: str | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    """Newest first."""
    where, args = ["i.workspace_id = %s"], [m.workspace_id]
    if status:
        where.append("i.status = %s")
        args.append(status)
    if service:
        where.append("EXISTS (SELECT 1 FROM signals s WHERE s.incident_id = i.id AND s.service = %s)")
        args.append(service)
    if q:
        # shortcut: reads every incident of the workspace, quick for thousands. Past that, index the text.
        where.append(f"{_TEXT} ILIKE ALL (%s)")
        args.append([f"%{re.sub(r'([\\%_])', r'\\\1', word)}%" for word in q.split()])
    if cursor:
        where.append("(i.opened_at, i.id) < (%s, %s)")
        args += read_cursor(cursor)
    rows = await (
        await conn.execute(
            f"SELECT {_COLUMNS} {_FROM} WHERE {' AND '.join(where)}"  # noqa: S608
            " ORDER BY i.opened_at DESC, i.id DESC LIMIT %s",
            [*args, limit + 1],
        )
    ).fetchall()
    page = rows[:limit]
    more = len(rows) > limit
    return {
        "incidents": page,
        "next_cursor": write_cursor(page[-1]["opened_at"], page[-1]["id"]) if more else None,
    }


@router.get("/incidents/{incident_id}")
async def get_incident(incident_id: UUID, m: CurrentMember, conn: Db):
    incident = await (
        await conn.execute(
            f"SELECT {_COLUMNS} {_FROM} WHERE i.workspace_id = %s AND i.id = %s",  # noqa: S608
            [m.workspace_id, incident_id],
        )
    ).fetchone()
    if incident is None:
        raise not_found("Incident")
    signals = await conn.execute(
        "SELECT rule, service, detail, first_seen, last_seen FROM signals"
        " WHERE incident_id = %s ORDER BY first_seen, rule, service",
        [incident_id],
    )
    incident["signals"] = await signals.fetchall()
    events = await conn.execute(
        "SELECT e.id, e.at, e.kind, e.detail, u.name AS actor FROM incident_events e"
        " LEFT JOIN users u ON u.id = e.actor_id WHERE e.incident_id = %s ORDER BY e.id",
        [incident_id],
    )
    incident["events"] = await events.fetchall()
    runs = await conn.execute(
        f"SELECT {_RUN_COLUMNS} FROM investigations WHERE incident_id = %s ORDER BY created_at DESC",  # noqa: S608
        [incident_id],
    )
    incident["investigations"] = await runs.fetchall()
    comments = await conn.execute(
        "SELECT c.id, c.body, c.created_at, u.name AS author FROM comments c"
        " LEFT JOIN users u ON u.id = c.author_id WHERE c.incident_id = %s ORDER BY c.created_at",
        [incident_id],
    )
    incident["comments"] = await comments.fetchall()
    return incident


@router.get("/incidents/{incident_id}/activity")
async def get_activity(incident_id: UUID, m: CurrentMember, conn: Db):
    """Every service's requests around the incident, in equal steps of time, and the changes among them."""
    window = await (
        await conn.execute(
            "SELECT started.at AS start, greatest(least(last_signal_at + %(after)s, opened_at + %(longest)s,"
            " now()), opened_at + interval '10 seconds') AS end FROM incidents,"
            # A system that was only just connected has nothing earlier to show.
            " LATERAL (SELECT least(coalesce(min(started_at), opened_at), opened_at) AS at FROM spans"
            " WHERE workspace_id = %(ws)s AND started_at >= opened_at - %(before)s) started"
            " WHERE workspace_id = %(ws)s AND id = %(id)s",
            {
                "ws": m.workspace_id,
                "id": incident_id,
                "before": ACTIVITY_BEFORE,
                "after": ACTIVITY_AFTER,
                "longest": ACTIVITY_LONGEST,
            },
        )
    ).fetchone()
    if window is None:
        raise not_found("Incident")
    span = (window["end"] - window["start"]).total_seconds()
    args = {**window, "ws": m.workspace_id, "step": max(1, ceil(span / ACTIVITY_BUCKETS))}
    services = await conn.execute(
        "SELECT service, jsonb_agg(jsonb_build_object('n', n, 'requests', requests, 'failed', failed,"
        " 'first_failed', first_failed, 'slowest_ms', slowest) ORDER BY n) AS buckets FROM ("
        "SELECT service, floor(extract(epoch FROM started_at - %(start)s) / %(step)s)::int AS n,"
        " count(*) AS requests, count(*) FILTER (WHERE status = 'error') AS failed,"
        " min(started_at) FILTER (WHERE status = 'error') AS first_failed,"
        " max(duration_ms) AS slowest FROM spans WHERE workspace_id = %(ws)s"
        " AND started_at BETWEEN %(start)s AND %(end)s"
        " AND (kind IN ('server', 'consumer') OR parent_id IS NULL)"
        " GROUP BY service, n) b GROUP BY service ORDER BY service",
        args,
    )
    changes = await conn.execute(
        "SELECT id, at, service, kind, summary FROM changes WHERE workspace_id = %(ws)s"
        " AND at BETWEEN %(start)s AND %(end)s ORDER BY at, id",
        args,
    )
    return {
        **window,
        "bucket_seconds": args["step"],
        "services": await services.fetchall(),
        "changes": await changes.fetchall(),
    }


@router.post("/incidents/{incident_id}/comments", status_code=201)
async def add_comment(incident_id: UUID, body: NewComment, m: CurrentMember, conn: Db):
    m.require("responder")
    comment = await (
        await conn.execute(
            "INSERT INTO comments (incident_id, author_id, body) SELECT id, %s, %s FROM incidents"
            " WHERE workspace_id = %s AND id = %s RETURNING id, body, created_at",
            [m.user.id, body.body, m.workspace_id, incident_id],
        )
    ).fetchone()
    if comment is None:
        raise not_found("Incident")
    return {**comment, "author": m.user.name}


@router.patch("/incidents/{incident_id}")
async def update_incident(incident_id: UUID, body: IncidentChanges, m: CurrentMember, conn: Db):
    m.require("responder")
    current = await (
        await conn.execute(
            "SELECT status, assignee_id FROM incidents WHERE workspace_id = %s AND id = %s FOR UPDATE",
            [m.workspace_id, incident_id],
        )
    ).fetchone()
    if current is None:
        raise not_found("Incident")
    if body.status and body.status != current["status"]:
        await conn.execute(
            "UPDATE incidents SET status = %(s)s,"
            " acknowledged_at = CASE %(s)s WHEN 'acknowledged' THEN now() WHEN 'open' THEN NULL"
            " ELSE acknowledged_at END,"
            " resolved_at = CASE %(s)s WHEN 'resolved' THEN now() END WHERE id = %(id)s",
            {"s": body.status, "id": incident_id},
        )
        kind = {"open": "reopened"}.get(body.status, body.status)
        await _event(conn, m, incident_id, kind)
    if "assignee_id" in body.model_fields_set and body.assignee_id != current["assignee_id"]:
        name = None
        if body.assignee_id:
            assignee = await (
                await conn.execute(
                    "SELECT u.name FROM memberships ms JOIN users u ON u.id = ms.user_id"
                    " WHERE ms.workspace_id = %s AND ms.user_id = %s",
                    [m.workspace_id, body.assignee_id],
                )
            ).fetchone()
            if assignee is None:
                raise ApiError(400, "invalid_request", "The assignee is not a member of this workspace")
            name = assignee["name"]
        await conn.execute(
            "UPDATE incidents SET assignee_id = %s WHERE id = %s", [body.assignee_id, incident_id]
        )
        await _event(
            conn, m, incident_id, "assigned" if name else "unassigned", **({"to": name} if name else {})
        )
    return await get_incident(incident_id, m, conn)


@router.post("/incidents/{incident_id}/investigations", status_code=201)
async def start_investigation(incident_id: UUID, request: Request, m: CurrentMember, conn: Db):
    m.require("responder")
    require_live_runs(request, m.user, NO_LIVE_RUNS)
    paused = await conn.execute("SELECT 1 FROM workspaces WHERE id = %s AND ai_paused", [m.workspace_id])
    if await paused.fetchone():
        raise ApiError(409, "ai_paused", AI_PAUSED)
    try:
        async with conn.transaction():
            run = await (
                await conn.execute(
                    "INSERT INTO investigations (workspace_id, incident_id, requested_by, window_start)"  # noqa: S608
                    " SELECT workspace_id, id, %s, opened_at - %s FROM incidents"
                    f" WHERE workspace_id = %s AND id = %s RETURNING {_RUN_COLUMNS}",
                    [m.user.id, LOOKBACK, m.workspace_id, incident_id],
                )
            ).fetchone()
    except UniqueViolation as e:
        raise ApiError(409, "already_running", "This incident is already being investigated") from e
    if run is None:
        raise not_found("Incident")
    await _event(conn, m, incident_id, "investigation_requested")
    return run


@router.get("/investigations/{investigation_id}")
async def get_investigation(
    investigation_id: UUID,
    m: CurrentMember,
    conn: Db,
    after_step: Annotated[int, Query(ge=0)] = 0,
):
    """Polled while it runs: pass the last step you have and get the ones after it."""
    run = await (
        await conn.execute(
            f"SELECT {_RUN_COLUMNS} FROM investigations WHERE workspace_id = %s AND id = %s",  # noqa: S608
            [m.workspace_id, investigation_id],
        )
    ).fetchone()
    if run is None:
        raise not_found("Investigation")
    steps = await conn.execute(
        "SELECT n, at, kind, tool, input, output, refs, is_error, duration_ms FROM investigation_steps"
        " WHERE investigation_id = %s AND n > %s ORDER BY n",
        [investigation_id, after_step],
    )
    return {**run, "steps": await steps.fetchall()}


@router.put("/investigations/{investigation_id}/feedback")
async def give_feedback(investigation_id: UUID, body: Feedback, m: CurrentMember, conn: Db):
    """Whether the diagnosis was right, and what it really was if not. The latest answer replaces the last."""
    m.require("responder")
    if body.correct and body.category:
        raise ApiError(400, "invalid_request", "A right diagnosis needs no other category")
    run = await (
        await conn.execute(
            "SELECT status FROM investigations WHERE workspace_id = %s AND id = %s",
            [m.workspace_id, investigation_id],
        )
    ).fetchone()
    if run is None:
        raise not_found("Investigation")
    if run["status"] in ("queued", "running"):
        raise ApiError(409, "not_finished", "This investigation has not finished yet")
    if body.correct and run["status"] != "diagnosed":
        raise ApiError(409, "no_diagnosis", "This investigation gave no diagnosis to confirm")
    await conn.execute(
        "INSERT INTO feedback (investigation_id, user_id, correct, category, note)"
        " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (investigation_id)"
        " DO UPDATE SET user_id = excluded.user_id, correct = excluded.correct,"
        " category = excluded.category, note = excluded.note, at = now()",
        [investigation_id, m.user.id, body.correct, body.category, body.note],
    )
    return await get_investigation(investigation_id, m, conn, after_step=0)


async def _event(conn, m, incident_id: UUID, kind: str, **detail) -> None:
    await conn.execute(
        "INSERT INTO incident_events (incident_id, actor_id, kind, detail) VALUES (%s, %s, %s, %s)",
        [incident_id, m.user.id, kind, Jsonb(detail)],
    )
