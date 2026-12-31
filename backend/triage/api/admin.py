"""For whoever runs the site: accounts, workspaces and spending. It shows totals, never what is inside a
workspace. Every change is written down in the same transaction."""

import re
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from triage.auth import Db, SiteAdmin, User, log_as_site, new_reset_link, site_admin, verify_password
from triage.cursors import read_cursor, write_cursor
from triage.errors import ApiError, not_found
from triage.limits import spend_shared

# The check sits on the router, so that no route added later can be without it.
router = APIRouter(prefix="/api/admin", dependencies=[Depends(site_admin)])

Search = Annotated[str | None, Query(max_length=200)]
PageSize = Annotated[int, Query(ge=1, le=100)]


class AccountChanges(BaseModel):
    model_config = ConfigDict(extra="forbid")
    disabled: bool | None = None
    live_runs: bool | None = None
    password: str = Field(default="", max_length=256)  # for what gives access


class SiteWorkspaceChanges(BaseModel):
    ai_daily_cap_usd: Decimal | None = Field(default=None, ge=0, le=1000, decimal_places=2)
    ai_paused: bool | None = None
    password: str = Field(default="", max_length=256)  # for what allows more spending


class Again(BaseModel):
    """What can't be undone, gives access or allows more spending needs the password once more, in case
    someone else is at the keyboard."""

    password: str = Field(max_length=256)


async def _confirm(request: Request, conn: AsyncConnection, admin: User, password: str) -> None:
    # shortcut: keeps this request's connection while it hashes. Site admins are few; sign-ins can't do that.
    await spend_shared(request.app.state.pool, (request.app.state.limits.confirm, str(admin.id)))
    row = await (await conn.execute("SELECT password_hash FROM users WHERE id = %s", [admin.id])).fetchone()
    if not await verify_password(row["password_hash"], password):
        raise ApiError(403, "wrong_password", "That isn’t your password")


@router.get("/overview")
async def overview(request: Request, conn: Db):
    async def one(sql: str) -> dict:
        return await (await conn.execute(sql)).fetchone()

    beat = await one(
        "SELECT b.at, coalesce(b.at > now() - interval '1 minute', false) AS running, b.investigates,"
        " b.daily_cap_usd FROM (SELECT 1) x LEFT JOIN worker_beat b ON true"
    )
    waiting = await one(
        "SELECT count(*) AS waiting, min(not_before) AS waiting_since FROM investigations"
        " WHERE status = 'queued' AND not_before <= now()"
    )
    failed = await conn.execute(
        "SELECT i.id, i.finished_at AS at, i.reason, w.id AS workspace_id, w.name AS workspace"
        " FROM investigations i JOIN workspaces w ON w.id = i.workspace_id"
        " WHERE i.status = 'failed' AND i.finished_at > now() - interval '7 days'"
        " ORDER BY i.finished_at DESC LIMIT 20"
    )
    spent = await one(
        "SELECT coalesce(sum(cost_usd), 0) AS spent FROM investigations"
        " WHERE started_at >= date_trunc('day', now(), 'UTC')"
    )
    size = await one("SELECT pg_database_size(current_database()) AS bytes")
    limit = request.app.state.settings.database_limit_mb
    return {
        "worker": beat,
        "investigations": {**waiting, "failed": await failed.fetchall()},
        "spent_today_usd": spent["spent"],
        "database": {**size, "limit_bytes": limit and limit * 1024 * 1024},
        "accounts": await one(
            "SELECT count(*) AS total, count(*) FILTER (WHERE created_at > now() - interval '7 days') AS new,"
            " count(disabled_at) AS disabled FROM users WHERE NOT is_visitor"
        ),
        "workspaces": (await one("SELECT count(*) AS n FROM workspaces WHERE NOT is_demo"))["n"],
        "live_runs_open": request.app.state.settings.live_runs_open,
    }


async def _page(conn, sql: str, text: str, q: str | None, cursor: str | None, limit: int):
    """Newest first. `sql` ends before its WHERE and calls the table x."""
    where, args = ["true"], []
    if q:
        # shortcut: reads every row, quick for thousands. Past that, index the text.
        where.append(f"{text} ILIKE ALL (%s)")
        args.append([f"%{re.sub(r'([\\%_])', r'\\\1', word)}%" for word in q.split()])
    if cursor:
        where.append("(x.created_at, x.id) < (%s, %s)")
        args += read_cursor(cursor)
    rows = await (
        await conn.execute(
            f"{sql} WHERE {' AND '.join(where)} ORDER BY x.created_at DESC, x.id DESC LIMIT %s",
            [*args, limit + 1],
        )
    ).fetchall()
    page = rows[:limit]
    last = page[-1] if len(rows) > limit else None
    return page, last and write_cursor(last["created_at"], last["id"])


_ACCOUNTS = (
    "SELECT x.id, x.name, x.email, x.created_at, x.last_seen_at, x.disabled_at, x.is_visitor,"
    " x.is_site_admin, x.live_runs,"
    " (SELECT count(*) FROM memberships m WHERE m.user_id = x.id) AS workspace_count FROM users x"
)


@router.get("/users")
async def list_users(conn: Db, q: Search = None, cursor: str | None = None, limit: PageSize = 50):
    page, after = await _page(conn, _ACCOUNTS, "x.name || ' ' || x.email", q, cursor, limit)
    return {"users": page, "next_cursor": after}


@router.get("/users/{user_id}")
async def get_user(user_id: UUID, conn: Db):
    user = await (await conn.execute(f"{_ACCOUNTS} WHERE x.id = %s", [user_id])).fetchone()
    if user is None:
        raise not_found("Account")
    workspaces = await conn.execute(
        "SELECT w.id, w.name, m.role::text AS role,"
        " (SELECT count(*) FROM memberships o WHERE o.workspace_id = w.id) AS members"
        " FROM memberships m JOIN workspaces w ON w.id = m.workspace_id WHERE m.user_id = %s ORDER BY w.name",
        [user_id],
    )
    more = await (
        await conn.execute(
            "SELECT (SELECT count(*) FROM sessions WHERE user_id = %(id)s AND expires_at > now())"
            " AS sessions,"
            " (SELECT expires_at FROM password_resets WHERE user_id = %(id)s AND expires_at > now())"
            " AS reset_expires_at",
            {"id": user_id},
        )
    ).fetchone()
    return {**user, **more, "workspaces": await workspaces.fetchall()}


async def _account(conn, user_id: UUID) -> dict:
    """The account, held until this request ends. Nothing here applies to the demo's visitor."""
    row = await (
        await conn.execute(
            "SELECT id, email, name, is_visitor, is_site_admin, live_runs, disabled_at FROM users"
            " WHERE id = %s FOR UPDATE",
            [user_id],
        )
    ).fetchone()
    if row is None:
        raise not_found("Account")
    if row["is_visitor"]:
        raise ApiError(
            409, "protected", "Everyone who opens the demo shares this account, so it stays as it is"
        )
    return row


def _not_a_site_admin(account: dict) -> None:
    """So that nobody locks themselves out, and one stolen session can't throw out the others."""
    if account["is_site_admin"]:
        raise ApiError(409, "protected", "A site admin’s account can only be changed from the command line")


@router.patch("/users/{user_id}")
async def update_user(user_id: UUID, body: AccountChanges, request: Request, admin: SiteAdmin, conn: Db):
    if body.live_runs or body.disabled is False:
        await _confirm(request, conn, admin, body.password)
    account = await _account(conn, user_id)
    if body.disabled is not None and body.disabled != (account["disabled_at"] is not None):
        _not_a_site_admin(account)
        await conn.execute(
            "UPDATE users SET disabled_at = CASE WHEN %s THEN now() END WHERE id = %s",
            [body.disabled, user_id],
        )
        if body.disabled:
            await conn.execute("DELETE FROM sessions WHERE user_id = %s", [user_id])
            await conn.execute("DELETE FROM password_resets WHERE user_id = %s", [user_id])
            await _revoke_tokens(conn, user_id)
        action = "user.disabled" if body.disabled else "user.enabled"
        await log_as_site(conn, admin.email, action, account["email"])
    if body.live_runs is not None and body.live_runs != account["live_runs"]:
        await conn.execute("UPDATE users SET live_runs = %s WHERE id = %s", [body.live_runs, user_id])
        if not body.live_runs:
            await _revoke_tokens(conn, user_id)
        action = "user.live_runs_on" if body.live_runs else "user.live_runs_off"
        await log_as_site(conn, admin.email, action, account["email"])
    return await get_user(user_id, conn)


async def _revoke_tokens(conn: AsyncConnection, user_id: UUID) -> None:
    """Whoever made a token may have kept a copy, and could go on filling the database with it."""
    revoked = await conn.execute(
        "UPDATE ingest_tokens SET revoked_at = now() WHERE created_by = %s AND revoked_at IS NULL"
        " RETURNING workspace_id, name",
        [user_id],
    )
    for token in await revoked.fetchall():
        await _tell_workspace(conn, token["workspace_id"], "site.token_revoked", name=token["name"])


@router.post("/users/{user_id}/sign-out", status_code=204)
async def sign_out_everywhere(user_id: UUID, admin: SiteAdmin, conn: Db):
    account = await _account(conn, user_id)
    if user_id != admin.id:
        _not_a_site_admin(account)
    await conn.execute("DELETE FROM sessions WHERE user_id = %s", [user_id])
    await log_as_site(conn, admin.email, "user.signed_out", account["email"])


@router.post("/users/{user_id}/reset-link", status_code=201)
async def create_reset_link(user_id: UUID, body: Again, request: Request, admin: SiteAdmin, conn: Db):
    """Shown once, here; only its hash is stored. The old password works until the link is used."""
    await _confirm(request, conn, admin, body.password)
    account = await _account(conn, user_id)
    if user_id != admin.id:
        _not_a_site_admin(account)
    if account["disabled_at"]:
        raise ApiError(409, "account_disabled", "This account is turned off. Turn it on first")
    await log_as_site(conn, admin.email, "user.reset_link", account["email"])
    return await new_reset_link(conn, user_id)


@router.post("/users/{user_id}/delete", status_code=204)
async def delete_user(user_id: UUID, body: Again, request: Request, admin: SiteAdmin, conn: Db):
    """Workspaces that nobody else is in go along. One that others use must not end up without an owner."""
    await _confirm(request, conn, admin, body.password)
    account = await _account(conn, user_id)
    _not_a_site_admin(account)
    mine = "SELECT workspace_id FROM memberships WHERE user_id = %s"
    # Held first and counted after: the last other owner may be leaving at this moment.
    await conn.execute(
        f"SELECT 1 FROM workspaces WHERE id IN ({mine}) ORDER BY id FOR UPDATE",
        [user_id],
    )
    workspaces = await (
        await conn.execute(
            "SELECT w.id, w.name, count(*) AS members, count(*) FILTER (WHERE m.role = 'owner'"
            " AND m.user_id <> %s) AS other_owners FROM workspaces w JOIN memberships m"
            f" ON m.workspace_id = w.id WHERE w.id IN ({mine}) GROUP BY w.id ORDER BY w.name",
            [user_id, user_id],
        )
    ).fetchall()
    shared = [w for w in workspaces if w["members"] > 1]
    if stranded := [f"“{w['name']}”" for w in shared if w["other_owners"] == 0]:
        raise ApiError(
            409,
            "last_owner",
            f"Others use {', '.join(stranded)}, which would be left without an owner."
            " Someone there must become an owner first",
        )
    await _revoke_tokens(conn, user_id)
    for w in shared:
        await _tell_workspace(conn, w["id"], "site.account_deleted", name=account["name"])
    alone = [w for w in workspaces if w["members"] == 1]
    await conn.execute("DELETE FROM workspaces WHERE id = ANY(%s)", [[w["id"] for w in alone]])
    await conn.execute("DELETE FROM users WHERE id = %s", [user_id])
    names = [w["name"] for w in alone]
    await log_as_site(conn, admin.email, "user.deleted", account["email"], workspaces=names)


async def _tell_workspace(conn, workspace_id: UUID, action: str, **detail) -> None:
    """What was done to a workspace from outside, for its own admins to see. It doesn't say by whom."""
    await conn.execute(
        "INSERT INTO audit_log (workspace_id, action, detail) VALUES (%s, %s, %s)",
        [workspace_id, action, Jsonb({k: str(v) for k, v in detail.items()})],
    )


# shortcut: counts the stored records each time, a fraction of a second for a hundred thousand. With many
# millions, keep a count per workspace instead.
_WORKSPACES = (
    "SELECT x.id, x.name, x.created_at, x.is_demo, x.ai_daily_cap_usd, x.ai_paused,"
    " (SELECT count(*) FROM memberships m WHERE m.workspace_id = x.id) AS members,"
    " (SELECT coalesce(jsonb_agg(jsonb_build_object('id', u.id, 'name', u.name, 'email', u.email)"
    " ORDER BY u.name), '[]') FROM memberships m JOIN users u ON u.id = m.user_id"
    " WHERE m.workspace_id = x.id AND m.role = 'owner') AS owners,"
    " (SELECT count(*) FROM spans t WHERE t.workspace_id = x.id)"
    " + (SELECT count(*) FROM logs t WHERE t.workspace_id = x.id)"
    " + (SELECT count(*) FROM changes t WHERE t.workspace_id = x.id) AS records,"
    " (SELECT count(*) FROM incidents i WHERE i.workspace_id = x.id) AS incidents,"
    " (SELECT coalesce(sum(cost_usd), 0) FROM investigations i WHERE i.workspace_id = x.id"
    " AND i.started_at > now() - interval '30 days') AS spent_usd FROM workspaces x"
)


@router.get("/workspaces")
async def list_workspaces(conn: Db, q: Search = None, cursor: str | None = None, limit: PageSize = 50):
    page, after = await _page(conn, _WORKSPACES, "x.name", q, cursor, limit)
    return {"workspaces": page, "next_cursor": after}


@router.get("/workspaces/{workspace_id}")
async def get_site_workspace(workspace_id: UUID, conn: Db):
    row = await (await conn.execute(f"{_WORKSPACES} WHERE x.id = %s", [workspace_id])).fetchone()
    if row is None:
        raise not_found("Workspace")
    return row


async def _workspace(conn, workspace_id: UUID) -> dict:
    row = await (
        await conn.execute(
            "SELECT id, name, is_demo, ai_daily_cap_usd, ai_paused FROM workspaces WHERE id = %s FOR UPDATE",
            [workspace_id],
        )
    ).fetchone()
    if row is None:
        raise not_found("Workspace")
    if row["is_demo"]:
        raise ApiError(409, "protected", "The demo stays as it is, for everyone who opens it")
    return row


@router.patch("/workspaces/{workspace_id}")
async def update_site_workspace(
    workspace_id: UUID, body: SiteWorkspaceChanges, request: Request, admin: SiteAdmin, conn: Db
):
    now = await _workspace(conn, workspace_id)
    wanted = body.model_dump(exclude_none=True, exclude={"password"})
    changes = {k: v for k, v in wanted.items() if v != now[k]}
    if changes.get("ai_paused") is False or changes.get("ai_daily_cap_usd", 0) > now["ai_daily_cap_usd"]:
        await _confirm(request, conn, admin, body.password)
    if changes:
        # Column names come from the model's fixed fields, never from the request.
        await conn.execute(
            f"UPDATE workspaces SET {', '.join(f'{k} = %s' for k in changes)} WHERE id = %s",
            [*changes.values(), workspace_id],
        )
        await _tell_workspace(conn, workspace_id, "site.workspace_updated", **changes)
        said = {k: str(v) for k, v in changes.items()}
        await log_as_site(conn, admin.email, "workspace.updated", now["name"], **said)
    return await get_site_workspace(workspace_id, conn)


@router.post("/workspaces/{workspace_id}/delete", status_code=204)
async def delete_workspace(workspace_id: UUID, body: Again, request: Request, admin: SiteAdmin, conn: Db):
    await _confirm(request, conn, admin, body.password)
    workspace = await _workspace(conn, workspace_id)
    await conn.execute("DELETE FROM workspaces WHERE id = %s", [workspace_id])
    await log_as_site(conn, admin.email, "workspace.deleted", workspace["name"])


@router.get("/history")
async def history(conn: Db, cursor: int | None = None, limit: PageSize = 50):
    """What site admins did, newest first. Nothing in the app changes or deletes an entry."""
    rows = await (
        await conn.execute(
            "SELECT id, at, actor, action, target, detail FROM site_admin_log"
            " WHERE %s::bigint IS NULL OR id < %s ORDER BY id DESC LIMIT %s",
            [cursor, cursor, limit + 1],
        )
    ).fetchall()
    page = rows[:limit]
    return {"entries": page, "next_cursor": page[-1]["id"] if len(rows) > limit else None}
