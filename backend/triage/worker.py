"""The background work: watching telemetry for trouble, running queued investigations, sending
alerts, and cleaning up."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from psycopg_pool import AsyncConnectionPool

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
BEAT_EVERY = 15


async def run_loops(pool: AsyncConnectionPool, settings: Settings) -> None:
    async with asyncio.TaskGroup() as loops:
        loops.create_task(_repeat("heartbeat", BEAT_EVERY, lambda: beat(pool, settings)))
        loops.create_task(_repeat("detector", DETECT_EVERY, lambda: detect_all(pool, datetime.now(UTC))))
        loops.create_task(_repeat("notifier", NOTIFY_EVERY, lambda: notify(pool, settings.app_url)))
        loops.create_task(_repeat("cleanup", CLEAN_UP_EVERY, lambda: clean_up(pool, datetime.now(UTC))))
        if settings.anthropic_api_key is None:
            log.warning("No ANTHROPIC_API_KEY, so investigations will wait in the queue")
            return
        # Loaded only here: the SDK is most of what the app loads, and a small host waits a minute for it.
        import anthropic

        from triage.investigator import investigate_next

        client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
        loops.create_task(
            _repeat(
                "investigator",
                LOOK_FOR_WORK_EVERY,
                lambda: investigate_next(pool, client, settings.agent_model, settings.ai_daily_cap_usd),
            )
        )


async def beat(pool: AsyncConnectionPool, settings: Settings) -> None:
    """Tells the site admin's overview that a worker runs, and what it goes by."""
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO worker_beat (at, investigates, daily_cap_usd) VALUES (now(), %s, %s)"
            " ON CONFLICT (one) DO UPDATE SET at = excluded.at, investigates = excluded.investigates,"
            " daily_cap_usd = excluded.daily_cap_usd",
            [settings.anthropic_api_key is not None, settings.ai_daily_cap_usd],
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
    from triage.agent.loop import PRICES

    if settings.agent_model not in PRICES:
        raise SystemExit(f"No price known for AGENT_MODEL {settings.agent_model}; known: {', '.join(PRICES)}")
    await migrate(settings.database_url)
    async with make_pool(settings.database_url, max_size=5) as pool:
        await run_loops(pool, settings)


if __name__ == "__main__":
    asyncio.run(main())
