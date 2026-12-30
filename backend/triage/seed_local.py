"""For local use only: a demo account and the workspace the sample shop reports to. Safe to run again."""

import asyncio
import os

from psycopg import AsyncConnection

from triage.auth import hash_password, token_hash
from triage.db import migrate


async def main() -> None:
    url, email = os.environ["DATABASE_URL"], os.environ["DEMO_EMAIL"]
    await migrate(url)
    async with await AsyncConnection.connect(url) as conn:
        token = token_hash(os.environ["SHOP_INGEST_TOKEN"])
        if await (
            await conn.execute("SELECT 1 FROM ingest_tokens WHERE token_hash = %s", [token])
        ).fetchone():
            return
        [user] = await (
            await conn.execute(
                "INSERT INTO users (email, name, password_hash, is_site_admin) VALUES (%s, 'Demo', %s, true)"
                " ON CONFLICT (email) DO UPDATE SET password_hash = excluded.password_hash,"
                " is_site_admin = true RETURNING id",
                [email, await hash_password(os.environ["DEMO_PASSWORD"])],
            )
        ).fetchone()
        [ws] = await (
            await conn.execute("INSERT INTO workspaces (name) VALUES ('Sample shop') RETURNING id")
        ).fetchone()
        await conn.execute("INSERT INTO memberships VALUES (%s, %s, 'owner')", [ws, user])
        await conn.execute(
            "INSERT INTO ingest_tokens (workspace_id, name, token_hash, created_by)"
            " VALUES (%s, 'Sample shop', %s, %s)",
            [ws, token, user],
        )


if __name__ == "__main__":
    asyncio.run(main())
