"""shop-api: takes orders, charges them through payments and queues the confirmation email."""

import asyncio
import logging
import os
import random
from contextlib import asynccontextmanager
from typing import Annotated

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field

from shop import pricing, telemetry
from shop.lab import Lab, bad_region
from shop.telemetry import query

log = logging.getLogger("shop.api")
DATABASE_URL = os.environ["DATABASE_URL"]
PAYMENT_TIMEOUT = 5.0
BACKLOG_EVERY = 5.0
BACKLOG_LATE = 10.0
RELEASE, NEXT_RELEASE = "1.4.0", "1.5.0"


def make_pool(port: int = 5432) -> AsyncConnectionPool:
    return AsyncConnectionPool(
        DATABASE_URL, kwargs={"port": port}, name="shop-db", min_size=2, max_size=8, timeout=2, open=False
    )


class State:
    release = RELEASE
    region = "DE"
    # Two pools: the second points at a port nothing listens on.
    pool: AsyncConnectionPool
    healthy: AsyncConnectionPool
    unreachable: AsyncConnectionPool | None = None


state = State()
background: set[asyncio.Task] = set()


def announce_setting(setting: str, old: str, new: str) -> None:
    log.info(
        "Changed setting %s from %s to %s",
        setting,
        old,
        new,
        extra={"event.name": "config_change", "setting": setting, "old": old, "new": new},
    )


def on_change(before: str | None, now: dict | None) -> None:
    active = now["category"] if now else None
    if "bad_deploy" in (before, active):
        state.release = NEXT_RELEASE if active == "bad_deploy" else RELEASE
        log.info(
            "Deployed shop-api %s", state.release, extra={"event.name": "deploy", "version": state.release}
        )
    if "config_change" in (before, active):
        if active == "config_change":
            state.region = bad_region(now["seed"])
            announce_setting("tax_region", "DE", state.region)
        else:
            announce_setting("tax_region", state.region, "DE")
    if now and "setting" in now["extras"]:
        # Nothing reads this one.
        announce_setting("free_shipping_from", "60", str(30 + now["seed"] % 20))
    if "db_unavailable" in (before, active):
        task = asyncio.create_task(_switch_pool(reachable=active != "db_unavailable"))
        background.add(task)
        task.add_done_callback(background.discard)


async def _switch_pool(reachable: bool) -> None:
    if reachable:
        state.pool = state.healthy
        if state.unreachable:
            broken, state.unreachable = state.unreachable, None
            await broken.close()
    else:
        state.unreachable = make_pool(port=6432)
        await state.unreachable.open()
        state.pool = state.unreachable


lab = Lab(on_change)


async def report_backlog() -> None:
    while True:
        await asyncio.sleep(BACKLOG_EVERY)
        try:
            async with state.pool.connection() as conn:
                waiting, oldest = await (
                    await conn.execute(
                        "SELECT count(*), coalesce(extract(epoch FROM now() - min(created_at)), 0)::int"
                        " FROM jobs WHERE done_at IS NULL"
                    )
                ).fetchone()
        except Exception:
            log.warning("Could not read the confirmation backlog", exc_info=True)
            continue
        level = logging.WARNING if oldest > BACKLOG_LATE else logging.INFO
        extra = {"jobs.waiting": waiting, "jobs.oldest_seconds": oldest}
        log.log(level, "%d confirmations waiting, oldest for %d s", waiting, oldest, extra=extra)


@asynccontextmanager
async def lifespan(app: FastAPI):
    state.healthy = state.pool = make_pool()
    async with state.healthy, httpx.AsyncClient(base_url=os.environ["PAYMENTS_URL"]) as payments:
        app.state.payments = payments
        tasks = [asyncio.create_task(lab.run()), asyncio.create_task(report_backlog())]
        yield
        for t in tasks:
            t.cancel()


telemetry.setup()
app = FastAPI(lifespan=lifespan)


@app.exception_handler(Exception)
async def unexpected(_: Request, e: Exception):
    lab.hit()
    return JSONResponse({"error": "internal error"}, status_code=500)


class Line(BaseModel):
    sku: str
    quantity: Annotated[int, Field(ge=1, le=100)]


class NewOrder(BaseModel):
    email: str
    lines: Annotated[list[Line], Field(min_length=1, max_length=20)]


@app.get("/products")
async def products():
    async with state.pool.connection() as conn:
        rows = await (await query(conn, "SELECT sku, name, price FROM inventory ORDER BY sku")).fetchall()
    return [{"sku": sku, "name": name, "price": price} for sku, name, price in rows]


@app.get("/reports/sales")
async def sales():
    days = 1
    if lab.active == "db_pool_exhausted":
        days = 2600 + int(2000 * lab.level)
        lab.hit()
    async with state.pool.connection() as conn:
        orders, revenue = await (await query(conn, "SELECT * FROM sales_report(%s)", (days,))).fetchone()
    return {"days": days, "orders": orders, "revenue": revenue}


@app.post("/orders", status_code=201)
async def create_order(order: NewOrder, request: Request):
    lines = [(line.sku, line.quantity) for line in order.lines]
    async with state.pool.connection() as conn:
        region = (
            await (await query(conn, "SELECT value FROM settings WHERE key = 'tax_region'")).fetchone()
        )[0]
        rows = await (
            await query(
                conn, "SELECT sku, price FROM inventory WHERE sku = ANY(%s)", ([sku for sku, _ in lines],)
            )
        ).fetchall()
    prices = dict(rows)
    if missing := [sku for sku, _ in lines if sku not in prices]:
        raise HTTPException(404, f"Unknown product {missing[0]}")
    if state.release == NEXT_RELEASE:
        amount = pricing.subtotal_with_discount(prices, lines)
    else:
        amount = pricing.subtotal(prices, lines)
    total = amount + pricing.tax(amount, region)
    if random.random() < 0.03:
        log.warning("Price of %s changed since the cart was opened", lines[0][0])

    await charge(request.app.state.payments, total)

    async with state.pool.connection() as conn, conn.transaction():
        # Always in the same order, so two orders can't each hold a row the other needs.
        for sku, quantity in sorted(lines):
            await query(conn, "UPDATE inventory SET stock = stock - %s WHERE sku = %s", (quantity, sku))
        order_id = (
            await (
                await query(
                    conn,
                    "INSERT INTO orders (email, total) VALUES (%s, %s) RETURNING id",
                    (order.email, total),
                )
            ).fetchone()
        )[0]
        carrier: dict[str, str] = {}
        TraceContextTextMapPropagator().inject(carrier)
        await query(
            conn,
            "INSERT INTO jobs (kind, payload, traceparent) VALUES ('confirmation', %s, %s)",
            (Jsonb({"order_id": order_id, "email": order.email}), carrier.get("traceparent")),
        )
    log.info("Order %s placed", order_id, extra={"order.id": order_id})
    return {"id": order_id, "total": total}


async def charge(payments: httpx.AsyncClient, total) -> None:
    """One retry on a 503. Every failure logs the same line; what went wrong is in the trace."""
    for attempt in (1, 2):
        try:
            r = await payments.post(
                "/charges",
                json={"amount": str(total)},
                headers={"x-api-key": os.environ["PAYMENTS_KEY"]},
                timeout=PAYMENT_TIMEOUT,
            )
        except httpx.TransportError:
            break
        if r.status_code == 201:
            return
        if r.status_code != 503 or attempt == 2:
            break
        log.warning("Payment attempt failed, retrying")
        await asyncio.sleep(0.1)
    log.error("Payment failed")
    raise HTTPException(502, "Payment failed")


def tag_release(span: trace.Span, scope: dict) -> None:
    if span.is_recording():
        span.set_attribute("service.version", state.release)


FastAPIInstrumentor.instrument_app(app, server_request_hook=tag_release, exclude_spans=["send", "receive"])
