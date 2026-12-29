"""Record incidents from real failures of the sample shop, several shops side by side.

    docker compose stop storefront        # the everyday shop; recording brings its own
    ANTHROPIC_API_KEY= docker compose up -d --build --wait app-db api worker
    backend/.venv/bin/python eval/record.py dev test [--shops 3] [--limit N]

Finished recordings are skipped, so it can be stopped and started again. Every attempt is noted in
recordings/attempts.jsonl, including the ones that were thrown away and why.
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from triage.auth import token_hash
from triage.detector import INVESTIGATE_AFTER, LOOKBACK

from plan import Planned, planned
from recording import RECORDINGS, ROOT, dump, git_commit

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://triage:triage@127.0.0.1:5435/triage")
SHOP_SERVICES = ("shop-db", "control", "payments", "shop-api", "shop-worker", "storefront")
QUIET_WITHIN = 180
OPENS_WITHIN = 240  # a deadlock can take minutes to show
ATTEMPTS = 3
ATTEMPT_LOG = RECORDINGS / "attempts.jsonl"

# The last few seconds were normal: orders going through, hardly an error, no backlog.
QUIET = """
SELECT (SELECT count(*) FROM logs WHERE workspace_id = %(ws)s AND at > %(t)s 
        AND body LIKE 'Order %% placed') > 0
   AND (SELECT count(*) FROM logs WHERE workspace_id = %(ws)s AND at > %(t)s AND severity = 'error') <= 1
   AND (SELECT count(*) FROM spans WHERE workspace_id = %(ws)s AND started_at > %(t)s AND status = 'error'
        AND service = 'storefront') <= 1
   AND (SELECT severity = 'info' FROM logs WHERE workspace_id = %(ws)s AND at > %(t)s
        AND body LIKE '%%confirmations waiting%%' ORDER BY at DESC LIMIT 1) AS quiet
"""  # noqa: S105
QUIET_FOR = timedelta(seconds=8)


class Rejected(Exception):
    """This attempt isn't a clean recording. Try again."""


class NotDetected(Exception):
    """The failure ran and no incident opened. That is a result, not a reason to try again."""


def compose(n: int, *args: str) -> None:
    env = os.environ | {
        "CONTROL_PORT": str(8110 + n),
        "SHOP_TOKEN": f"local-recording-token-{n}",
        "TRIAGE_URL": "http://host.docker.internal:8000",
    }
    command = ["docker", "compose", "-p", f"incident-triage-record-{n}", *args]
    subprocess.run(command, cwd=ROOT, env=env, check=True, capture_output=True)  # noqa: S603


class Shop:
    def __init__(self, n: int, conn: AsyncConnection):
        self.n, self.conn = n, conn
        self.ws = None

    async def one(self, sql: str, **args) -> dict | None:
        return await (await self.conn.execute(sql, args)).fetchone()

    async def control(self, method: str, path: str, body: dict | None = None):
        def send():
            request = urllib.request.Request(  # noqa: S310
                f"http://127.0.0.1:{8110 + self.n}{path}",
                method=method,
                data=json.dumps(body).encode() if body else None,
                headers={
                    "authorization": "Bearer local-control-token",
                    "content-type": "application/json",
                },
            )
            with urllib.request.urlopen(request, timeout=10) as r:  # noqa: S310
                raw = r.read()
            return json.loads(raw) if raw else None

        return await asyncio.to_thread(send)

    async def fresh_workspace(self) -> None:
        """Point the shop at a new, empty workspace, and drop the one before."""
        before = self.ws
        self.ws = (
            await self.one(
                "INSERT INTO workspaces (name, keep_telemetry) VALUES ('Recording', true) RETURNING id"
            )
        )["id"]
        await self.conn.execute(
            "INSERT INTO ingest_tokens (workspace_id, name, token_hash) VALUES (%s, 'shop', %s)"
            " ON CONFLICT (token_hash) DO UPDATE SET workspace_id = excluded.workspace_id",
            [self.ws, token_hash(f"local-recording-token-{self.n}")],
        )
        if before:
            await asyncio.sleep(3)  # exports on their way to the old one
            await self.conn.execute("DELETE FROM workspaces WHERE id = %s", [before])

    async def quiet(self) -> None:
        """Stop whatever is broken and wait until the shop has recovered."""
        await self.control("DELETE", "/faults/active")
        stopped = datetime.now(UTC)
        while datetime.now(UTC) - stopped < timedelta(seconds=QUIET_WITHIN):
            await asyncio.sleep(2)
            since = datetime.now(UTC) - QUIET_FOR
            if since > stopped and (await self.one(QUIET, ws=self.ws, t=since))["quiet"]:
                return
        raise Rejected("the shop didn't recover from the failure before")

    async def record(self, p: Planned, path: Path) -> dict:
        if self.ws is None:
            await self.fresh_workspace()
        await self.quiet()
        await self.fresh_workspace()
        begin = datetime.now(UTC) + timedelta(seconds=2)
        await asyncio.sleep(62 + p.seed % 30)

        incident = "SELECT * FROM incidents WHERE workspace_id = %(ws)s"
        if await self.one(incident, ws=self.ws):
            raise Rejected("an incident opened before the failure")
        if await self.one("SELECT 1 FROM changes WHERE workspace_id = %(ws)s", ws=self.ws):
            raise Rejected("a change was announced before the failure")
        fault = await self.control(
            "POST", "/faults", {"category": p.category, "seed": p.seed, "extras": p.extras}
        )
        started = datetime.fromisoformat(fault["started_at"])
        while not (opened := await self.one(incident, ws=self.ws)):
            if datetime.now(UTC) - started > timedelta(seconds=OPENS_WITHIN):
                raise NotDetected
            await asyncio.sleep(0.5)

        # The detector keeps updating the signals, so keep them as they stand when an investigation starts.
        as_of, frozen = opened["opened_at"] + INVESTIGATE_AFTER, None
        while datetime.now(UTC) < as_of + timedelta(seconds=3):  # and let the last exports arrive
            row = await self.one(incident, ws=self.ws)
            signals = await (
                await self.conn.execute(
                    "SELECT rule, service, detail, first_seen, last_seen FROM signals"
                    " WHERE incident_id = %s ORDER BY first_seen, service, rule",
                    [row["id"]],
                )
            ).fetchall()
            if signals and row["last_signal_at"] <= as_of and all(s["last_seen"] <= as_of for s in signals):
                frozen = {
                    "title": row["title"],
                    "severity": row["severity"],
                    "opened_at": row["opened_at"].isoformat(),
                    "last_signal_at": row["last_signal_at"].isoformat(),
                    "window_start": (row["opened_at"] - LOOKBACK).isoformat(),
                    "as_of": as_of.isoformat(),
                    "signals": [
                        {k: v.isoformat() if isinstance(v, datetime) else v for k, v in s.items()}
                        for s in signals
                    ],
                }
            await asyncio.sleep(0.5)
        hits = await self.control("GET", f"/faults/{fault['id']}/hits")
        if not hits:
            raise Rejected("the failure touched no trace")
        services = await (
            await self.conn.execute("SELECT name FROM services WHERE workspace_id = %s", [self.ws])
        ).fetchall()
        head = {
            "name": p.name,
            "set": p.set,
            "truth": {
                "category": p.category,
                "seed": p.seed,
                "extras": p.extras,
                "message_claims": p.claim,
                "started_at": started.isoformat(),
                "traces": sorted(hits),
            },
            "incident": frozen,
            "services": sorted(s["name"] for s in services),
            "recorded": {"at": begin.isoformat(), "commit": git_commit("shop")},
        }
        await dump(self.conn, self.ws, begin, as_of, head, path)
        return {"opened_after": round((opened["opened_at"] - started).total_seconds()), "traces": len(hits)}


def note(p: Planned, outcome: str, **more) -> None:
    line = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "name": p.name, "set": p.set}
    line |= {"outcome": outcome, **more}
    ATTEMPT_LOG.parent.mkdir(exist_ok=True)
    with ATTEMPT_LOG.open("a") as f:
        f.write(json.dumps(line) + "\n")
    print(" ".join(str(v) for v in line.values()), flush=True)


async def run_shop(n: int, queue: list[Planned]) -> None:
    async with await AsyncConnection.connect(DATABASE_URL, autocommit=True, row_factory=dict_row) as conn:
        shop = Shop(n, conn)
        while queue:
            p = queue.pop(0)
            path = RECORDINGS / p.set / f"{p.name}.jsonl.xz"
            for _ in range(ATTEMPTS):
                try:
                    more = await shop.record(p, path)
                    note(p, "recorded", kb=path.stat().st_size // 1000, **more)
                    break
                except NotDetected:
                    note(p, "not detected")
                    break
                except (Rejected, OSError) as e:
                    note(p, "rejected", why=str(e))
        await shop.control("DELETE", "/faults/active")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("sets", nargs="+", choices=("dev", "test"))
    parser.add_argument("--shops", type=int, default=3)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    lines = ATTEMPT_LOG.read_text().splitlines() if ATTEMPT_LOG.exists() else []
    done = {(a["set"], a["name"]) for a in map(json.loads, lines) if a["outcome"] != "rejected"}
    queue = [p for s in args.sets for p in planned(s) if (p.set, p.name) not in done][: args.limit]
    print(f"{len(queue)} to record on {args.shops} shops", flush=True)
    shops = range(1, args.shops + 1)
    for n in shops:
        compose(n, "up", "-d", "--no-build", "--wait", *SHOP_SERVICES)
    try:
        async with asyncio.TaskGroup() as g:
            for n in shops:
                g.create_task(run_shop(n, queue))
    finally:
        for n in shops:
            compose(n, "stop")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
