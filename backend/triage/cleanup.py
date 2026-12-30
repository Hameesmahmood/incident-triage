"""Deletes what is no longer needed: old telemetry and alerts, and ended sessions and reset links."""

from datetime import datetime, timedelta

from psycopg_pool import AsyncConnectionPool

KEEP = timedelta(days=7)
# The times come from the systems that report. One with a wrong clock must not fill the database for ever.
AHEAD = timedelta(days=1)
# Deleted a few at a time, so that no transaction runs long.
BATCH = 5_000

_TIMES = {"spans": "started_at", "logs": "at", "changes": "at"}


async def clean_up(pool: AsyncConnectionPool, now: datetime) -> None:
    for table, time in _TIMES.items():
        deleted = BATCH
        while deleted == BATCH:
            async with pool.connection() as conn:
                deleted = (
                    await conn.execute(
                        f"DELETE FROM {table} WHERE ctid = ANY(ARRAY(SELECT t.ctid FROM {table} t"  # noqa: S608
                        " JOIN workspaces w ON w.id = t.workspace_id AND NOT w.keep_telemetry"
                        f" WHERE t.{time} < %s OR t.{time} > %s LIMIT %s))",
                        [now - KEEP, now + AHEAD, BATCH],
                    )
                ).rowcount
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM sessions WHERE expires_at < now()")
        await conn.execute("DELETE FROM password_resets WHERE expires_at < now()")
        await conn.execute("DELETE FROM alert_outbox WHERE created_at < %s", [now - KEEP])
