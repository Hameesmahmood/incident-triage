"""How often a caller may do something, against password guessing and floods."""

import time
from collections import Counter
from dataclasses import dataclass, field
from functools import partial
from ipaddress import ip_address, ip_network
from math import ceil

from fastapi import Request

from triage.errors import ApiError


class Limit:
    """At most `most` for each key in every stretch of `seconds`.

    shortcut: counted in memory, so each process counts for itself and starts again when it restarts. Move it
    to Postgres when the api runs as more than one process.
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
            again = f"{ceil(seconds / 60)} min" if seconds > 90 else f"{seconds} seconds"
            raise ApiError(
                429,
                "too_many_requests",
                f"Too many attempts. Try again in {again}",
                {"retry-after": str(seconds)},
            )


def limit(most: int, seconds: int) -> Limit:
    return field(default_factory=partial(Limit, most, seconds))


@dataclass
class Limits:
    # Both, because either alone is easy to get round: many accounts from one place, or one from many.
    login_address: Limit = limit(60, 900)
    login_account: Limit = limit(20, 900)
    signup: Limit = limit(20, 3600)
    demo: Limit = limit(300, 3600)
    alert_test: Limit = limit(20, 3600)
    # For each workspace. The sample shop sends about 1,000 requests and 5,000 records a minute.
    ingest_requests: Limit = limit(5_000, 60)
    ingest_records: Limit = limit(200_000, 60)


def address(request: Request) -> str:
    """Who is calling. Behind proxies of our own, the last ones in X-Forwarded-For are theirs to write and
    everything before is the caller's."""
    found = request.client.host if request.client else ""
    hops = request.app.state.settings.proxy_hops
    forwarded = ",".join(request.headers.getlist("x-forwarded-for")).split(",")
    if hops and len(forwarded) >= hops:
        found = forwarded[-hops].strip()
    try:
        ip = ip_address(found)
    except ValueError:
        return found
    # One caller usually holds a whole /64 of IPv6.
    return str(ip_network((ip, 64), strict=False)) if ip.version == 6 else found
