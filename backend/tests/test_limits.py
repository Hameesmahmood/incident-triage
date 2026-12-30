import asyncio
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from fastapi import Request

from tests.telemetry import Telemetry
from triage import auth
from triage.config import Settings
from triage.errors import ApiError
from triage.limits import Limit, Limits, SharedLimit, address, spend_shared


@pytest.fixture
def limits(app):
    """Fresh limits the test can lower, and room for a reverse proxy in front."""
    original = app.state.settings, app.state.limits
    app.state.limits = Limits()
    yield app.state.limits
    app.state.settings, app.state.limits = original


def _login(client, email="a@example.com", password="nope nope 1", **headers):  # noqa: S107
    return client().post("/api/auth/login", json={"email": email, "password": password}, headers=headers)


async def test_guessing_one_accounts_password_is_stopped(app, client, limits):
    account = {"email": "a@example.com", "name": "A", "password": "correct horse 1"}
    await client().post("/api/auth/signup", json=account)
    app.state.settings = replace(app.state.settings, proxy_hops=1)
    limits.login_pair.most, limits.login_account.most = 3, 5
    assert [(await _login(client)).status_code for _ in range(3)] == [401] * 3
    # Refused even with the right password, or the refusal would say which guess was right.
    r = await _login(client, "A@Example.com", "correct horse 1")
    assert (r.status_code, r.json()["error"]["type"]) == (429, "too_many_requests")
    assert 0 < int(r.headers["retry-after"]) <= limits.login_pair.seconds
    assert (await _login(client, "b@example.com")).status_code == 401  # others aren't held up

    # The owner of the account isn't locked out from elsewhere, until many places together try it too often.
    async def elsewhere(n: int, password: str) -> int:
        headers = {"x-forwarded-for": f"198.51.100.{n}"}
        return (await _login(client, "a@example.com", password, **headers)).status_code

    assert await elsewhere(1, "correct horse 1") == 200
    assert [await elsewhere(n, "wrong again") for n in (2, 3)] == [401, 429]


async def test_one_address_can_not_try_many_accounts(app, client, limits):
    limits.login_address.most = 2
    app.state.settings = replace(app.state.settings, proxy_hops=1)

    async def attempt(n: int, forwarded: str) -> int:
        return (await _login(client, f"{n}@example.com", **{"x-forwarded-for": forwarded})).status_code

    assert [await attempt(n, "203.0.113.7") for n in range(3)] == [401, 401, 429]
    # What a caller writes in the header itself comes before what our own proxy adds.
    assert await attempt(3, "198.51.100.1, 203.0.113.7") == 429
    assert await attempt(4, "198.51.100.1") == 401
    # A network usually has at least a /64 of IPv6 addresses to itself.
    assert [await attempt(n, f"2001:db8:0:1::{n}") for n in (5, 6, 7)] == [401, 401, 429]


async def test_several_processes_count_sign_ins_and_sign_ups_together(app, client, limits):
    body = {"name": "A", "password": "correct horse 1"}
    codes = []
    for n in range(3):
        app.state.limits = Limits()  # as another process has
        app.state.limits.login_pair.most, app.state.limits.signup.most = 2, 2
        up = await client().post("/api/auth/signup", json={"email": f"{n}@example.org", **body})
        codes.append(((await _login(client)).status_code, up.status_code))
    assert codes == [(401, 201), (401, 201), (429, 429)]


async def test_a_shared_limit_starts_again_and_leaves_nothing_behind(app, monkeypatch):
    clock = [1200.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    one = SharedLimit("test", 1, 60)
    await spend_shared(app.state.pool, (one, "a"))
    with pytest.raises(ApiError):
        await spend_shared(app.state.pool, (one, "a"))
    clock[0] += 60
    await spend_shared(app.state.pool, (one, "b"))
    async with app.state.pool.connection() as conn:
        rows = await (await conn.execute("SELECT key FROM rate_limits")).fetchall()
    assert [r["key"] for r in rows] == ["test b"]


def _from(app, hops: int, peer: str = "192.0.2.1", **headers) -> str:
    app.state.settings = replace(app.state.settings, proxy_hops=hops)
    raw = [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()]
    return address(Request({"type": "http", "app": app, "headers": raw, "client": (peer, 1)}))


def test_a_caller_does_not_choose_the_address_they_are_counted_by(app, limits):
    assert _from(app, 1, x_forwarded_for="198.51.100.9, 203.0.113.7") == "203.0.113.7"
    assert _from(app, 0, x_forwarded_for="203.0.113.7") == "192.0.2.1"
    # Not an address at all: long made-up ones would fill the database.
    assert _from(app, 1, x_forwarded_for="x" * 5000) == "192.0.2.1"
    assert _from(app, 1, x_forwarded_for="::ffff:198.51.100.4") == "198.51.100.4"


async def test_bodies_and_changes_have_limits(client, signed_up, limits):
    ada = await signed_up()
    big = {"email": "a@example.com", "password": "x" * 300_000}
    assert (await client().post("/api/auth/login", json=big)).status_code == 413

    async def unknown_length():
        for _ in range(5):
            yield b"x" * 100_000

    r = await client().post("/api/auth/login", content=unknown_length())
    assert (r.status_code, r.json()["error"]["type"]) == (413, "too_large")
    limits.writes.most = 2
    codes = [(await ada.post("/api/workspaces", json={"name": f"{n}"})).status_code for n in range(3)]
    assert codes == [201, 201, 429]
    assert (await ada.get("/api/me")).status_code == 200


async def test_accounts_and_telemetry_have_limits_too(client, shop, limits):
    limits.signup.most = 2  # the shop's owner was the first
    body = {"name": "A", "password": "correct horse 1"}
    codes = [
        (await client().post("/api/auth/signup", json={"email": f"{n}@example.org", **body})).status_code
        for n in range(2)
    ]
    assert codes == [201, 429]

    limits.ingest_records.most = 3
    t = Telemetry()
    for _ in range(3):
        t.span(datetime.now(UTC))
    await t.send(shop)
    t.span(datetime.now(UTC))
    r = await shop.post("/v1/traces", content=t.spans.SerializeToString(), headers=shop.otlp)
    assert r.status_code == 429 and r.headers["retry-after"]
    limits.ingest_requests.most = 0
    assert (await shop.post("/v1/logs", content=b"", headers=shop.otlp)).status_code == 429


def test_a_limit_starts_again_after_its_time(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    limit = Limit(1, 60)
    assert limit.wait("a") == 0
    assert 0 < limit.wait("a") <= 60
    clock[0] += 60
    assert limit.wait("a") == 0


async def test_a_rush_of_sign_ins_leaves_the_app_working(app, client, signed_up, monkeypatch):
    member = await signed_up()
    counting, finish = threading.Lock(), threading.Event()
    running = most = 0

    class Slow:
        def verify(self, *_):
            nonlocal running, most
            with counting:
                running += 1
                most = max(most, running)
            finish.wait(10)
            with counting:
                running -= 1
            return False

    monkeypatch.setattr(auth, "_hasher", Slow())
    rush = [asyncio.create_task(_login(client, f"{n}@example.com")) for n in range(20)]
    try:
        while running < 2:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
        # More sign-ins are waiting than the pool has connections.
        me = await asyncio.wait_for(member.get("/api/me"), 5)
        assert me.status_code == 200 and not any(t.done() for t in rush)
    finally:
        finish.set()
    assert [r.status_code for r in await asyncio.gather(*rush)] == [401] * 20
    assert most == 2


def test_a_public_host_without_a_list_gives_live_runs_to_nobody(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")
    monkeypatch.delenv("LIVE_RUN_EMAILS", raising=False)
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    assert Settings.from_env().live_run_emails == frozenset()
    monkeypatch.setenv("COOKIE_SECURE", "0")
    assert Settings.from_env().live_run_emails is None
    monkeypatch.setenv("LIVE_RUN_EMAILS", "A@example.com, ")
    assert Settings.from_env().live_run_emails == frozenset(["a@example.com"])


async def test_a_sign_in_that_waits_too_long_is_told_to_come_back(client, monkeypatch):
    monkeypatch.setattr(auth, "HASHING_WAIT", 0.05)
    monkeypatch.setattr(auth, "_hashing", asyncio.Semaphore(0))
    r = await _login(client, "ada@example.com")
    assert (r.status_code, r.json()["error"]["type"]) == (503, "busy")
