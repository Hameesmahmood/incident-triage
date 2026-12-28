"""The Lab against the shop's real control service, so the two can't drift apart."""

import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from psycopg import AsyncConnection
from shop import control

from tests.telemetry import Telemetry
from tests.test_incidents import join
from triage.api import lab
from triage.detector import detect_all


@pytest.fixture
async def connected(app, shop, database_url, monkeypatch):
    """The shop's control service on a database of its own, and the app told where it is."""
    async with await AsyncConnection.connect(database_url, autocommit=True) as conn:
        await conn.execute("DROP DATABASE IF EXISTS shop WITH (FORCE)")
        await conn.execute("CREATE DATABASE shop")
    monkeypatch.setitem(os.environ, "DATABASE_URL", database_url.rsplit("/", 1)[0] + "/shop")
    monkeypatch.setitem(os.environ, "CONTROL_TOKEN", "a-token")
    monkeypatch.setattr(lab, "_transport", httpx.ASGITransport(app=control.app))
    original = app.state.settings
    token = shop.otlp["authorization"].removeprefix("Bearer ")
    app.state.settings = replace(
        original, control_url="http://control", control_token="a-token", shop_ingest_token=token
    )
    async with control.app.router.lifespan_context(control.app):
        yield shop
    app.state.settings = original


async def test_a_failure_is_started_seen_and_stopped(app, connected, signed_up):
    path = f"{connected.ws}/lab/injections"
    before = (await connected.get(path)).json()
    assert before == {"available": True, "injections": [], "joins": None}
    responder = await join(connected, signed_up, "responder")
    r = await responder.post(path, json={"category": "deadlock", "with_release": True})
    assert r.status_code == 201, r.text
    again = await responder.post(path, json={"category": "bad_deploy"})
    assert (again.status_code, again.json()["error"]["type"]) == (409, "already_running")

    now = datetime.now(UTC) + timedelta(seconds=5)
    t = Telemetry()
    for i in range(20):
        t.span(now - timedelta(milliseconds=i + 1), ms=0, error="500")
    await t.send(connected)
    await detect_all(app.state.pool, now)
    [seen] = (await connected.get(path)).json()["injections"]
    [incident] = (await connected.get(f"{connected.ws}/incidents")).json()["incidents"]
    assert (seen["category"], seen["with_release"], seen["ended_at"]) == ("deadlock", True, None)
    assert seen["incident"] == {k: incident[k] for k in ("id", "title", "status", "investigation")}

    assert (await responder.delete(f"{path}/active")).status_code == 204
    [seen] = (await connected.get(path)).json()["injections"]
    assert seen["ended_at"]


async def test_an_open_incident_that_would_take_in_the_next_failure(app, connected):
    now = datetime.now(UTC)
    t = Telemetry()
    for i in range(20):
        t.span(now - timedelta(milliseconds=i + 1), ms=0, error="500")
    await t.send(connected)
    await detect_all(app.state.pool, now)
    path = f"{connected.ws}/lab/injections"
    [incident] = (await connected.get(f"{connected.ws}/incidents")).json()["incidents"]
    assert (await connected.get(path)).json()["joins"] == {"id": incident["id"], "title": incident["title"]}
    await connected.patch(f"{connected.ws}/incidents/{incident['id']}", json={"status": "resolved"})
    assert (await connected.get(path)).json()["joins"] is None


async def test_only_the_shops_own_workspace_has_a_lab(app, connected, signed_up):
    other = await signed_up()
    ws = f"/api/workspaces/{(await other.post('/api/workspaces', json={'name': 'Other'})).json()['id']}"
    r = await other.get(f"{ws}/lab/injections")
    assert r.json()["available"] is False
    r = await other.post(f"{ws}/lab/injections", json={"category": "deadlock"})
    assert (r.status_code, r.json()["error"]["type"]) == (409, "no_lab")
    assert (await other.delete(f"{ws}/lab/injections/active")).status_code == 409
    # Revoking the shop's token cuts the Lab off along with the telemetry.
    [token] = (await connected.get(f"{connected.ws}/ingest-tokens")).json()
    await connected.delete(f"{connected.ws}/ingest-tokens/{token['id']}")
    assert (await connected.get(f"{connected.ws}/lab/injections")).json()["available"] is False


async def test_who_may_break_the_shop(app, connected, signed_up):
    path = f"{connected.ws}/lab/injections"
    viewer = await join(connected, signed_up, "viewer")
    assert (await viewer.get(path)).status_code == 200
    assert (await viewer.post(path, json={"category": "deadlock"})).status_code == 403
    assert (await viewer.delete(f"{path}/active")).status_code == 403
    app.state.settings = replace(app.state.settings, live_run_emails=frozenset(["someone@example.com"]))
    assert (await connected.post(path, json={"category": "deadlock"})).status_code == 403
    assert (await connected.post(path, json={"category": "gremlins"})).status_code == 400


async def test_a_shop_that_is_down(connected, monkeypatch):
    def refuse(_):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(lab, "_transport", httpx.MockTransport(refuse))
    r = await connected.get(f"{connected.ws}/lab/injections")
    assert (r.status_code, r.json()["error"]["type"]) == (502, "shop_unreachable")
