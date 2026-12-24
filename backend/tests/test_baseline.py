from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from tests.telemetry import Telemetry
from triage.baseline import diagnose

NOW = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)


def ago(seconds: float) -> datetime:
    return NOW - timedelta(seconds=seconds)


@pytest.fixture
def guess(app, shop):
    async def run(t: Telemetry):
        await t.send(shop)
        async with app.state.pool.connection() as conn:
            ws = UUID(shop.ws.split("/")[-1])
            return await diagnose(conn, ws, NOW - timedelta(minutes=30), NOW)

    return run


def raising(t: Telemetry, n: int, type: str, message: str, since: float = 60, **span) -> None:
    for i in range(n):
        trace, _ = t.span(ago(since - i), error="", exception=(type, message), **span)
        t.log(
            ago(since - i),
            "Request failed",
            severity="error",
            trace=trace,
            exception__type=type,
            exception__message=message,
        )


def calls(t: Telemetry, n: int, status: int, ms: float = 20) -> None:
    for i in range(n):
        trace, parent = t.span(ago(60 - i))
        t.span(
            ago(60 - i),
            name="POST",
            kind="client",
            ms=ms,
            trace=trace,
            parent=parent,
            **{"http.response.status_code": status},
        )


def unreachable(t):
    raising(t, 5, "PoolTimeout", "couldn't get a connection after 2.00 sec")
    t.log(
        ago(50), "error connecting: connection refused", severity="warn", exception__type="OperationalError"
    )


def pool_exhausted(t):
    raising(t, 5, "PoolTimeout", "couldn't get a connection after 2.00 sec")


def deadlock(t):
    raising(t, 2, "DeadlockDetected", "deadlock detected")


def bad_deploy(t):
    t.log(ago(70), "Deployed shop-api 2.0", event="deploy")
    raising(t, 5, "KeyError", "4")


def config_change(t):
    t.log(ago(70), "Changed setting currency", event="config_change")
    raising(t, 5, "ValueError", "Unknown currency")


def poison(t):
    for attempt in range(1, 6):
        t.span(
            ago(60 - attempt),
            service="worker",
            kind="consumer",
            name="send",
            error="",
            exception=("KeyError", "'email'"),
            **{"job.id": 12, "job.attempt": attempt},
        )


def crashing(t):
    for i in range(3):
        t.log(ago(90 - 30 * i), "Worker started", service="worker")


@pytest.mark.parametrize(
    ("symptoms", "category"),
    [
        (unreachable, "db_unavailable"),
        (pool_exhausted, "db_pool_exhausted"),
        (deadlock, "deadlock"),
        (bad_deploy, "bad_deploy"),
        (config_change, "config_change"),
        (poison, "poison_message"),
        (crashing, "worker_crash"),
        (lambda t: calls(t, 6, 401), "credential_expired"),
        (lambda t: calls(t, 6, 503), "dependency_errors"),
        (lambda t: calls(t, 6, 200, ms=4000), "dependency_slow"),
    ],
    ids=lambda x: x if isinstance(x, str) else "",
)
async def test_each_kind_of_symptom_leads_to_its_category(guess, symptoms, category):
    t = Telemetry()
    symptoms(t)
    found = await guess(t)
    assert found["category"] == category
    assert found["evidence"], "a guess says what it is based on"
    assert {"kind", "id", "trace_id", "at"} <= found["evidence"][0].keys()


async def test_a_healthy_system_with_the_usual_noise_gets_no_guess(guess):
    t = Telemetry()
    t.log(ago(100), "Deployed web 3.1", event="deploy", service="web")
    t.log(ago(100), "Worker started", service="worker")
    calls(t, 30, 200)
    calls(t, 2, 503)
    assert (await guess(t))["category"] == "inconclusive"


async def test_a_release_is_not_blamed_for_errors_that_were_there_before_it(guess):
    t = Telemetry()
    raising(t, 5, "KeyError", "4", since=90)
    t.log(ago(50), "Deployed shop-api 2.0", event="deploy")
    raising(t, 5, "KeyError", "4", since=40)
    assert (await guess(t))["category"] == "inconclusive"


async def test_a_change_announced_a_moment_after_its_first_error_is_still_blamed(guess):
    t = Telemetry()
    raising(t, 5, "ValueError", "Unknown currency", since=60)
    t.log(ago(59.5), "Changed setting currency", event="config_change")
    assert (await guess(t))["category"] == "config_change"


async def test_a_release_of_another_service_is_not_blamed(guess):
    t = Telemetry()
    t.log(ago(70), "Deployed web 3.1", event="deploy", service="web")
    raising(t, 5, "KeyError", "4")
    assert (await guess(t))["category"] == "inconclusive"


async def test_nothing_after_the_moment_of_the_investigation_is_used(guess):
    t = Telemetry()
    for i in range(3):
        t.span(ago(-5 - i), error="", exception=("DeadlockDetected", "deadlock detected"))
    assert (await guess(t))["category"] == "inconclusive"
