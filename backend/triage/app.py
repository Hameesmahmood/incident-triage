import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from secrets import compare_digest

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from triage import errors, ingest
from triage.api import accuracy, admin, alerts, auth, incidents, lab, telemetry, workspaces
from triage.auth import SAFE_METHODS
from triage.cleanup import clean_up
from triage.config import Settings
from triage.db import make_pool, migrate
from triage.limits import Limits
from triage.worker import run_loops

# Browsers can't add a custom header to a cross-site request without a CORS preflight, which this API
# never allows, so requiring one on every state-changing call blocks cross-site request forgery.
CSRF_HEADER = "x-requested-with"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await migrate(settings.database_url)
        async with make_pool(settings.database_url) as pool:
            app.state.pool = pool
            loops = asyncio.create_task(run_loops(pool, settings)) if settings.worker_in_api else None
            yield
            if loops:
                loops.cancel()
                await asyncio.gather(loops, return_exceptions=True)

    app = FastAPI(
        title="incident-triage",
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        max_body_size=256_000,  # telemetry has a larger limit of its own
    )
    app.state.settings = settings
    app.state.limits = Limits()
    errors.install(app)

    @app.middleware("http")
    async def csrf(request: Request, call_next):
        if (
            request.method not in SAFE_METHODS
            and request.url.path.startswith("/api/")
            and request.headers.get(CSRF_HEADER) != "triage"
        ):
            return JSONResponse(
                {"error": {"type": "csrf", "message": f"Missing header {CSRF_HEADER}: triage"}},
                status_code=403,
            )
        response = await call_next(request)
        # Every answer is for one person, and the web host in front of us may keep what it isn't told not to.
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/healthz")
    async def healthz():
        return {"ok": True}

    @app.get("/api/cleanup", include_in_schema=False)
    async def cleanup(request: Request):
        """The host calls it once a day where no worker runs."""
        secret = app.state.settings.cron_secret
        given = request.headers.get("authorization", "")
        if not secret or not compare_digest(given.encode(), f"Bearer {secret}".encode()):
            raise errors.not_found("Page")
        await clean_up(app.state.pool, datetime.now(UTC))
        return {"ok": True}

    app.include_router(admin.router)
    app.include_router(auth.router)
    app.include_router(workspaces.router)
    app.include_router(telemetry.router)
    app.include_router(incidents.router)
    app.include_router(lab.router)
    app.include_router(alerts.router)
    app.include_router(accuracy.router)
    app.include_router(ingest.router)
    return app
