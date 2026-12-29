"""Fills the demo workspace with recorded incidents and adds the account that visitors use.

    DATABASE_URL=... python -m triage.seed_demo

Safe to run again. The file next to this one holds real failures of the sample shop and what the agent made of
them, written by eval/export_demo.py: one row on each line, after the name of its table.
"""

import asyncio
import json
import lzma
import os
import secrets
from itertools import batched, groupby
from pathlib import Path

from psycopg import AsyncConnection
from psycopg.sql import SQL, Identifier

from triage.auth import hash_password
from triage.db import migrate

DEMO = Path(__file__).with_name("demo.jsonl.xz")


async def seed(conn: AsyncConnection, path: Path = DEMO) -> bool:
    """False if it was there already."""
    if await (await conn.execute("SELECT 1 FROM workspaces WHERE is_demo")).fetchone():
        return False
    async with conn.transaction():
        with lzma.open(path, "rt") as f:
            for table, lines in groupby((line.partition(" ") for line in f), key=lambda line: line[0]):
                for rows in batched((row for _, _, row in lines), 2000, strict=False):
                    # Only the columns the file has, so that newer ones get their defaults.
                    columns = SQL(", ").join(map(Identifier, json.loads(rows[0])))
                    await conn.execute(
                        SQL(
                            "INSERT INTO {table} ({columns}) SELECT {columns}"
                            " FROM jsonb_populate_recordset(NULL::{table}, %s::jsonb) ON CONFLICT DO NOTHING"
                        ).format(table=Identifier(table), columns=columns),
                        [f"[{','.join(rows)}]"],
                    )
        # Nobody knows the password, not even us: the way in is the button.
        await conn.execute(
            "INSERT INTO users (email, name, password_hash, is_visitor)"
            " VALUES ('visitor@demo.invalid', 'Visitor', %s, true) ON CONFLICT DO NOTHING",
            [await hash_password(secrets.token_urlsafe())],
        )
    return True


async def main() -> None:
    await migrate(os.environ["DATABASE_URL"])
    async with await AsyncConnection.connect(os.environ["DATABASE_URL"]) as conn:
        print("Demo added" if await seed(conn) else "The demo was already there")


if __name__ == "__main__":
    asyncio.run(main())
