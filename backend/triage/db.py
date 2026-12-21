from importlib import resources

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

# Any fixed number works; it only has to be the same for every process that migrates.
_MIGRATION_LOCK = 7_340_211


def make_pool(url: str, max_size: int = 10) -> AsyncConnectionPool:
    return AsyncConnectionPool(
        url,
        min_size=1,
        max_size=max_size,
        # No server-side prepared statements: they break behind the transaction poolers free hosts use.
        kwargs={"row_factory": dict_row, "prepare_threshold": None},
        open=False,
    )


async def migrate(url: str) -> list[str]:
    """Apply the package's numbered SQL files that haven't run yet, in order. Returns what it applied."""
    files = sorted(
        (f for f in resources.files("triage.migrations").iterdir() if f.name.endswith(".sql")),
        key=lambda f: f.name,
    )
    applied: list[str] = []
    async with await AsyncConnection.connect(url, autocommit=True) as conn:
        # Two processes starting together must not both apply the same file.
        await conn.execute("SELECT pg_advisory_lock(%s)", [_MIGRATION_LOCK])
        try:
            await conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations"
                " (name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
            done = {r[0] for r in await (await conn.execute("SELECT name FROM schema_migrations")).fetchall()}
            for f in files:
                if f.name in done:
                    continue
                async with conn.transaction():
                    await conn.execute(f.read_text())
                    await conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", [f.name])
                applied.append(f.name)
        finally:
            await conn.execute("SELECT pg_advisory_unlock(%s)", [_MIGRATION_LOCK])
    return applied
