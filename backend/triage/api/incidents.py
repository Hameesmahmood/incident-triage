from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from triage.auth import CurrentMember, Db
from triage.cursors import read_cursor, write_cursor
from triage.detector import LOOKBACK
from triage.errors import ApiError, not_found

router = APIRouter(prefix="/api/workspaces/{ws}")

Status = Literal["open", "acknowledged", "resolved"]

_COLUMNS = (
    "i.id, i.title, i.severity, i.status, i.opened_at, i.last_signal_at, i.acknowledged_at, i.resolved_at,"
    " CASE WHEN u.id IS NOT NULL THEN jsonb_build_object('id', u.id, 'name', u.name) END AS assignee,"
    " ARRAY(SELECT DISTINCT service FROM signals s WHERE s.incident_id = i.id ORDER BY service) AS services"
)
_FROM = " FROM incidents i LEFT JOIN users u ON u.id = i.assignee_id"
_RUN_COLUMNS = (
    "id, incident_id, status, model, created_at, started_at, finished_at, window_start, as_of, input_tokens,"
    " cache_write_tokens, cache_read_tokens, output_tokens, cost_usd, reason, category, summary, confidence,"
    " suggested_fix, evidence"
)


class IncidentChanges(BaseModel):
    status: Status | None = None
    # Sent as null to unassign, so "not sent" and "null" differ.
    assignee_id: UUID | None = None


@router.get("/incidents")
async def list_incidents(
    m: CurrentMember,
    conn: Db,
    status: Status | None = None,
    service: str | None = None,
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
    return incident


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
    allowed = request.app.state.settings.live_run_emails
    if allowed is not None and m.user.email not in allowed:
        raise ApiError(403, "forbidden", "This demo only runs live investigations for listed accounts")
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


async def _event(conn, m, incident_id: UUID, kind: str, **detail) -> None:
    await conn.execute(
        "INSERT INTO incident_events (incident_id, actor_id, kind, detail) VALUES (%s, %s, %s, %s)",
        [incident_id, m.user.id, kind, Jsonb(detail)],
    )
