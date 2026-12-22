"""shop-worker: sends order confirmations and restocks the shelves."""

import asyncio
import logging
import os
from pathlib import Path

from opentelemetry import trace
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from shop import telemetry
from shop.lab import Lab
from shop.telemetry import query, tracer

log = logging.getLogger("shop.worker")
HEARTBEAT_EVERY = 2.0
RESTOCK_EVERY = 2.0
RETRY_AFTER = 1.0
RECEIPT_BYTES = 25_000_000
MAIL_SECONDS = 0.1  # about 8 jobs a second at most, twice what the orders need

lab = Lab()
receipts: list[bytes] = []


def memory_mb() -> int:
    pages = int(Path("/proc/self/statm").read_text().split()[1])
    return pages * os.sysconf("SC_PAGE_SIZE") // 1_000_000


async def send_confirmation(payload: dict) -> None:
    order_id, email = payload["order_id"], payload["email"]
    receipt = f"Order {order_id} for {email}".encode().ljust(RECEIPT_BYTES, b" ")
    keep = lab.active == "worker_crash"
    if keep:
        receipts.append(receipt)  # never emptied: this is the leak
        if len(receipts) > 2:  # before that, memory looks normal
            lab.hit()
    trace.get_current_span().set_attribute("process.memory_mb", memory_mb())
    await asyncio.sleep(MAIL_SECONDS)


async def process_jobs(pool: AsyncConnectionPool) -> None:
    """Oldest first, one at a time, retried until it succeeds. There is one worker, so no claiming."""
    while True:
        async with pool.connection() as conn:
            job = await (
                await conn.execute("SELECT * FROM jobs WHERE done_at IS NULL ORDER BY id LIMIT 1")
            ).fetchone()
        if job is None:
            await asyncio.sleep(0.2)
            continue
        attempt = job["attempts"] + 1
        parent = TraceContextTextMapPropagator().extract({"traceparent": job["traceparent"] or ""})
        try:
            with tracer.start_as_current_span(
                "send confirmation",
                context=parent,
                kind=trace.SpanKind.CONSUMER,
                attributes={"job.id": job["id"], "job.attempt": attempt},
            ):
                async with pool.connection() as conn:
                    await conn.execute("UPDATE jobs SET attempts = %s WHERE id = %s", (attempt, job["id"]))
                try:
                    await send_confirmation(job["payload"])
                except Exception:
                    lab.hit()
                    log.exception("Job %s failed on attempt %s, will retry", job["id"], attempt)
                    raise
                async with pool.connection() as conn:
                    await query(conn, "UPDATE jobs SET done_at = now() WHERE id = %s", (job["id"],))
        except Exception:
            await asyncio.sleep(RETRY_AFTER)


async def restock(pool: AsyncConnectionPool) -> None:
    while True:
        await asyncio.sleep(RESTOCK_EVERY)
        try:
            with tracer.start_as_current_span("restock"):
                try:
                    await restock_once(pool)
                except Exception:
                    lab.hit()
                    log.exception("Restock failed")
                    raise
        except Exception:  # noqa: S112 (logged above, inside the span)
            continue


async def restock_once(pool: AsyncConnectionPool) -> None:
    async with pool.connection() as conn, conn.transaction():
        skus = [r["sku"] for r in await (await query(conn, "SELECT sku FROM inventory")).fetchall()]
        # Orders lock rows in ascending order; doing the same here is what keeps the two compatible.
        descending = lab.active == "deadlock"
        for sku in sorted(skus, reverse=descending):
            await query(conn, "UPDATE inventory SET stock = stock + 5 WHERE sku = %s", (sku,))
            await asyncio.sleep(0.15)  # the supplier's stock feed answers one product at a time


async def heartbeat() -> None:
    while True:
        used = memory_mb()
        log.info("Worker alive, using %d MB", used, extra={"process.memory_mb": used})
        await asyncio.sleep(HEARTBEAT_EVERY)


async def main() -> None:
    telemetry.setup()
    log.info("Worker started")
    async with AsyncConnectionPool(
        os.environ["DATABASE_URL"], kwargs={"row_factory": dict_row}, min_size=1, max_size=4, open=False
    ) as pool:
        await asyncio.gather(lab.run(), process_jobs(pool), restock(pool), heartbeat())


if __name__ == "__main__":
    asyncio.run(main())
