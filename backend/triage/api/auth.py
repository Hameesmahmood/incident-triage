from typing import Annotated

from fastapi import APIRouter, Request, Response
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, EmailStr, Field, StringConstraints

from triage.auth import (
    SESSION_COOKIE,
    CurrentUser,
    Db,
    hash_password,
    start_session,
    token_hash,
    verify_password,
)
from triage.errors import ApiError, not_found
from triage.limits import address, spend_shared

router = APIRouter(prefix="/api")


class Signup(BaseModel):
    email: EmailStr
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    password: str = Field(min_length=10, max_length=256)


class NewPassword(BaseModel):
    token: str = Field(max_length=100)
    password: str = Field(min_length=10, max_length=256)


class Login(BaseModel):
    email: EmailStr
    password: str = Field(max_length=256)


def _taken() -> ApiError:
    return ApiError(409, "email_taken", "An account with this email already exists")


@router.post("/auth/signup", status_code=201)
async def signup(body: Signup, request: Request, response: Response):
    state = request.app.state
    await spend_shared(state.pool, (state.limits.signup, address(request)))
    password_hash = await hash_password(body.password)
    try:
        async with request.app.state.pool.connection() as conn:
            user = await (
                await conn.execute(
                    "INSERT INTO users (email, name, password_hash) VALUES (%s, %s, %s)"
                    " RETURNING id, email, name",
                    [body.email.lower(), body.name, password_hash],
                )
            ).fetchone()
            await start_session(conn, response, request, user["id"])
    except UniqueViolation:
        raise _taken() from None
    return {"user": user}


@router.post("/auth/login")
async def login(body: Login, request: Request, response: Response):
    email, pool = body.email.lower(), request.app.state.pool
    limits, caller = request.app.state.limits, address(request)
    await spend_shared(
        pool,
        (limits.login_address, caller),
        (limits.login_pair, f"{email} {caller}"),
        (limits.login_account, email),
    )
    async with pool.connection() as conn:
        row = await (
            await conn.execute(
                "SELECT id, email, name, password_hash, disabled_at FROM users WHERE email = %s", [email]
            )
        ).fetchone()
    wrong = ApiError(401, "invalid_credentials", "Email or password is wrong")
    if not await verify_password(row["password_hash"] if row else None, body.password):
        raise wrong
    if row["disabled_at"]:
        raise ApiError(403, "account_disabled", "This account is turned off. Ask whoever runs this site")
    async with pool.connection() as conn:
        # Checking took a while. A reset or a site admin may have ended every session in the meantime.
        same = await conn.execute(
            "SELECT 1 FROM users WHERE id = %s AND password_hash = %s AND disabled_at IS NULL FOR SHARE",
            [row["id"], row["password_hash"]],
        )
        if await same.fetchone() is None:
            raise wrong
        await start_session(conn, response, request, row["id"])
    return {"user": {k: row[k] for k in ("id", "email", "name")}}


# The token travels in the body, not the path, so it doesn't end up in access logs.
@router.post("/auth/reset", status_code=204)
async def reset_password(body: NewPassword, request: Request):
    """Set a new password with a link from a site admin. It works once, and ends every session."""
    pool, digest = request.app.state.pool, token_hash(body.token)
    await spend_shared(pool, (request.app.state.limits.login_address, address(request)))
    find = "SELECT user_id FROM password_resets WHERE token_hash = %s AND expires_at > now()"
    invalid = ApiError(404, "reset_invalid", "This link is invalid, used or expired")
    async with pool.connection() as conn:
        if await (await conn.execute(find, [digest])).fetchone() is None:
            raise invalid
    password_hash = await hash_password(body.password)
    async with pool.connection() as conn:
        # The account first, as the site admin's routes do, so that the two can't block each other.
        user = await (
            await conn.execute(f"SELECT id FROM users WHERE id = ({find}) FOR UPDATE", [digest])  # noqa: S608
        ).fetchone()
        used = await conn.execute("DELETE FROM password_resets WHERE token_hash = %s", [digest])
        if user is None or used.rowcount == 0:
            raise invalid
        await conn.execute("UPDATE users SET password_hash = %s WHERE id = %s", [password_hash, user["id"]])
        await conn.execute("DELETE FROM sessions WHERE user_id = %s", [user["id"]])


_VISITOR = "SELECT id FROM users WHERE is_visitor"


@router.get("/auth/demo")
async def has_demo(conn: Db):
    return {"available": await (await conn.execute(_VISITOR)).fetchone() is not None}


@router.post("/auth/demo", status_code=204)
async def open_demo(request: Request, response: Response, conn: Db):
    """Sign in as the visitor, whom everyone shares and who can't change anything."""
    request.app.state.limits.demo.spend(address(request))
    visitor = await (await conn.execute(_VISITOR)).fetchone()
    if visitor is None:
        raise not_found("Demo")
    await start_session(conn, response, request, visitor["id"])


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, response: Response, conn: Db):
    if token := request.cookies.get(SESSION_COOKIE):
        await conn.execute("DELETE FROM sessions WHERE token_hash = %s", [token_hash(token)])
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/me")
async def me(user: CurrentUser, conn: Db):
    workspaces = await (
        await conn.execute(
            "SELECT w.id, w.name, coalesce(m.role::text, 'viewer') AS role, w.is_demo FROM workspaces w"
            " LEFT JOIN memberships m ON m.workspace_id = w.id AND m.user_id = %s"
            " WHERE w.is_demo OR m.role IS NOT NULL ORDER BY w.is_demo, w.name",
            [user.id],
        )
    ).fetchall()
    return {"user": user, "workspaces": workspaces}
