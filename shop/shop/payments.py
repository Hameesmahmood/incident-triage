"""payments: stands in for an outside payment provider. It logs nothing, as we would not see its logs."""

import asyncio
import random
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import FastAPI, Header
from fastapi.responses import JSONResponse
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from pydantic import BaseModel

from shop import telemetry
from shop.lab import Lab

KEY, ROTATED_KEY = "pk_live_a1", "pk_live_b2"

lab = Lab()


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(lab.run())
    yield
    task.cancel()


telemetry.setup()
app = FastAPI(lifespan=lifespan)


class Charge(BaseModel):
    amount: str


@app.post("/charges", status_code=201)
async def charge(body: Charge, x_api_key: Annotated[str, Header()]):
    accepted, error_rate, delay = KEY, 0.02, random.uniform(0.02, 0.12)
    active = lab.active
    if active == "credential_expired":
        accepted = ROTATED_KEY
    elif active == "dependency_errors":
        error_rate = 0.5 + 0.4 * lab.level
    elif active == "dependency_slow":
        delay = random.uniform(2 + 2 * lab.level, 7 + 3 * lab.level)
        lab.hit()
    await asyncio.sleep(delay)
    if x_api_key != accepted:
        lab.hit()
        return JSONResponse({"error": "invalid api key"}, status_code=401)
    if random.random() < error_rate:
        if active == "dependency_errors":
            lab.hit()
        return JSONResponse({"error": "unavailable"}, status_code=503)
    return {"status": "paid"}


FastAPIInstrumentor.instrument_app(app, exclude_spans=["send", "receive"])
