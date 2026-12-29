from datetime import UTC, datetime, timedelta
from uuid import UUID

import recording

from tests.telemetry import Telemetry
from triage import cleanup
from triage.cleanup import clean_up


async def _count(app, ws) -> dict:
    async with app.state.pool.connection() as conn:
        return {
            t: (
                await (
                    await conn.execute(f"SELECT count(*) AS n FROM {t} WHERE workspace_id = %s", [ws])
                ).fetchone()
            )["n"]
            for t in ("spans", "logs", "changes")
        }


async def test_telemetry_goes_after_seven_days_and_recordings_stay(app, shop, tmp_path, monkeypatch):
    monkeypatch.setattr(cleanup, "BATCH", 2)  # so that it takes several
    now = datetime.now(UTC)
    t = Telemetry()
    for days in (8, 8, 8, 8, 8, 6):
        t.span(now - timedelta(days=days))
        t.log(
            now - timedelta(days=days), "Deployed shop-api 1.5", event="deploy", n=len(t.spans.resource_spans)
        )
    t.span(now + timedelta(days=400))  # a system with a wrong clock would otherwise be kept for ever
    await t.send(shop)
    ws = UUID(shop.ws.split("/")[-1])
    path = tmp_path / "x.jsonl.xz"
    head = {"incident": {"as_of": now.isoformat()}, "services": ["shop-api"]}
    async with app.state.pool.connection() as conn:
        await recording.dump(conn, ws, now - timedelta(days=9), now, head, path)
        copy, _ = await recording.load(conn, path, "Copy")

    await clean_up(app.state.pool, now)
    assert await _count(app, ws) == {"spans": 1, "logs": 1, "changes": 1}
    assert await _count(app, copy) == {"spans": 6, "logs": 6, "changes": 6}


async def test_sessions_that_have_ended_are_deleted(app, signed_up):
    gone, here = await signed_up(), await signed_up()
    async with app.state.pool.connection() as conn:
        await conn.execute(
            "UPDATE sessions SET expires_at = now() - interval '1 second' WHERE user_id = %s",
            [gone.user["id"]],
        )
    await clean_up(app.state.pool, datetime.now(UTC))
    async with app.state.pool.connection() as conn:
        left = await (await conn.execute("SELECT user_id FROM sessions")).fetchall()
    assert [str(s["user_id"]) for s in left] == [here.user["id"]]
