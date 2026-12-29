"""The background work: watching telemetry for trouble, running queued investigations, sending
alerts, and cleaning up."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import LiteralString

import anthropic
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from triage.agent.loop import DEADLINE_SECONDS, MAX_COST, PRICES, investigate
from triage.cleanup import clean_up
from triage.config import Settings
from triage.db import make_pool, migrate
from triage.detector import detect_all
from triage.notifier import notify

log = logging.getLogger("triage.worker")

DETECT_EVERY = 5
LOOK_FOR_WORK_EVERY = 1
NOTIFY_EVERY = 2
CLEAN_UP_EVERY = 3600


async def _fail(conn: AsyncConnection, reason: str, which: LiteralString, value) -> None:
    await conn.execute(
        "WITH ended AS (UPDATE investigations SET status = 'failed', finished_at = now(), reason = %s"  # noqa: S608
        f" WHERE {which} RETURNING incident_id) INSERT INTO incident_events (incident_id, kind, detail)"
        """ SELECT incident_id, 'investigated', '{"status": "failed", "category": null}' FROM ended""",
        [reason, value],
    )


async def investigate_next(
    pool: AsyncConnectionPool, client: anthropic.AsyncAnthropic, model: str, daily_cap: Decimal | None = None
) -> bool:
    """Run the next queued investigation, if there is one."""
    async with pool.connection() as conn:
        # A run that outlived its deadline lost its worker. It isn't tried again: it was already paid for.
        await _fail(
            conn,
            "The worker stopped before the run finished.",
            "status = 'running' AND started_at < now() - %s",
            timedelta(seconds=DEADLINE_SECONDS + 60),
        )
        # Claimed and committed at once, so no lock or transaction is held while the model thinks.
        run = await (
            await conn.execute(
                "UPDATE investigations SET status = 'running', started_at = now(), model = %s,"
                " as_of = coalesce(as_of, now()) WHERE id = ("
                " SELECT id FROM investigations WHERE status = 'queued' AND not_before <= now()"
                " ORDER BY not_before LIMIT 1 FOR UPDATE SKIP LOCKED)"
                " RETURNING id, workspace_id, incident_id, window_start, as_of",
                [model],
            )
        ).fetchone()
        if run is None:
            return False
        if daily_cap is not None:
            today = await (
                await conn.execute(
                    "SELECT coalesce(sum(cost_usd), 0) AS spent FROM investigations"
                    " WHERE started_at >= date_trunc('day', now(), 'UTC')"
                )
            ).fetchone()
            # shortcut: runs in several workers can pass this together, and overshoot by one run each.
            if today["spent"] + MAX_COST > daily_cap:
                reason = (
                    f"The app's daily AI limit of ${daily_cap} is used up. It starts again at midnight UTC."
                )
                await _fail(conn, reason, "id = %s", run["id"])
                return True
    await investigate(pool, client, model, run)
    return True


async def run_loops(pool: AsyncConnectionPool, settings: Settings) -> None:
    async with asyncio.TaskGroup() as loops:
        loops.create_task(_repeat("detector", DETECT_EVERY, lambda: detect_all(pool, datetime.now(UTC))))
        loops.create_task(_repeat("notifier", NOTIFY_EVERY, lambda: notify(pool, settings.app_url)))
        loops.create_task(_repeat("cleanup", CLEAN_UP_EVERY, lambda: clean_up(pool, datetime.now(UTC))))
        if settings.anthropic_api_key is None:
            log.warning("No ANTHROPIC_API_KEY, so investigations will wait in the queue")
            return
        client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
        loops.create_task(
            _repeat(
                "investigator",
                LOOK_FOR_WORK_EVERY,
                lambda: investigate_next(pool, client, settings.agent_model, settings.ai_daily_cap_usd),
            )
        )


async def _repeat(name: str, every: float, step: Callable[[], Awaitable]) -> None:
    while True:
        try:
            await step()
        except Exception:
            # A database restart, say. The next pass may well work, and the other loops must not stop.
            log.exception("The %s failed; trying again", name)
        await asyncio.sleep(every)


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    # It logs every request it makes, at a rate that hides everything else.
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    settings = Settings.from_env()
    if settings.agent_model not in PRICES:
        raise SystemExit(f"No price known for AGENT_MODEL {settings.agent_model}; known: {', '.join(PRICES)}")
    await migrate(settings.database_url)
    async with make_pool(settings.database_url, max_size=5) as pool:
        await run_loops(pool, settings)


if __name__ == "__main__":
    asyncio.run(main())
