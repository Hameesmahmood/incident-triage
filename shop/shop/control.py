"""control: starts and stops the shop's failures. Sends no telemetry."""

import hmac
import os
from contextlib import asynccontextmanager
from importlib import resources
from typing import Annotated, get_args

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from shop.lab import Category, Extra, bad_region


async def connect() -> psycopg.AsyncConnection:
    return await psycopg.AsyncConnection.connect(os.environ["DATABASE_URL"], row_factory=dict_row)


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with await connect() as conn:
        await conn.execute(resources.files("shop").joinpath("schema.sql").read_text())
    yield


def authorised(authorization: Annotated[str, Header()] = "") -> None:
    if not hmac.compare_digest(authorization.encode(), f"Bearer {os.environ['CONTROL_TOKEN']}".encode()):
        raise HTTPException(401, "Send the control token as Authorization: Bearer <token>")


app = FastAPI(lifespan=lifespan)
api = Depends(authorised)


class NewFault(BaseModel):
    category: Category
    seed: Annotated[int, Field(ge=0, lt=2**31)] = 0
    extras: list[Extra] = []


@app.get("/healthz")
async def healthz():
    return {"ok": True}


@app.get("/faults", dependencies=[api])
async def list_faults():
    async with await connect() as conn:
        rows = await (await conn.execute("SELECT * FROM lab.faults ORDER BY id DESC LIMIT 50")).fetchall()
    return {"categories": get_args(Category), "faults": rows}


@app.post("/faults", status_code=201, dependencies=[api])
async def start(body: NewFault):
    async with await connect() as conn:
        try:
            row = await (
                await conn.execute(
                    "INSERT INTO lab.faults (category, seed, extras) VALUES (%s, %s, %s) RETURNING *",
                    (body.category, body.seed, body.extras),
                )
            ).fetchone()
        except psycopg.errors.UniqueViolation as e:
            raise HTTPException(409, "A failure is already running; stop it first") from e
        if body.category == "config_change":
            region = bad_region(body.seed)
            await conn.execute("UPDATE settings SET value = %s WHERE key = 'tax_region'", (region,))
        if body.category == "poison_message":
            # An order imported without an email address.
            await conn.execute(
                "INSERT INTO jobs (kind, payload) VALUES ('confirmation', %s)", (Jsonb({"order_id": 0}),)
            )
    return row


@app.delete("/faults/active", status_code=204, dependencies=[api])
async def stop():
    async with await connect() as conn:
        await conn.execute("UPDATE lab.faults SET ended_at = now() WHERE ended_at IS NULL")
        await conn.execute("UPDATE settings SET value = 'DE' WHERE key = 'tax_region'")
        await conn.execute("DELETE FROM jobs WHERE done_at IS NULL AND NOT payload ? 'email'")


@app.get("/faults/{fault_id}/hits", dependencies=[api])
async def hits(fault_id: int):
    async with await connect() as conn:
        rows = await (
            await conn.execute("SELECT trace_id FROM lab.fault_hits WHERE fault_id = %s", (fault_id,))
        ).fetchall()
    return [r["trace_id"] for r in rows]
