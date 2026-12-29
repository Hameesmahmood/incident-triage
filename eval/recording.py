"""A recorded incident: one compressed file with the telemetry the app received, and what really happened.

The first line holds the truth (which failure, which traces it touched). Loading never writes that line to the
database, so nothing the agent or the baseline can query gives the answer away.
"""

import json
import lzma
import subprocess
from datetime import datetime
from pathlib import Path
from uuid import UUID

from psycopg import AsyncConnection

ROOT = Path(__file__).parent.parent
RECORDINGS = ROOT / "eval" / "recordings"
# Every table a recording fills, with the condition that keeps it to the recorded time.
TABLES = {
    "spans": "started_at >= %(start)s AND started_at + duration_ms * interval '1 ms' <= %(end)s",
    "logs": "at >= %(start)s AND at <= %(end)s",
    "changes": "at >= %(start)s AND at <= %(end)s",
}
ORDER = {"spans": "started_at, span_id", "logs": "at, id", "changes": "at, id"}
COLUMNS = {
    "spans": "trace_id, span_id, parent_id, service, name, kind, started_at, duration_ms, status,"
    " status_message, attributes, events",
    "logs": "id, at, service, severity, body, trace_id, span_id, attributes",
    "changes": "id, at, service, kind, summary, attributes",
}


def git_commit(*paths: str) -> str:
    """The commit in use, marked when any of the paths has changes that aren't in it."""

    def git(*args: str) -> str:
        run = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True)  # noqa: S603, S607
        return run.stdout.strip()

    return git("rev-parse", "--short", "HEAD") + ("+changes" if git("status", "--porcelain", *paths) else "")


def read(path: Path) -> tuple[dict, dict[str, list[str]]]:
    """The header, and each table's rows still as JSON text."""
    rows: dict[str, list[str]] = {t: [] for t in TABLES}
    with lzma.open(path, "rt") as f:
        head = json.loads(next(f))
        for line in f:
            table, _, row = line.partition(" ")
            rows[table].append(row)
    return head, rows


def header(path: Path) -> dict:
    with lzma.open(path, "rt") as f:
        return json.loads(next(f))


async def dump(conn: AsyncConnection, ws: UUID, start: datetime, end: datetime, head: dict, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    with lzma.open(part, "wt") as f:
        f.write(json.dumps(head) + "\n")
        for table, within in TABLES.items():
            rows = await conn.execute(
                f"SELECT row_to_json(r)::text AS row FROM (SELECT {COLUMNS[table]} FROM {table}"  # noqa: S608
                f" WHERE workspace_id = %(ws)s AND {within} ORDER BY {ORDER[table]}) r",
                {"ws": ws, "start": start, "end": end},
            )
            async for r in rows:
                f.write(f"{table} {r['row']}\n")
    part.rename(path)  # a file that exists is complete


async def load(conn: AsyncConnection, path: Path, name: str) -> tuple[UUID, dict]:
    """Put a recording in a new workspace, with its times and ids kept."""
    head, tables = read(path)
    async with conn.transaction():
        ws = (
            await (
                await conn.execute(
                    "INSERT INTO workspaces (name, keep_telemetry) VALUES (%s, true) RETURNING id", [name]
                )
            ).fetchone()
        )["id"]
        for table, rows in tables.items():
            for i in range(0, len(rows), 2000):
                await conn.execute(
                    f"INSERT INTO {table} (workspace_id, {COLUMNS[table]}) SELECT %s, {COLUMNS[table]}"  # noqa: S608
                    f" FROM jsonb_populate_recordset(NULL::{table}, %s::jsonb)",
                    [ws, f"[{','.join(rows[i : i + 2000])}]"],
                )
        for service in head["services"]:
            await conn.execute(
                "INSERT INTO services VALUES (%s, %s, %s)", [ws, service, head["incident"]["as_of"]]
            )
    return ws, head


async def add_incident(conn: AsyncConnection, ws: UUID, head: dict) -> UUID:
    """The incident as the detector had it when the investigation would have started."""
    i = head["incident"]
    incident = (
        await (
            await conn.execute(
                "INSERT INTO incidents (workspace_id, title, severity, opened_at, last_signal_at)"
                " VALUES (%s, %s, %s, %s, %s) RETURNING id",
                [ws, i["title"], i["severity"], i["opened_at"], i["last_signal_at"]],
            )
        ).fetchone()
    )["id"]
    for s in i["signals"]:
        await conn.execute(
            "INSERT INTO signals (incident_id, rule, service, detail, first_seen, last_seen)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            [incident, s["rule"], s["service"], s["detail"], s["first_seen"], s["last_seen"]],
        )
    return incident
