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
    # Addresses aren't checked by email, so whoever signed up with a listed one would get what it may do.
    if body.email.lower() in (request.app.state.settings.live_run_emails or ()):
        raise _taken()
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
            await conn.execute("SELECT id, email, name, password_hash FROM users WHERE email = %s", [email])
        ).fetchone()
    if not await verify_password(row["password_hash"] if row else None, body.password):
        raise ApiError(401, "invalid_credentials", "Email or password is wrong")
    async with pool.connection() as conn:
        await start_session(conn, response, request, row["id"])
    return {"user": {k: row[k] for k in ("id", "email", "name")}}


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
