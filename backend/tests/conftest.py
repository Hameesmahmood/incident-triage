import itertools
import os

import httpx
import pytest
from argon2 import PasswordHasher
from psycopg import AsyncConnection
from testcontainers.postgres import PostgresContainer

from triage import auth
from triage.app import create_app
from triage.config import Settings
from triage.limits import Limits

# The fixture below removes its own container. The extra cleanup container only helps after a hard kill,
# and on Docker Desktop it sometimes fails to start and takes the whole run with it.
os.environ.setdefault("TESTCONTAINERS_RYUK_DISABLED", "true")

# Real strength costs a large part of a second and 64 MB per account, and no test is about that.
auth._hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
auth._DUMMY_HASH = auth._hasher.hash("not a real password")

_emails = itertools.count()


@pytest.fixture(scope="session")
def database_url():
    # Nothing here has to survive a power cut, so don't wait for the disk.
    pg = PostgresContainer("postgres:18-alpine", driver=None).with_command("postgres -c fsync=off")
    with pg:
        yield pg.get_connection_url()


@pytest.fixture(scope="session")
async def app(database_url):
    app = create_app(Settings(database_url=database_url, cookie_secure=False, live_runs_open=True))
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture(autouse=True)
async def clean(database_url, app):
    app.state.limits = Limits()
    yield
    async with await AsyncConnection.connect(database_url, autocommit=True) as conn:
        await conn.execute(
            "TRUNCATE users, workspaces, rate_limits, site_admin_log, worker_beat RESTART IDENTITY CASCADE"
        )


@pytest.fixture
def client(app):
    """A factory for browser-like clients: each keeps its own cookies and sends the CSRF header."""
    made: list[httpx.AsyncClient] = []

    def make() -> httpx.AsyncClient:
        c = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"x-requested-with": "triage"},
        )
        made.append(c)
        return c

    yield make


@pytest.fixture
def signed_up(client):
    """A factory for a signed-in client with a fresh account."""

    async def make(name: str = "Ada") -> httpx.AsyncClient:
        c = client()
        r = await c.post(
            "/api/auth/signup",
            json={"email": f"user{next(_emails)}@example.com", "name": name, "password": "correct horse 1"},
        )
        assert r.status_code == 201, r.text
        c.user = r.json()["user"]
        return c

    return make


@pytest.fixture
async def shop(signed_up):
    """An owner, their workspace path, and the headers an exporter in it would send."""
    owner = await signed_up()
    ws = (await owner.post("/api/workspaces", json={"name": "Shop"})).json()["id"]
    r = await owner.post(f"/api/workspaces/{ws}/ingest-tokens", json={"name": "shop"})
    assert r.status_code == 201, r.text
    owner.ws = f"/api/workspaces/{ws}"
    owner.otlp = {
        "authorization": f"Bearer {r.json()['token']}",
        "content-type": "application/x-protobuf",
    }
    return owner
