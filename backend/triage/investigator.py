"""Takes queued investigations one at a time and hands them to the agent."""

from datetime import timedelta
from decimal import Decimal
from typing import LiteralString

import anthropic
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from triage.agent.loop import DEADLINE_SECONDS, MAX_COST, investigate
from triage.auth import AI_PAUSED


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
                " RETURNING id, workspace_id, incident_id, window_start, as_of,"
                " (SELECT ai_paused FROM workspaces w WHERE w.id = workspace_id) AS paused",
                [model],
            )
        ).fetchone()
        if run is None:
            return False
        if run.pop("paused"):
            await _fail(conn, f"{AI_PAUSED}.", "id = %s", run["id"])
            return True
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
