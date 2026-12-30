"""How often a caller may do something, against password guessing and floods."""

import time
from collections import Counter
from dataclasses import dataclass, field
from functools import partial
from ipaddress import ip_address, ip_network
from math import ceil

from fastapi import Request
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from triage.errors import ApiError


class Limit:
    """At most `most` for each key in every stretch of `seconds`.

    shortcut: counted in memory, so each process counts for itself and starts again when it restarts. What has
    to hold on a host that runs several is a SharedLimit.
    """

    def __init__(self, most: int, seconds: int):
        self.most, self.seconds = most, seconds
        self._stretch, self._used = 0, Counter()

    def wait(self, key, amount: int = 1) -> int:
        """Count it and return 0, or return how many seconds are left until it is allowed again."""
        stretch, into = divmod(time.time(), self.seconds)
        if stretch != self._stretch:
            self._stretch, self._used = stretch, Counter()
        if self._used[key] + amount > self.most:
            return ceil(self.seconds - into)
        self._used[key] += amount
        return 0

    def spend(self, key, amount: int = 1) -> None:
        if seconds := self.wait(key, amount):
            raise _too_many(seconds)


@dataclass
class SharedLimit:
    """The same, counted in the database for all processes together. Spent with spend_shared."""

    name: str
    most: int
    seconds: int

    async def wait(self, conn: AsyncConnection, key: str) -> int:
        now = time.time()
        ends_at = int(now // self.seconds + 1) * self.seconds
        row = await (
            await conn.execute(
                "INSERT INTO rate_limits AS r VALUES (%s, %s, 1) ON CONFLICT (key) DO UPDATE SET"
                " used = CASE WHEN r.ends_at = excluded.ends_at THEN r.used + 1 ELSE 1 END,"
                " ends_at = excluded.ends_at RETURNING used",
                [f"{self.name} {key}", ends_at],
            )
        ).fetchone()
        return ceil(ends_at - now) if row["used"] > self.most else 0


async def spend_shared(pool: AsyncConnectionPool, *wanted: tuple[SharedLimit, str]) -> None:
    """Count one against each in turn, up to the first that is used up."""
    seconds = 0
    async with pool.connection() as conn:
        for shared, key in wanted:
            if seconds := await shared.wait(conn, key):
                break
        # Last, and without waiting for anyone, so that two of these can't block each other.
        await conn.execute(
            "DELETE FROM rate_limits WHERE key IN"
            " (SELECT key FROM rate_limits WHERE ends_at <= %s LIMIT 100 FOR UPDATE SKIP LOCKED)",
            [int(time.time())],
        )
    if seconds:
        raise _too_many(seconds)


def _too_many(seconds: int) -> ApiError:
    again = f"{ceil(seconds / 60)} min" if seconds > 90 else f"{seconds} seconds"
    return ApiError(
        429, "too_many_requests", f"Too many requests. Try again in {again}", {"retry-after": str(seconds)}
    )


def limit(most: int, seconds: int) -> Limit:
    return field(default_factory=partial(Limit, most, seconds))


def shared(name: str, most: int, seconds: int) -> SharedLimit:
    return field(default_factory=partial(SharedLimit, name, most, seconds))


@dataclass
class Limits:
    # Many accounts from one place, one account from one place, and one from many places. The last is high,
    # because whoever uses it up also keeps the owner of the account out.
    login_address: SharedLimit = shared("login_address", 60, 900)
    login_pair: SharedLimit = shared("login_pair", 20, 900)
    login_account: SharedLimit = shared("login_account", 100, 900)
    signup: SharedLimit = shared("signup", 20, 3600)
    # A site admin's password, asked again before what can't be undone.
    confirm: SharedLimit = shared("confirm", 30, 900)
    demo: Limit = limit(300, 3600)
    alert_test: Limit = limit(20, 3600)
    # Everything a signed-in person changes, for each of them.
    writes: Limit = limit(300, 3600)
    # For each workspace. The sample shop sends about 1,000 requests and 5,000 records a minute.
    ingest_requests: Limit = limit(5_000, 60)
    ingest_records: Limit = limit(200_000, 60)


def address(request: Request) -> str:
    """Who is calling. Behind proxies of our own, the last ones in X-Forwarded-For are theirs to write and
    everything before is the caller's."""
    peer = request.client.host if request.client else ""
    hops = request.app.state.settings.proxy_hops
    forwarded = ",".join(request.headers.getlist("x-forwarded-for")).split(",")
    found = forwarded[-hops].strip() if 0 < hops <= len(forwarded) else peer
    try:
        ip = ip_address(found)
    except ValueError:
        return peer
    ip = getattr(ip, "ipv4_mapped", None) or ip
    # One caller usually holds a whole /64 of IPv6.
    return str(ip_network((ip, 64), strict=False) if ip.version == 6 else ip)
