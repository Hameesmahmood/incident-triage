"""What people add to an incident, and what the app shows them about it."""

from datetime import UTC, datetime, timedelta

import pytest
from psycopg import AsyncConnection

from tests.telemetry import Telemetry
from tests.test_incidents import incident, join  # noqa: F401  (incident is a fixture)


@pytest.fixture
def finished(database_url, shop, incident):  # noqa: F811
    """A factory for a finished investigation, written straight to the table: no model runs in tests."""

    async def make(status="diagnosed", category="bad_deploy") -> str:
        async with await AsyncConnection.connect(database_url) as conn:
            [run] = await (
                await conn.execute(
                    "INSERT INTO investigations (workspace_id, incident_id, status, category, confidence,"
                    " summary, window_start, started_at, finished_at, cost_usd)"
                    " SELECT workspace_id, id, %s, %s, 'high', 'Because.', opened_at, now(),"
                    " now() + interval '20 seconds', 0.05 FROM incidents WHERE id = %s RETURNING id",
                    [status, category, incident["id"]],
                )
            ).fetchone()
        return str(run)

    return make


async def test_comments_are_part_of_the_incident(shop, incident, signed_up):  # noqa: F811
    path = f"{shop.ws}/incidents/{incident['id']}"
    responder, viewer = await join(shop, signed_up, "responder"), await join(shop, signed_up, "viewer")
    r = await responder.post(f"{path}/comments", json={"body": "  Rolling back. <b>Stand by</b>  "})
    assert r.status_code == 201, r.text
    [comment] = (await viewer.get(path)).json()["comments"]
    assert (comment["author"], comment["body"]) == ("responder", "Rolling back. <b>Stand by</b>")
    assert (await viewer.post(f"{path}/comments", json={"body": "Hi"})).status_code == 403
    for body in ("   ", "x" * 5001):
        assert (await responder.post(f"{path}/comments", json={"body": body})).status_code == 400


async def test_feedback_is_the_teams_latest_verdict(shop, incident, finished, signed_up):  # noqa: F811
    run = f"{shop.ws}/investigations/{await finished()}"
    responder = await join(shop, signed_up, "responder")
    assert (await shop.get(run)).json()["feedback"] is None
    r = await shop.put(f"{run}/feedback", json={"correct": True})
    assert r.status_code == 200, r.text
    wrong = {"correct": False, "category": "config_change", "note": "The tax region was edited"}
    assert (await responder.put(f"{run}/feedback", json=wrong)).status_code == 200
    detail = (await shop.get(f"{shop.ws}/incidents/{incident['id']}")).json()
    said = detail["investigations"][0]["feedback"]
    assert {k: said[k] for k in ("correct", "category", "note", "by")} == {**wrong, "by": "responder"}


async def test_feedback_that_makes_no_sense_is_refused(shop, incident, finished, signed_up):  # noqa: F811
    unsure = f"{shop.ws}/investigations/{await finished('inconclusive', None)}/feedback"
    # There was no diagnosis to be right about, but people can still say what it was.
    assert (await shop.put(unsure, json={"correct": True})).status_code == 409
    assert (await shop.put(unsure, json={"correct": False, "category": "deadlock"})).status_code == 200
    assert (await shop.put(unsure, json={"correct": False, "category": "gremlins"})).status_code == 400
    assert (await shop.put(unsure, json={"correct": True, "category": "deadlock"})).status_code == 400
    viewer = await join(shop, signed_up, "viewer")
    assert (await viewer.put(unsure, json={"correct": False})).status_code == 403
    queued = (await shop.post(f"{shop.ws}/incidents/{incident['id']}/investigations")).json()["id"]
    r = await shop.put(f"{shop.ws}/investigations/{queued}/feedback", json={"correct": False})
    assert r.status_code == 409


async def test_another_workspace_cannot_comment_or_judge(shop, incident, finished, signed_up):  # noqa: F811
    stranger, run = await signed_up(), await finished()
    ws = f"/api/workspaces/{(await stranger.post('/api/workspaces', json={'name': 'Other'})).json()['id']}"
    for method, path, body in (
        ("POST", f"incidents/{incident['id']}/comments", {"body": "Hi"}),
        ("PUT", f"investigations/{run}/feedback", {"correct": False}),
        ("GET", f"incidents/{incident['id']}/activity", None),
    ):
        assert (await stranger.request(method, f"{ws}/{path}", json=body)).status_code == 404, path


async def test_the_list_says_what_the_latest_investigation_found(shop, incident, finished):  # noqa: F811
    assert incident["investigation"] is None
    await finished("inconclusive", None)
    await finished("diagnosed", "deadlock")
    [row] = (await shop.get(f"{shop.ws}/incidents")).json()["incidents"]
    assert row["investigation"] == {"status": "diagnosed", "category": "deadlock", "confidence": "high"}


async def test_activity_shows_each_service_on_one_clock(shop, incident):  # noqa: F811
    opened = datetime.fromisoformat(incident["opened_at"])
    t = Telemetry()
    t.span(opened - timedelta(seconds=60), service="payments", ms=700)
    # Work inside a request isn't a request of its own.
    trace, parent = t.span(opened - timedelta(seconds=60), service="payments", ms=5)
    t.span(
        opened - timedelta(seconds=60), service="payments", kind="client", ms=9000, trace=trace, parent=parent
    )
    t.span(opened - timedelta(hours=2), service="long-ago")
    t.span(opened - timedelta(seconds=45.25), service="storefront", error="boom")
    t.log(opened - timedelta(seconds=30), "1.5.0", event="deploy", service__version="1.5.0")
    await t.send(shop)
    r = await shop.get(f"{shop.ws}/incidents/{incident['id']}/activity")
    assert r.status_code == 200, r.text
    activity = r.json()
    start, end = (datetime.fromisoformat(activity[k]) for k in ("start", "end"))
    assert start < opened < end
    services = {s["service"]: s["buckets"] for s in activity["services"]}
    assert set(services) == {"payments", "shop-api", "storefront"}
    [bucket] = services["payments"]
    at = start + timedelta(seconds=bucket["n"] * activity["bucket_seconds"])
    assert abs((opened - timedelta(seconds=60) - at).total_seconds()) <= activity["bucket_seconds"]
    assert (bucket["requests"], bucket["failed"], round(bucket["slowest_ms"])) == (2, 0, 700)
    assert bucket["first_failed"] is None
    assert sum(b["failed"] for b in services["shop-api"]) == 20
    # The exact moment, because a release and the failures it causes can share a bucket.
    [bucket] = services["storefront"]
    assert datetime.fromisoformat(bucket["first_failed"]) == opened - timedelta(seconds=45.25)
    assert [c["kind"] for c in activity["changes"]] == ["deploy"]


async def test_services_that_have_reported(shop):
    t = Telemetry()
    now = datetime.now(UTC)
    for service in ("shop-api", "payments"):
        t.span(now, service=service)
    await t.send(shop)
    assert [s["name"] for s in (await shop.get(f"{shop.ws}/services")).json()] == ["payments", "shop-api"]


async def test_services_keep_the_time_they_first_reported(shop):
    now = datetime.now(UTC)
    for service in ("zebra", "aardvark", "zebra"):
        t = Telemetry()
        t.span(now, service=service)
        await t.send(shop)
    seen = {s["name"]: s["first_seen"] for s in (await shop.get(f"{shop.ws}/services")).json()}
    assert seen["zebra"] < seen["aardvark"]
