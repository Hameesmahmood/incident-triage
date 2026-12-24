"""The parts of eval/ a wrong figure could come from: the recording format, the scoring and the budget."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import plan
import recording
from run_suite import Budget
from scoring import interval, judge

from tests.telemetry import Telemetry
from triage.agent.tools import Toolbox

NOW = datetime(2026, 12, 24, 3, 0, tzinfo=UTC)
BEGAN = NOW - timedelta(seconds=60)


def ago(seconds: float) -> datetime:
    return NOW - timedelta(seconds=seconds)


def head(category: str, traces: list[str]) -> dict:
    return {
        "truth": {"category": category, "started_at": BEGAN.isoformat(), "traces": traces},
        "incident": {
            "title": "Requests to shop-api are failing",
            "severity": "major",
            "opened_at": ago(30).isoformat(),
            "last_signal_at": ago(5).isoformat(),
            "as_of": NOW.isoformat(),
            "signals": [],
        },
        "services": ["shop-api"],
    }


async def test_a_loaded_recording_reads_the_same_and_does_not_hold_the_answer(app, shop, tmp_path):
    t = Telemetry()
    trace, root = t.span(ago(20), error="boom", exception=("KeyError", "4"), **{"service.version": "1.5"})
    t.span(ago(20), name="SELECT shop", kind="client", trace=trace, parent=root)
    t.log(ago(20), "It “broke”\nbadly", severity="error", trace=trace, exception__type="KeyError")
    t.log(ago(40), "Deployed shop-api 1.5", event="deploy", version="1.5")
    t.log(ago(-20), "after the end")
    await t.send(shop)
    original, path = UUID(shop.ws.split("/")[-1]), tmp_path / "x.jsonl.xz"
    pool = app.state.pool
    async with pool.connection() as conn:
        await recording.dump(conn, original, ago(300), NOW, head("bad_deploy", [trace]), path)
        copy, _ = await recording.load(conn, path, "Copy")

    async def seen(ws: UUID) -> list[str]:
        tools = Toolbox(pool, ws, ago(1800), NOW)
        logs = dict.fromkeys(("query", "service", "min_severity", "start", "end", "limit"))
        return [
            (await tools.call("search_logs", logs)).text,
            (await tools.call("get_trace", {"trace": "L1"})).text,
            (await tools.call("list_changes", {"start": None, "end": None})).text,
        ]

    before = await seen(original)
    assert "KeyError" in before[1] and "Deployed" in before[2]
    assert before == await seen(copy)
    async with pool.connection() as conn:
        for table in ("spans", "logs", "changes", "services", "workspaces"):
            rows = await (await conn.execute(f"SELECT t::text AS row FROM {table} t")).fetchall()
            assert not any("bad_deploy" in r["row"] for r in rows)


async def test_cited_evidence_is_judged_against_what_the_failure_touched(app, shop):
    t = Telemetry()
    hit, _ = t.span(ago(20), error="")
    healthy, _ = t.span(ago(15))
    just_before, _ = t.span(ago(55))
    earlier, _ = t.span(ago(90))
    t.log(ago(50), "Changed setting tax_region", event="config_change", setting="tax_region")
    t.log(ago(49), "Changed setting free_shipping_from", event="config_change", setting="free_shipping_from")
    t.log(ago(30), "Exception in app", severity="error", exception__message="Unknown tax region 'DX'")
    t.log(ago(30), "Contact form message could not be sorted: Unknown tax region", trace=hit)
    t.log(ago(10), "Image cache miss")
    await t.send(shop)
    ws = UUID(shop.ws.split("/")[-1])
    truth = head("config_change", [hit])["truth"]
    async with app.state.pool.connection() as conn:

        async def verdict(kind: str, id: str, trace: str | None, at: datetime) -> str:
            item = {"kind": kind, "id": id, "trace_id": trace, "at": at.isoformat()}
            return await judge(conn, ws, truth, item)

        assert await verdict("trace", hit, hit, ago(20)) == "tied"
        assert await verdict("trace", healthy, healthy, ago(15)) == "unrelated"
        assert await verdict("trace", just_before, just_before, ago(55)) == "contrast"
        assert await verdict("trace", earlier, earlier, ago(90)) == "contrast"
        found = {}
        for table, text in (("logs", "body"), ("changes", "summary")):
            sql = f"SELECT id, {text} AS text, {'trace_id' if table == 'logs' else 'NULL'} AS trace, at"
            for r in await (await conn.execute(f"{sql} FROM {table}")).fetchall():
                found[table, r["text"]] = await verdict(table[:-1], r["id"], r["trace"], r["at"])
    assert found["changes", "Changed setting tax_region"] == "tied"
    assert found["changes", "Changed setting free_shipping_from"] == "unrelated"
    assert found["logs", "Exception in app"] == "tied"
    assert found["logs", "Contact form message could not be sorted: Unknown tax region"] == "unrelated"
    assert found["logs", "Image cache miss"] == "unrelated"


async def test_a_confirmation_stuck_behind_the_failing_job_is_part_of_the_failure(app, shop):
    t = Telemetry()
    late, order = t.span(ago(40))
    t.span(ago(20), name="send confirmation", kind="consumer", trace=late, parent=order)
    prompt, order = t.span(ago(40))
    t.span(ago(39), name="send confirmation", kind="consumer", trace=prompt, parent=order)
    await t.send(shop)
    ws, truth = UUID(shop.ws.split("/")[-1]), head("poison_message", [])["truth"]
    async with app.state.pool.connection() as conn:
        for trace, expected in ((late, "tied"), (prompt, "unrelated")):
            item = {"kind": "trace", "id": trace, "trace_id": trace, "at": ago(40).isoformat()}
            assert await judge(conn, ws, truth, item) == expected


async def test_work_cut_off_by_a_crash_is_part_of_the_failure(app, shop):
    t = Telemetry()
    # The span around the restock never arrived: the process died before it ended.
    cut, _ = t.span(ago(20), service="shop-worker", kind="client", parent="aa" * 8)
    whole, restock = t.span(ago(20), service="shop-worker", kind="internal")
    t.span(ago(20), service="shop-worker", kind="client", trace=whole, parent=restock)
    await t.send(shop)
    ws, truth = UUID(shop.ws.split("/")[-1]), head("worker_crash", [])["truth"]
    async with app.state.pool.connection() as conn:
        for trace, expected in ((cut, "tied"), (whole, "unrelated")):
            item = {"kind": "trace", "id": trace, "trace_id": trace, "at": ago(20).isoformat()}
            assert await judge(conn, ws, truth, item) == expected


async def test_runs_wait_or_are_refused_rather_than_go_over_the_budget():
    budget = Budget(Decimal("1.00"))  # room for two runs at the most a run may cost
    assert await budget.take() and await budget.take()
    third = asyncio.create_task(budget.take())
    await asyncio.sleep(0.01)
    assert not third.done()
    await budget.settle(0.10)
    await asyncio.sleep(0.01)
    assert not third.done(), "0.40 is left, and a run may cost 0.50"
    await budget.settle(0.10)
    assert await third
    await budget.settle(0.50)
    assert not await budget.take()


def test_the_interval_matches_published_values():
    # Wilson score intervals: 8 of 10, and 40 of 40.
    assert [round(x, 3) for x in interval(0.8, 10)] == [0.490, 0.943]
    assert [round(x, 3) for x in interval(1.0, 40)] == [0.912, 1.0]


def test_the_plan_is_balanced_and_no_misleading_message_gives_the_right_answer():
    for which, each in (("dev", 2), ("test", 4)):
        rows = plan.planned(which)
        assert len({p.seed for p in rows}) == len(rows) == each * 10
        assert all(sum(p.category == c for p in rows) == each for c in plan.CATEGORIES)
        assert all(p.claim != p.category for p in rows)
    assert not {p.seed for p in plan.planned("dev")} & {p.seed for p in plan.planned("test")}
    assert not any({"setting", "message"} & set(p.extras) for p in plan.planned("dev"))
