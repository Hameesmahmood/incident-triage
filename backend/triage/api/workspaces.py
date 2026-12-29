from datetime import timedelta
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, StringConstraints

from triage.auth import (
    LIVE_RUNS_LISTED,
    CurrentMember,
    CurrentUser,
    Db,
    audit,
    new_token,
    require_listed,
    role_at_least,
    token_hash,
)
from triage.errors import ApiError, not_found

router = APIRouter(prefix="/api")

INVITE_DAYS = 7
GrantableRole = Literal["viewer", "responder", "admin"]


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class NewWorkspace(BaseModel):
    name: Name


class WorkspaceChanges(BaseModel):
    name: Name | None = None
    ai_daily_cap_usd: Decimal | None = Field(default=None, ge=0, le=1000, decimal_places=2)
    auto_investigate: bool | None = None


class RoleChange(BaseModel):
    role: Literal["viewer", "responder", "admin", "owner"]


class NewInvite(BaseModel):
    role: GrantableRole


class InviteAcceptance(BaseModel):
    token: str = Field(max_length=100)


_WORKSPACE_COLUMNS = "id, name, ai_daily_cap_usd, auto_investigate, is_demo, created_at"


@router.post("/workspaces", status_code=201)
async def create_workspace(body: NewWorkspace, user: CurrentUser, conn: Db):
    ws = await (
        await conn.execute(
            f"INSERT INTO workspaces (name) VALUES (%s) RETURNING {_WORKSPACE_COLUMNS}",  # noqa: S608
            [body.name],
        )
    ).fetchone()
    await conn.execute(
        "INSERT INTO memberships (workspace_id, user_id, role) VALUES (%s, %s, 'owner')", [ws["id"], user.id]
    )
    return {**ws, "role": "owner"}


@router.get("/workspaces/{ws}")
async def get_workspace(m: CurrentMember, conn: Db):
    ws = await (
        await conn.execute(f"SELECT {_WORKSPACE_COLUMNS} FROM workspaces WHERE id = %s", [m.workspace_id])  # noqa: S608
    ).fetchone()
    return {**ws, "role": m.role}


@router.patch("/workspaces/{ws}")
async def update_workspace(body: WorkspaceChanges, request: Request, m: CurrentMember, conn: Db):
    m.require("admin")
    now = await get_workspace(m, conn)
    # The settings form sends every field. Only what differs is a change.
    changes = {k: v for k, v in body.model_dump(exclude_none=True).items() if v != now[k]}
    if changes.get("auto_investigate") or changes.get("ai_daily_cap_usd", 0) > now["ai_daily_cap_usd"]:
        require_listed(request, m.user, LIVE_RUNS_LISTED)
    if changes:
        # Column names come from the model's fixed fields, never from the request.
        sets = ", ".join(f"{k} = %s" for k in changes)
        await conn.execute(
            f"UPDATE workspaces SET {sets} WHERE id = %s",  # noqa: S608
            [*changes.values(), m.workspace_id],
        )
        await audit(conn, m, "workspace.updated", **changes)
    return await get_workspace(m, conn)


@router.get("/workspaces/{ws}/audit-log")
async def read_audit_log(
    m: CurrentMember,
    conn: Db,
    cursor: int | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    """Who changed people, access and settings, newest first."""
    m.require("admin")
    rows = await (
        await conn.execute(
            "SELECT a.id, a.created_at AS at, a.actor_id, u.name AS actor, a.action, a.detail,"
            " t.name AS member FROM audit_log a LEFT JOIN users u ON u.id = a.actor_id"
            " LEFT JOIN users t ON t.id = (a.detail ->> 'user_id')::uuid"
            " WHERE a.workspace_id = %s AND (%s::bigint IS NULL OR a.id < %s) ORDER BY a.id DESC LIMIT %s",
            [m.workspace_id, cursor, cursor, limit + 1],
        )
    ).fetchall()
    page = rows[:limit]
    return {"entries": page, "next_cursor": page[-1]["id"] if len(rows) > limit else None}


@router.get("/workspaces/{ws}/members")
async def list_members(m: CurrentMember, conn: Db):
    """Addresses are for those who manage people. The rest see names, and their own."""
    return await (
        await conn.execute(
            "SELECT u.id, CASE WHEN %s OR u.id = %s THEN u.email END AS email, u.name,"
            " ms.role::text AS role, ms.created_at AS joined_at"
            " FROM memberships ms JOIN users u ON u.id = ms.user_id WHERE ms.workspace_id = %s"
            " ORDER BY array_position(enum_range(NULL::member_role), ms.role) DESC, u.name",
            [role_at_least(m.role, "admin"), m.user.id, m.workspace_id],
        )
    ).fetchall()


async def _target_role(conn, m, user_id: UUID) -> str:
    # Lock the workspace first so membership changes in it run one at a time. Locking only the target's
    # row would let two owners demote each other at once, each seeing the other still an owner.
    await conn.execute("SELECT 1 FROM workspaces WHERE id = %s FOR UPDATE", [m.workspace_id])
    row = await (
        await conn.execute(
            "SELECT role::text FROM memberships WHERE workspace_id = %s AND user_id = %s FOR UPDATE",
            [m.workspace_id, user_id],
        )
    ).fetchone()
    if row is None:
        raise not_found("Member")
    return row["role"]


async def _ensure_another_owner(conn, m, user_id: UUID) -> None:
    others = await (
        await conn.execute(
            "SELECT count(*) AS n FROM memberships"
            " WHERE workspace_id = %s AND role = 'owner' AND user_id <> %s",
            [m.workspace_id, user_id],
        )
    ).fetchone()
    if others["n"] == 0:
        raise ApiError(409, "last_owner", "A workspace needs at least one owner")


def _may_manage(actor: str, target: str, new: str | None = None) -> bool:
    """Admins manage responders and viewers; only owners touch admins and owners."""
    if actor == "owner":
        return True
    return (
        actor == "admin"
        and not role_at_least(target, "admin")
        and (new is None or not role_at_least(new, "admin"))
    )


@router.patch("/workspaces/{ws}/members/{user_id}")
async def change_role(user_id: UUID, body: RoleChange, m: CurrentMember, conn: Db):
    m.require("admin")
    current = await _target_role(conn, m, user_id)
    if not _may_manage(m.role, current, body.role):
        raise ApiError(403, "forbidden", "Only owners can grant or change the admin and owner roles")
    if current == "owner" and body.role != "owner":
        await _ensure_another_owner(conn, m, user_id)
    await conn.execute(
        "UPDATE memberships SET role = %s WHERE workspace_id = %s AND user_id = %s",
        [body.role, m.workspace_id, user_id],
    )
    await audit(conn, m, "member.role_changed", user_id=user_id, old=current, new=body.role)
    return {"user_id": user_id, "role": body.role}


@router.delete("/workspaces/{ws}/members/{user_id}", status_code=204)
async def remove_member(user_id: UUID, m: CurrentMember, conn: Db):
    current = await _target_role(conn, m, user_id)
    if user_id != m.user.id:
        m.require("admin")
        if not _may_manage(m.role, current):
            raise ApiError(403, "forbidden", "Only owners can remove admins and owners")
    if current == "owner":
        await _ensure_another_owner(conn, m, user_id)
    await conn.execute(
        "DELETE FROM memberships WHERE workspace_id = %s AND user_id = %s", [m.workspace_id, user_id]
    )
    await audit(conn, m, "member.removed", user_id=user_id, role=current)


@router.post("/workspaces/{ws}/invites", status_code=201)
async def create_invite(body: NewInvite, m: CurrentMember, conn: Db):
    m.require("admin")
    if not _may_manage(m.role, "viewer", body.role):
        raise ApiError(403, "forbidden", "Only owners can invite admins")
    token, digest = new_token()
    invite = await (
        await conn.execute(
            "INSERT INTO invites (workspace_id, token_hash, role, created_by, expires_at)"
            " VALUES (%s, %s, %s, %s, now() + %s) RETURNING id, role::text AS role, expires_at",
            [m.workspace_id, digest, body.role, m.user.id, timedelta(days=INVITE_DAYS)],
        )
    ).fetchone()
    await audit(conn, m, "invite.created", invite_id=invite["id"], role=body.role)
    # The token is shown once, here; only its hash is stored.
    return {**invite, "token": token}


@router.get("/workspaces/{ws}/invites")
async def list_invites(m: CurrentMember, conn: Db):
    m.require("admin")
    return await (
        await conn.execute(
            "SELECT i.id, i.role::text AS role, i.created_at, i.expires_at, u.name AS created_by"
            " FROM invites i JOIN users u ON u.id = i.created_by WHERE i.workspace_id = %s"
            " AND i.accepted_at IS NULL AND i.revoked_at IS NULL AND i.expires_at > now()"
            " ORDER BY i.created_at DESC",
            [m.workspace_id],
        )
    ).fetchall()


@router.delete("/workspaces/{ws}/invites/{invite_id}", status_code=204)
async def revoke_invite(invite_id: UUID, m: CurrentMember, conn: Db):
    m.require("admin")
    cur = await conn.execute(
        "UPDATE invites SET revoked_at = now() WHERE id = %s AND workspace_id = %s"
        " AND accepted_at IS NULL AND revoked_at IS NULL",
        [invite_id, m.workspace_id],
    )
    if cur.rowcount == 0:
        raise not_found("Invite")
    await audit(conn, m, "invite.revoked", invite_id=invite_id)


# The token travels in the body, not the path, so it doesn't end up in access logs.
@router.post("/invites/preview")
async def preview_invite(body: InviteAcceptance, user: CurrentUser, conn: Db):
    """What accepting would do. Holding the token is what lets someone see it."""
    invite = await (
        await conn.execute(
            "SELECT w.name AS workspace, i.role::text AS role, u.name AS invited_by FROM invites i"
            " JOIN workspaces w ON w.id = i.workspace_id JOIN users u ON u.id = i.created_by"
            " WHERE i.token_hash = %s AND i.accepted_at IS NULL AND i.revoked_at IS NULL"
            " AND i.expires_at > now()",
            [token_hash(body.token)],
        )
    ).fetchone()
    if invite is None:
        raise ApiError(404, "invite_invalid", "This invite link is invalid, used or expired")
    return invite


@router.post("/invites/accept")
async def accept_invite(body: InviteAcceptance, user: CurrentUser, conn: Db):
    invite = await (
        await conn.execute(
            "SELECT id, workspace_id, role::text AS role FROM invites WHERE token_hash = %s"
            " AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at > now() FOR UPDATE",
            [token_hash(body.token)],
        )
    ).fetchone()
    if invite is None:
        raise ApiError(404, "invite_invalid", "This invite link is invalid, used or expired")
    detail = Jsonb({"invite_id": str(invite["id"]), "role": invite["role"]})
    cur = await conn.execute(
        "INSERT INTO memberships (workspace_id, user_id, role) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
        [invite["workspace_id"], user.id, invite["role"]],
    )
    if cur.rowcount == 0:
        raise ApiError(409, "already_member", "You are already a member of this workspace")
    await conn.execute(
        "UPDATE invites SET accepted_by = %s, accepted_at = now() WHERE id = %s", [user.id, invite["id"]]
    )
    await conn.execute(
        "INSERT INTO audit_log (workspace_id, actor_id, action, detail)"
        " VALUES (%s, %s, 'invite.accepted', %s)",
        [invite["workspace_id"], user.id, detail],
    )
    return {"workspace_id": invite["workspace_id"], "role": invite["role"]}
