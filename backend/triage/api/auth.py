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
from triage.errors import ApiError
from triage.limits import address

router = APIRouter(prefix="/api")


class Signup(BaseModel):
    email: EmailStr
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    password: str = Field(min_length=10, max_length=256)


class Login(BaseModel):
    email: EmailStr
    password: str = Field(max_length=256)


@router.post("/auth/signup", status_code=201)
async def signup(body: Signup, request: Request, response: Response):
    request.app.state.limits.signup.spend(address(request))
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
        raise ApiError(409, "email_taken", "An account with this email already exists") from None
    return {"user": user}


@router.post("/auth/login")
async def login(body: Login, request: Request, response: Response):
    email, pool = body.email.lower(), request.app.state.pool
    request.app.state.limits.login_address.spend(address(request))
    request.app.state.limits.login_account.spend(email)
    async with pool.connection() as conn:
        row = await (
            await conn.execute("SELECT id, email, name, password_hash FROM users WHERE email = %s", [email])
        ).fetchone()
    if not await verify_password(row["password_hash"] if row else None, body.password):
        raise ApiError(401, "invalid_credentials", "Email or password is wrong")
    async with pool.connection() as conn:
        await start_session(conn, response, request, row["id"])
    return {"user": {k: row[k] for k in ("id", "email", "name")}}


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, response: Response, conn: Db):
    if token := request.cookies.get(SESSION_COOKIE):
        await conn.execute("DELETE FROM sessions WHERE token_hash = %s", [token_hash(token)])
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/me")
async def me(user: CurrentUser, conn: Db):
    workspaces = await (
        await conn.execute(
            "SELECT w.id, w.name, m.role::text AS role, w.is_demo FROM memberships m"
            " JOIN workspaces w ON w.id = m.workspace_id WHERE m.user_id = %s ORDER BY w.name",
            [user.id],
        )
    ).fetchall()
    return {"user": user, "workspaces": workspaces}
