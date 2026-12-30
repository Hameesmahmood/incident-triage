"""The Lab: breaks the sample shop on purpose. The shop's control service does it and keeps the record;
nothing the agent can read says that a failure was arranged."""

import secrets
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import APIRouter, Request
from pydantic import BaseModel

from triage.api.incidents import Category
from triage.auth import CurrentMember, Db, Member, audit, require_live_runs, token_hash
from triage.detector import SAME_INCIDENT
from triage.errors import ApiError

router = APIRouter(prefix="/api/workspaces/{ws}/lab")

# An incident can open this long after its failure was stopped and still be about it.
STILL_ABOUT_IT = timedelta(minutes=2)
# Tests put the shop's own control app here.
_transport: httpx.AsyncBaseTransport | None = None


class NewInjection(BaseModel):
    category: Category
    # A harmless release at the same moment, to mislead whoever investigates.
    with_release: bool = False


async def _is_shops_workspace(request: Request, m: Member, conn: Db) -> bool:
    """The Lab belongs to the workspace the shop reports to: the one that holds its ingest token."""
    settings = request.app.state.settings
    if not (settings.control_url and settings.shop_ingest_token):
        return False
    found = await conn.execute(
        "SELECT 1 FROM ingest_tokens WHERE workspace_id = %s AND token_hash = %s AND revoked_at IS NULL",
        [m.workspace_id, token_hash(settings.shop_ingest_token)],
    )
    return await found.fetchone() is not None


async def _control(request: Request, method: str, path: str, body: dict | None = None) -> httpx.Response:
    settings = request.app.state.settings
    try:
        async with httpx.AsyncClient(
            base_url=settings.control_url,
            headers={"authorization": f"Bearer {settings.control_token}"},
            timeout=5,
            transport=_transport,
        ) as client:
            r = await client.request(method, path, json=body)
            if r.status_code != 409:
                r.raise_for_status()
            return r
    except httpx.HTTPError as e:
        raise ApiError(502, "shop_unreachable", "The sample shop isn't answering. Is it running?") from e


async def _require_lab(request: Request, m: Member, conn: Db) -> None:
    m.require("responder")
    if not await _is_shops_workspace(request, m, conn):
        raise ApiError(409, "no_lab", "The sample shop isn't connected to this workspace")
    require_live_runs(request, m.user, "Only accounts that this site's admin has allowed can break the shop")


@router.get("/injections")
async def list_injections(request: Request, m: CurrentMember, conn: Db):
    """The shop's latest failures, newest first, each with the incident it led to, and the open incident
    that a new failure would join instead of opening its own."""
    if not await _is_shops_workspace(request, m, conn):
        return {"available": False, "injections": [], "joins": None}
    faults = (await _control(request, "GET", "/faults")).json()["faults"]
    injections, next_start = [], None
    for f in faults:
        started = datetime.fromisoformat(f["started_at"])
        until = datetime.fromisoformat(f["ended_at"]) + STILL_ABOUT_IT if f["ended_at"] else None
        until = min((t for t in (until, next_start) if t), default=None)
        incident = await conn.execute(
            "SELECT id, title, status, (SELECT jsonb_build_object('status', r.status, 'category', r.category,"
            " 'confidence', r.confidence) FROM investigations r WHERE r.incident_id = i.id"
            " ORDER BY r.created_at DESC LIMIT 1) AS investigation FROM incidents i WHERE workspace_id = %s"
            " AND opened_at >= %s AND (%s::timestamptz IS NULL OR opened_at < %s) ORDER BY opened_at LIMIT 1",
            [m.workspace_id, started, until, until],
        )
        injections.append(
            {k: f[k] for k in ("id", "category", "started_at", "ended_at")}
            | {"with_release": "release" in f["extras"], "incident": await incident.fetchone()}
        )
        next_start = started
    joins = await conn.execute(
        "SELECT id, title FROM incidents WHERE workspace_id = %s AND status <> 'resolved'"
        " AND last_signal_at > %s ORDER BY opened_at DESC LIMIT 1",
        [m.workspace_id, datetime.now(UTC) - SAME_INCIDENT],
    )
    return {"available": True, "injections": injections, "joins": await joins.fetchone()}


@router.post("/injections", status_code=201)
async def inject(body: NewInjection, request: Request, m: CurrentMember, conn: Db):
    await _require_lab(request, m, conn)
    r = await _control(
        request,
        "POST",
        "/faults",
        {
            "category": body.category,
            "seed": secrets.randbelow(2**31),
            "extras": ["release"] if body.with_release else [],
        },
    )
    if r.status_code == 409:
        raise ApiError(409, "already_running", "A failure is already running. Stop it first")
    await audit(conn, m, "lab.failure_started", category=body.category)
    fault = r.json()
    return {k: fault[k] for k in ("id", "category", "started_at", "ended_at")} | {
        "with_release": body.with_release,
        "incident": None,
    }


@router.delete("/injections/active", status_code=204)
async def stop(request: Request, m: CurrentMember, conn: Db):
    await _require_lab(request, m, conn)
    await _control(request, "DELETE", "/faults/active")
    await audit(conn, m, "lab.failure_stopped")
