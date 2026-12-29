from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from tests.telemetry import Telemetry
from triage.detector import detect_all


@pytest.fixture
async def incident(app, shop):
    now = datetime.now(UTC)
    t = Telemetry()
    for i in range(20):
        t.span(now - timedelta(seconds=i + 1), error="500")
    await t.send(shop)
    await detect_all(app.state.pool, now)
    [found] = (await shop.get(f"{shop.ws}/incidents")).json()["incidents"]
    return found


async def join(shop, signed_up, role: str):
    r = await shop.post(f"{shop.ws}/invites", json={"role": role})
    member = await signed_up(role)
    r = await member.post("/api/invites/accept", json={"token": r.json()["token"]})
    assert r.status_code in (200, 201), r.text
    return member


async def test_working_an_incident(shop, incident, signed_up):
    path = f"{shop.ws}/incidents/{incident['id']}"
    responder = await join(shop, signed_up, "responder")
    r = await responder.patch(path, json={"status": "acknowledged", "assignee_id": responder.user["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["assignee"] == {"id": responder.user["id"], "name": "responder"}
    r = await responder.patch(path, json={"status": "resolved"})
    assert r.json()["resolved_at"] and r.json()["assignee"]
    r = await responder.patch(path, json={"assignee_id": None})
    assert r.json()["assignee"] is None
    assert [(e["kind"], e["actor"]) for e in r.json()["events"]] == [
        ("opened", None),
        ("acknowledged", "responder"),
        ("assigned", "responder"),
        ("resolved", "responder"),
        ("unassigned", "responder"),
    ]


async def test_filters_and_paging(app, shop, incident):
    now = datetime.now(UTC) + timedelta(minutes=30)
    t = Telemetry()
    for i in range(20):
        t.span(now - timedelta(seconds=i + 1), service="payments", error="500")
    await t.send(shop)
    await detect_all(app.state.pool, now)
    path = f"{shop.ws}/incidents"
    first = (await shop.get(path, params={"limit": 1})).json()
    assert [i["services"] for i in first["incidents"]] == [["payments"]]
    second = (await shop.get(path, params={"limit": 1, "cursor": first["next_cursor"]})).json()
    assert [i["id"] for i in second["incidents"]] == [incident["id"]] and second["next_cursor"] is None
    found = (await shop.get(path, params={"service": "shop-api", "status": "open"})).json()["incidents"]
    assert [i["id"] for i in found] == [incident["id"]]
    assert (await shop.get(path, params={"status": "resolved"})).json()["incidents"] == []
    assert (await shop.get(path, params={"cursor": "bm90IGEgY3Vyc29y"})).status_code == 400


async def test_one_investigation_at_a_time(shop, incident):
    path = f"{shop.ws}/incidents/{incident['id']}/investigations"
    r = await shop.post(path)
    assert (r.status_code, r.json()["status"]) == (201, "queued")
    assert (await shop.post(path)).status_code == 409


async def test_nothing_is_investigated_until_the_workspace_asks_for_it(shop, incident):
    detail = (await shop.get(f"{shop.ws}/incidents/{incident['id']}")).json()
    assert detail["investigations"] == []


async def test_roles_and_other_workspaces(shop, incident, signed_up):
    path = f"{shop.ws}/incidents/{incident['id']}"
    run = (await shop.post(f"{path}/investigations")).json()["id"]
    viewer, stranger = await join(shop, signed_up, "viewer"), await signed_up()
    assert (await viewer.get(path)).status_code == 200
    assert (await viewer.patch(path, json={"status": "resolved"})).status_code == 403
    assert (await viewer.post(f"{path}/investigations")).status_code == 403

    other = (await stranger.post("/api/workspaces", json={"name": "Other"})).json()["id"]
    for ws in (shop.ws, f"/api/workspaces/{other}"):
        assert (await stranger.get(f"{ws}/incidents/{incident['id']}")).status_code == 404
        r = await stranger.patch(f"{ws}/incidents/{incident['id']}", json={"status": "resolved"})
        assert r.status_code == 404
        assert (await stranger.post(f"{ws}/incidents/{incident['id']}/investigations")).status_code == 404
        assert (await stranger.get(f"{ws}/investigations/{run}")).status_code == 404
    # Someone from outside the workspace can't be given its incidents.
    assert (await shop.patch(path, json={"assignee_id": stranger.user["id"]})).status_code == 400


async def test_a_hosted_app_runs_the_model_only_for_listed_accounts(app, shop, incident):
    original = app.state.settings
    start = f"{shop.ws}/incidents/{incident['id']}/investigations"
    try:
        app.state.settings = replace(original, live_run_emails=frozenset(["someone@example.com"]))
        assert (await shop.post(start)).status_code == 403
        assert (await shop.patch(shop.ws, json={"auto_investigate": True})).status_code == 403
        assert (await shop.patch(shop.ws, json={"auto_investigate": False})).status_code == 200
        # The daily limit is what holds the spending back, so raising it is spending too.
        assert (await shop.patch(shop.ws, json={"ai_daily_cap_usd": "50.00"})).status_code == 403
        assert (await shop.patch(shop.ws, json={"ai_daily_cap_usd": "0.50"})).status_code == 200
        app.state.settings = replace(original, live_run_emails=frozenset([shop.user["email"]]))
        assert (await shop.patch(shop.ws, json={"auto_investigate": True})).status_code == 200
        assert (await shop.post(start)).status_code == 201
    finally:
        app.state.settings = original


async def test_search_finds_every_word_wherever_it_is(app, shop, incident):
    path = f"{shop.ws}/incidents"
    await shop.post(f"{path}/{incident['id']}/comments", json={"body": "Looks like 100% of card_payments"})
    async with app.state.pool.connection() as conn:
        await conn.execute(
            "INSERT INTO investigations (workspace_id, incident_id, status, window_start, category, summary)"
            " SELECT workspace_id, id, 'diagnosed', now(), 'bad_deploy', 'Release 1.5.0 raises KeyError'"
            " FROM incidents"
        )

    async def found(q: str) -> int:
        r = await shop.get(path, params={"q": q})
        return len(r.json()["incidents"])

    # The title, a service, the diagnosis and a comment, in any order and case, and parts of words.
    assert [await found(q) for q in ("failing", "SHOP-api", "keyerr release", "looks failing 1.5.0")] == [
        1
    ] * 4
    # These mean something in a pattern. Here they are only themselves.
    assert [await found(q) for q in ("100%", "card_pay")] == [1, 1]
    assert [await found(q) for q in ("100%card", "shop_api", "failing payments-api", "\\")] == [0] * 4
    assert await found("  ") == 1
