"""Where a workspace's alerts go. The sending is in notifier.py."""

import secrets
from base64 import b64encode
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Request
from pydantic import BaseModel, StringConstraints

from triage.api.workspaces import Name
from triage.auth import CurrentMember, Db, audit, require_live_runs
from triage.errors import ApiError, not_found
from triage.notifier import NotSent, public_address

router = APIRouter(prefix="/api/workspaces/{ws}/alert-channels")

MOST = 10
LISTED = "Alerts are only on for accounts that this site's admin has allowed"


class NewChannel(BaseModel):
    kind: Literal["slack", "webhook"]
    name: Name
    url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


async def _check(body: NewChannel) -> httpx.URL:
    """Early, so a mistake shows at once. The address is looked up again each time something is sent."""
    problem = "Use a full address that starts with https://"
    try:
        url = httpx.URL(body.url)
        if url.scheme == "https" and url.host and not url.userinfo:
            if body.kind == "slack" and url.netloc != b"hooks.slack.com":
                raise NotSent("A Slack webhook address starts with https://hooks.slack.com/")
            await public_address(url)
            return url
    except httpx.InvalidURL:
        pass
    except NotSent as e:
        problem = str(e)
    raise ApiError(400, "invalid_request", problem)


@router.get("")
async def list_channels(m: CurrentMember, conn: Db):
    """Each with how its latest alert went. Of the address only the host: the rest can be a secret."""
    m.require("admin")
    cur = await conn.execute(
        "SELECT c.id, c.kind, c.name, c.url, c.created_at, u.name AS added_by, (SELECT jsonb_build_object("
        " 'at', coalesce(o.sent_at, o.created_at), 'sent', o.sent_at IS NOT NULL, 'error', o.error,"
        " 'test', o.event_id IS NULL, 'next_try', CASE WHEN o.sent_at IS NULL AND o.tries_left > 0"
        " THEN o.next_try END) FROM alert_outbox o WHERE o.channel_id = c.id"
        " ORDER BY o.created_at DESC LIMIT 1) AS last FROM alert_channels c"
        " LEFT JOIN users u ON u.id = c.created_by WHERE c.workspace_id = %s ORDER BY c.created_at",
        [m.workspace_id],
    )
    channels = await cur.fetchall()
    for c in channels:
        c["host"] = httpx.URL(c.pop("url")).host
    return channels


@router.post("", status_code=201)
async def add_channel(body: NewChannel, request: Request, m: CurrentMember, conn: Db):
    m.require("admin")
    require_live_runs(request, m.user, LISTED)
    url = await _check(body)
    count = await conn.execute(
        "SELECT count(*) AS n FROM alert_channels WHERE workspace_id = %s", [m.workspace_id]
    )
    if (await count.fetchone())["n"] >= MOST:
        raise ApiError(409, "too_many", f"A workspace can have at most {MOST} alert channels")
    key = secrets.token_bytes(32) if body.kind == "webhook" else None
    channel = await (
        await conn.execute(
            "INSERT INTO alert_channels (workspace_id, kind, name, url, signing_key, created_by)"
            " VALUES (%s, %s, %s, %s, %s, %s) RETURNING id, kind, name, created_at",
            [m.workspace_id, body.kind, body.name, str(url), key, m.user.id],
        )
    ).fetchone()
    await audit(conn, m, "alert_channel.created", channel_id=channel["id"], kind=body.kind, name=body.name)
    # The key is shown once, here.
    return channel | ({"secret": f"whsec_{b64encode(key).decode()}"} if key else {})


@router.delete("/{channel_id}", status_code=204)
async def remove_channel(channel_id: UUID, m: CurrentMember, conn: Db):
    m.require("admin")
    gone = await (
        await conn.execute(
            "DELETE FROM alert_channels WHERE id = %s AND workspace_id = %s RETURNING kind, name",
            [channel_id, m.workspace_id],
        )
    ).fetchone()
    if gone is None:
        raise not_found("Alert channel")
    await audit(conn, m, "alert_channel.removed", channel_id=channel_id, **gone)


@router.post("/{channel_id}/test", status_code=202)
async def test_channel(channel_id: UUID, request: Request, m: CurrentMember, conn: Db):
    """Goes the same way as a real alert, but is tried only once. The list tells how it went."""
    m.require("admin")
    require_live_runs(request, m.user, LISTED)
    request.app.state.limits.alert_test.spend(m.workspace_id)
    added = await conn.execute(
        "INSERT INTO alert_outbox (channel_id, tries_left) SELECT id, 1 FROM alert_channels"
        " WHERE id = %s AND workspace_id = %s",
        [channel_id, m.workspace_id],
    )
    if added.rowcount == 0:
        raise not_found("Alert channel")
