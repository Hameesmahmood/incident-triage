from datetime import UTC, datetime, timedelta

import pytest

from tests.telemetry import Telemetry
from triage.detector import detect_all

NOW = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)


def ago(seconds: float) -> datetime:
    return NOW - timedelta(seconds=seconds)


@pytest.fixture
def pool(app):
    return app.state.pool


async def incidents(shop) -> list[dict]:
    r = await shop.get(f"{shop.ws}/incidents")
    assert r.status_code == 200, r.text
    return r.json()["incidents"]


async def signals(shop, incident: dict) -> set[tuple[str, str]]:
    detail = (await shop.get(f"{shop.ws}/incidents/{incident['id']}")).json()
    return {(s["rule"], s["service"]) for s in detail["signals"]}


def traffic(t: Telemetry, failing: int, total: int = 60, **span) -> None:
    for i in range(total):
        t.span(ago(50 - i * 0.7), error="500" if i < failing else None, **span)


async def test_failing_requests_open_one_incident_that_names_only_the_symptom(shop, pool):
    t = Telemetry()
    traffic(t, failing=30)
    await t.send(shop)
    await detect_all(pool, NOW)
    await detect_all(pool, NOW + timedelta(seconds=5))
    [incident] = await incidents(shop)
    assert incident["title"] == "Requests to shop-api are failing"
    assert (incident["severity"], incident["status"]) == ("critical", "open")
    assert datetime.fromisoformat(incident["opened_at"]) == NOW
    assert await signals(shop, incident) == {("failing_requests", "shop-api")}


async def test_the_odd_failure_opens_nothing(shop, pool):
    t = Telemetry()
    traffic(t, failing=3)
    t.log(ago(20), "Restock failed", severity="error", exception__type="Timeout")
    t.log(ago(10), "Payment failed", severity="error")
    await t.send(shop)
    await detect_all(pool, NOW)
    assert await incidents(shop) == []


async def test_slow_requests(shop, pool):
    t = Telemetry()
    for i in range(30):
        t.span(ago(50 - i), service="payments", name="POST /charges", ms=6000 if i % 3 == 0 else 100)
    await t.send(shop)
    await detect_all(pool, NOW)
    [incident] = await incidents(shop)
    assert incident["title"] == "Requests to payments are slow"
    assert incident["severity"] == "major"


async def test_repeated_exceptions_without_failing_requests(shop, pool):
    t = Telemetry()
    traffic(t, failing=0)
    for s in (100, 60, 20):
        t.log(
            ago(s),
            "Restock failed",
            service="shop-worker",
            severity="error",
            exception__type="DeadlockDetected",
        )
    await t.send(shop)
    await detect_all(pool, NOW)
    [incident] = await incidents(shop)
    assert incident["title"] == "shop-worker keeps raising exceptions"
    # The exception's name could be the answer, so it is left for the investigation to find.
    assert "eadlock" not in (await shop.get(f"{shop.ws}/incidents/{incident['id']}")).text


async def test_jobs_that_start_late(shop, pool):
    t = Telemetry()
    for i in range(6):
        trace, order = t.span(ago(55 - i))
        t.span(
            ago(20 - i),
            service="shop-worker",
            name="send confirmation",
            kind="consumer",
            trace=trace,
            parent=order,
        )
    await t.send(shop)
    await detect_all(pool, NOW)
    [incident] = await incidents(shop)
    assert incident["title"] == "Background jobs in shop-worker are running late"


async def test_a_second_symptom_joins_the_open_incident_and_can_raise_its_severity(shop, pool):
    t = Telemetry()
    traffic(t, failing=10)
    await t.send(shop)
    await detect_all(pool, NOW)
    assert [i["severity"] for i in await incidents(shop)] == ["major"]
    t = Telemetry()
    traffic(t, failing=60, service="payments", name="POST /charges")
    await t.send(shop)
    await detect_all(pool, NOW + timedelta(seconds=5))
    [incident] = await incidents(shop)
    assert incident["severity"] == "critical"
    assert incident["title"] == "Requests to shop-api are failing"
    assert await signals(shop, incident) == {
        ("failing_requests", "shop-api"),
        ("failing_requests", "payments"),
    }


async def test_what_happened_before_an_incident_was_resolved_does_not_open_another(shop, pool):
    t = Telemetry()
    now = datetime.now(UTC)
    for i in range(40):
        t.span(now - timedelta(seconds=5 + i / 2), error="500")
    await t.send(shop)
    await detect_all(pool, now)
    [incident] = await incidents(shop)
    r = await shop.patch(f"{shop.ws}/incidents/{incident['id']}", json={"status": "resolved"})
    assert r.status_code == 200, r.text
    await detect_all(pool, datetime.now(UTC))
    assert len(await incidents(shop)) == 1


async def test_telemetry_after_the_given_time_is_not_used(shop, pool):
    t = Telemetry()
    traffic(t, failing=60)
    await t.send(shop)
    await detect_all(pool, ago(55))
    assert await incidents(shop) == []


async def test_a_later_failure_is_a_new_incident(shop, pool):
    t = Telemetry()
    traffic(t, failing=60)
    await t.send(shop)
    await detect_all(pool, NOW)
    later = NOW + timedelta(minutes=20)
    for i in range(30):
        t.span(later - timedelta(seconds=i + 1), error="500")
    await t.send(shop)
    await detect_all(pool, later)
    assert len(await incidents(shop)) == 2
