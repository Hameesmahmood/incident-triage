import binascii
from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, StringConstraints

from triage.auth import CurrentMember, Db, audit, new_token
from triage.errors import ApiError, not_found

router = APIRouter(prefix="/api/workspaces/{ws}")

MAX_TRACE_SPANS = 2_000


class NewIngestToken(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


@router.post("/ingest-tokens", status_code=201)
async def create_ingest_token(body: NewIngestToken, request: Request, m: CurrentMember, conn: Db):
    m.require("admin")
    # On the hosted demo anyone can sign up, so only listed accounts may send data to its small database.
    allowed = request.app.state.settings.live_run_emails
    if allowed is not None and m.user.email not in allowed:
        raise ApiError(403, "forbidden", "This demo doesn't take telemetry from new accounts")
    token, digest = new_token()
    row = await (
        await conn.execute(
            "INSERT INTO ingest_tokens (workspace_id, name, token_hash, created_by) VALUES (%s, %s, %s, %s)"
            " RETURNING id, name, created_at",
            [m.workspace_id, body.name, digest, m.user.id],
        )
    ).fetchone()
    await audit(conn, m, "ingest_token.created", token_id=row["id"], name=body.name)
    # The token is shown once, here; only its hash is stored.
    return {**row, "token": token}


@router.get("/ingest-tokens")
async def list_ingest_tokens(m: CurrentMember, conn: Db):
    m.require("admin")
    return await (
        await conn.execute(
            "SELECT id, name, created_at, last_used_at FROM ingest_tokens"
            " WHERE workspace_id = %s AND revoked_at IS NULL ORDER BY created_at DESC",
            [m.workspace_id],
        )
    ).fetchall()


@router.delete("/ingest-tokens/{token_id}", status_code=204)
async def revoke_ingest_token(token_id: UUID, m: CurrentMember, conn: Db):
    m.require("admin")
    cur = await conn.execute(
        "UPDATE ingest_tokens SET revoked_at = now()"
        " WHERE id = %s AND workspace_id = %s AND revoked_at IS NULL",
        [token_id, m.workspace_id],
    )
    if cur.rowcount == 0:
        raise not_found("Ingest token")
    await audit(conn, m, "ingest_token.revoked", token_id=token_id)


@router.get("/traces/{trace_id}")
async def get_trace(trace_id: str, m: CurrentMember, conn: Db):
    spans = await (
        await conn.execute(
            "SELECT span_id, parent_id, service, name, kind, started_at, duration_ms, status,"
            " status_message, attributes, events FROM spans WHERE workspace_id = %s AND trace_id = %s"
            " ORDER BY started_at, parent_id NULLS FIRST LIMIT %s",
            [m.workspace_id, trace_id, MAX_TRACE_SPANS + 1],
        )
    ).fetchall()
    if not spans:
        raise not_found("Trace")
    return {
        "trace_id": trace_id,
        "spans": spans[:MAX_TRACE_SPANS],
        "truncated": len(spans) > MAX_TRACE_SPANS,
    }


@router.get("/logs")
async def list_logs(
    m: CurrentMember,
    conn: Db,
    q: Annotated[str | None, Query(max_length=200)] = None,
    service: str | None = None,
    severity: Literal["trace", "debug", "info", "warn", "error", "fatal"] | None = None,
    trace_id: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    """Newest first."""
    where, args = ["workspace_id = %s"], [m.workspace_id]
    for clause, value in (
        ("search @@ websearch_to_tsquery('simple', %s)", q),
        ("service = %s", service),
        ("severity = %s", severity),
        ("trace_id = %s", trace_id),
        ("at >= %s", start),
        ("at < %s", end),
    ):
        if value is not None:
            where.append(clause)
            args.append(value)
    if cursor:
        where.append("(at, id) < (%s, %s)")
        args += _read_cursor(cursor)
    rows = await (
        await conn.execute(
            "SELECT id, at, service, severity, body, trace_id, span_id, attributes FROM logs"  # noqa: S608
            f" WHERE {' AND '.join(where)} ORDER BY at DESC, id DESC LIMIT %s",
            [*args, limit + 1],
        )
    ).fetchall()
    page = rows[:limit]
    more = len(rows) > limit
    return {"logs": page, "next_cursor": _cursor(page[-1]["at"], page[-1]["id"]) if more else None}


@router.get("/changes")
async def list_changes(m: CurrentMember, conn: Db):
    """Deploys and config changes, newest first."""
    return await (
        await conn.execute(
            "SELECT id, at, service, kind, summary, attributes FROM changes"
            " WHERE workspace_id = %s ORDER BY at DESC, id LIMIT 100",
            [m.workspace_id],
        )
    ).fetchall()


def _cursor(at: datetime, id: str) -> str:
    # The time alone isn't unique; the id breaks ties so no row is skipped or repeated.
    return urlsafe_b64encode(f"{at.isoformat()} {id}".encode()).decode()


def _read_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        at, id = urlsafe_b64decode(cursor).decode().split(" ")
        return datetime.fromisoformat(at), id
    except (binascii.Error, ValueError) as e:
        raise ApiError(400, "invalid_request", "The cursor is not valid") from e
