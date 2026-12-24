"""The switch for the shop's built-in failures. Nothing here is traced or logged: what the triage app
receives must never say that a failure was arranged.

Python prints each frame's source line in a stack trace, so callers read `lab.active` on a line of its
own, never inside a call that can raise.
"""

import asyncio
import os
import random
from collections.abc import Callable
from typing import Literal

import psycopg
from opentelemetry import trace
from psycopg.rows import dict_row

Category = Literal[
    "db_unavailable",
    "db_pool_exhausted",
    "dependency_slow",
    "dependency_errors",
    "bad_deploy",
    "config_change",
    "poison_message",
    "deadlock",
    "credential_expired",
    "worker_crash",
]
# Harmless things that can happen at the same moment, to mislead whoever investigates.
Extra = Literal["release", "setting", "message"]
POLL_SECONDS = 0.5


def bad_region(seed: int) -> str:
    """A tax region the shop has no rate for."""
    return ("DX", "GB", "CH", "AT", "US")[seed % 5]


class Lab:
    """Follows the active failure over its own connection, so it can still be switched off while the
    shop's pool is broken, and survives a crash because it is kept in a table."""

    def __init__(self, on_change: Callable[[str | None, dict | None], None] = lambda before, now: None):
        self.active: str | None = None
        # How bad this one is, from 0 to 1. Set by the seed, so no two recordings are quite the same.
        self.level = 0.0
        self._on_change = on_change
        self._row: dict | None = None
        self._hits: set[str] = set()

    async def run(self) -> None:
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(
                    os.environ["DATABASE_URL"], autocommit=True, row_factory=dict_row
                ) as conn:
                    while True:
                        await self._poll(conn)
                        await asyncio.sleep(POLL_SECONDS)
            except psycopg.Error:
                await asyncio.sleep(1)

    async def _poll(self, conn: psycopg.AsyncConnection) -> None:
        if self._row and self._hits:
            hits, self._hits = self._hits, set()
            await conn.cursor().executemany(
                "INSERT INTO lab.fault_hits VALUES (%s, %s) ON CONFLICT DO NOTHING",
                [(self._row["id"], h) for h in hits],
            )
        row = await (await conn.execute("SELECT * FROM lab.faults WHERE ended_at IS NULL")).fetchone()
        if (row and row["id"]) != (self._row and self._row["id"]):
            before, self._row, self._hits = self.active, row, set()
            self.active = row["category"] if row else None
            self.level = random.Random(row["seed"]).random() if row else 0.0
            self._on_change(before, row)

    def hit(self) -> None:
        """Remember that the active failure touched the current trace: the truth evidence is scored on."""
        context = trace.get_current_span().get_span_context()
        if self.active and context.is_valid:
            self._hits.add(f"{context.trace_id:032x}")
