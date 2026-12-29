"""Passwords, sessions, and the dependencies every route uses to find the caller and their role."""

import asyncio
import hashlib
import secrets
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import Depends, Request, Response
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from triage.errors import ApiError, not_found

SESSION_COOKIE = "session"
LIVE_RUNS_LISTED = "This demo only runs live investigations for listed accounts"
ROLES = ("viewer", "responder", "admin", "owner")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

_hasher = PasswordHasher()
# Verified against when the email is unknown, so a login takes the same time either way.
_DUMMY_HASH = _hasher.hash("not a real password")


# Each takes 64 MB while it runs, and the smallest hosts have 512.
_hashing = asyncio.Semaphore(2)
HASHING_WAIT = 10


async def _hashed[T](work: Callable[..., T], *args) -> T:
    """Argon2 is deliberately slow, so it runs in a thread, a few at a time. Don't hold a database connection
    while waiting for it: a rush of sign-ins would take them all."""
    try:
        async with asyncio.timeout(HASHING_WAIT):
            await _hashing.acquire()
    except TimeoutError:
        raise ApiError(
            503, "busy", "Too many people are signing in right now. Try again in a minute"
        ) from None
    try:
        return await asyncio.to_thread(work, *args)
    finally:
        _hashing.release()


async def hash_password(password: str) -> str:
    return await _hashed(_hasher.hash, password)


def _verify(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except VerificationError:
        return False


async def verify_password(password_hash: str | None, password: str) -> bool:
    return await _hashed(_verify, password_hash, password)


def new_token() -> tuple[str, bytes]:
    """A random token for the client and the hash we store; tokens are never stored in the clear."""
    token = secrets.token_urlsafe(32)
    return token, token_hash(token)


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def role_at_least(role: str, minimum: str) -> bool:
    return ROLES.index(role) >= ROLES.index(minimum)


async def db(request: Request) -> AsyncIterator[AsyncConnection]:
    # One connection and one transaction per request: committed on success, rolled back on error.
    async with request.app.state.pool.connection() as conn:
        yield conn


# "function" scope commits before the response is sent. The default ("request") commits after it, so a
# client could get its session cookie and use it before the session row exists.
Db = Annotated[AsyncConnection, Depends(db, scope="function")]


@dataclass(frozen=True)
class User:
    id: UUID
    email: str
    name: str
    is_visitor: bool


async def start_session(conn: AsyncConnection, response: Response, request: Request, user_id: UUID) -> None:
    settings = request.app.state.settings
    token, digest = new_token()
    await conn.execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (%s, %s, now() + %s)",
        [digest, user_id, timedelta(days=settings.session_days)],
    )
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_days * 86400,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


async def current_user(request: Request, conn: Db) -> User:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        row = await (
            await conn.execute(
                "SELECT u.id, u.email, u.name, u.is_visitor FROM sessions s JOIN users u ON u.id = s.user_id"
                " WHERE s.token_hash = %s AND s.expires_at > now()",
                [token_hash(token)],
            )
        ).fetchone()
        if row:
            # Every route that changes something needs the caller, so this one rule covers them all.
            if request.method not in SAFE_METHODS:
                if row["is_visitor"]:
                    raise ApiError(
                        403, "read_only", "This demo is read-only. Create an account to try it yourself"
                    )
                request.app.state.limits.writes.spend(row["id"])
            return User(**row)
    raise ApiError(401, "unauthenticated", "Sign in first")


CurrentUser = Annotated[User, Depends(current_user)]


@dataclass(frozen=True)
class Member:
    user: User
    workspace_id: UUID
    role: str

    def require(self, minimum: str) -> None:
        if not role_at_least(self.role, minimum):
            raise ApiError(403, "forbidden", f"This needs the {minimum} role or higher")


def require_listed(request: Request, user: User, message: str) -> None:
    """On the hosted demo anyone can sign up, so what costs money or space is kept to listed accounts."""
    allowed = request.app.state.settings.live_run_emails
    if allowed is not None and user.email not in allowed:
        raise ApiError(403, "forbidden", message)


async def member(ws: UUID, user: CurrentUser, conn: Db) -> Member:
    """The caller's membership of the workspace in the path. Outsiders get 404, not 403: ids leak nothing.
    Everyone may look at a demo workspace, without becoming a member that others see."""
    row = await (
        await conn.execute(
            "SELECT coalesce(m.role::text, 'viewer') AS role FROM workspaces w LEFT JOIN memberships m"
            " ON m.workspace_id = w.id AND m.user_id = %s"
            " WHERE w.id = %s AND (w.is_demo OR m.role IS NOT NULL)",
            [user.id, ws],
        )
    ).fetchone()
    if row is None:
        raise not_found("Workspace")
    return Member(user=user, workspace_id=ws, role=row["role"])


CurrentMember = Annotated[Member, Depends(member)]


async def audit(conn: AsyncConnection, m: Member, action: str, **detail) -> None:
    await conn.execute(
        "INSERT INTO audit_log (workspace_id, actor_id, action, detail) VALUES (%s, %s, %s, %s)",
        [m.workspace_id, m.user.id, action, Jsonb({k: str(v) for k, v in detail.items()})],
    )
