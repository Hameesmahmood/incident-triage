"""Check that recordings are fair to use. The rules were written before any test recording was looked at.

    backend/.venv/bin/python eval/check.py dev test

A recording is thrown away (delete it and its line in attempts.jsonl, then run record.py) when the shop was
struggling on its own: the laptop was busy, say, and it had failures nobody caused.
"""

import asyncio
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime

from triage.db import make_pool
from triage.detector import detect

from recording import RECORDINGS, load, read

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://triage:triage@127.0.0.1:5435/triage")
MOST_ERRORS_BEFORE = 2
MOST_P95_BEFORE_MS = 100  # of GET /products, which takes 2-5 ms when nothing else is going on
# The failures that can use up the shop's connections. In any other, a pool timeout had another cause.
HOLD_CONNECTIONS = {"db_unavailable", "db_pool_exhausted", "deadlock"}
# Words that would give the answer away. Postgres's own "deadlock detected" is a real symptom.
LEAKS = re.compile(
    r"\b(lab|faults?|inject(ed)?|decoy|poison|mock|db_unavailable|db_pool_exhausted|dependency_slow|"
    r"dependency_errors|bad_deploy|poison_message|credential_expired|worker_crash)\b",
    re.IGNORECASE,
)


def problems(head: dict, tables: dict[str, list[str]]) -> tuple[list[str], str]:
    """What is wrong with it, and what was measured."""
    began = datetime.fromisoformat(head["truth"]["started_at"])
    found = []
    errors = [json.loads(r) for r in tables["logs"]]
    errors = [r for r in errors if r["severity"] == "error" and datetime.fromisoformat(r["at"]) < began]
    if len(errors) > MOST_ERRORS_BEFORE:
        found.append(f"{len(errors)} errors before the failure")
    pages = sorted(
        s["duration_ms"]
        for s in map(json.loads, tables["spans"])
        if s["name"] == "GET /products"
        and s["kind"] == "server"
        and datetime.fromisoformat(s["started_at"]) < began
    )
    p95 = pages[int(len(pages) * 0.95)] if pages else float("inf")
    if p95 > MOST_P95_BEFORE_MS:
        found.append(f"product pages took {p95:.0f} ms before the failure")
    timeouts = sum("PoolTimeout" in r for r in tables["spans"])
    if timeouts and head["truth"]["category"] not in HOLD_CONNECTIONS:
        found.append(f"{timeouts} pool timeouts this failure doesn't cause")
    leaks = Counter(m.group(0) for rows in tables.values() for r in rows for m in LEAKS.finditer(r))
    if leaks:
        found.append(f"gives the answer away: {dict(leaks)}")
    return found, f"{len(errors)} errors and {p95:.0f} ms before"


async def main() -> int:
    bad = 0
    async with make_pool(DATABASE_URL) as pool:
        for path in sorted(p for s in sys.argv[1:] or ("dev", "test") for p in (RECORDINGS / s).glob("*.xz")):
            head, tables = read(path)
            found, measured = problems(head, tables)
            # A loaded copy must trip the detector at the same moment for the same reason. Undone afterwards.
            async with pool.connection() as conn, conn.transaction(force_rollback=True):
                ws, _ = await load(conn, path, "Check")
                opened = datetime.fromisoformat(head["incident"]["opened_at"])
                titles = [s.title for s in await detect(conn, ws, opened, None)]
            if head["incident"]["title"] not in titles:
                found.append(f"a copy opens {titles} instead of {head['incident']['title']!r}")
            bad += bool(found)
            print(
                f"{'BAD' if found else 'ok '} {head['set']} {head['name']}: {measured} {'; '.join(found)}",
                flush=True,
            )
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
