import itertools
import os

import httpx
import pytest
from psycopg import AsyncConnection
from testcontainers.postgres import PostgresContainer

from triage.app import create_app
from triage.config import Settings

# The fixture below removes its own container. The extra cleanup container only helps after a hard kill,
# and on Docker Desktop it sometimes fails to start and takes the whole run with it.
os.environ.setdefault("TESTCONTAINERS_RYUK_DISABLED", "true")

_emails = itertools.count()


@pytest.fixture(scope="session")
def database_url():
    with PostgresContainer("postgres:18-alpine", driver=None) as pg:
        yield pg.get_connection_url()


@pytest.fixture(scope="session")
async def app(database_url):
    app = create_app(Settings(database_url=database_url, cookie_secure=False))
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture(autouse=True)
async def clean(database_url, app):
    yield
    async with await AsyncConnection.connect(database_url, autocommit=True) as conn:
        await conn.execute("TRUNCATE users, workspaces RESTART IDENTITY CASCADE")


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
