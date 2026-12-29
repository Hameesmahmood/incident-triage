"""Writes the demo's content (backend/triage/demo.jsonl.xz) from the app's local database.

    backend/.venv/bin/python eval/export_demo.py

It takes the runs of 23 December: the sample shop was broken ten ways, one after another, each reporting to a
workspace of its own named "Run <failure> <time>". Here they become one workspace, and each run moves to a day
of its own, the last one staying on the 23rd: minutes apart, one failure would show on the chart of the next.
Apart from those dates, the incidents, the investigations and their costs are as they were. Ids are replaced,
and each verdict is what was really broken.
"""

import asyncio
import json
import lzma
import os
import re
from uuid import NAMESPACE_URL, UUID, uuid5

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from triage.seed_demo import DEMO

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://triage:triage@127.0.0.1:5435/triage")

RUNS = "SELECT id FROM workspaces WHERE name LIKE 'Run %:%:%'"
# Only incidents that were investigated: a crash that kept repeating opened ten more that never were.
INCIDENTS = f"SELECT incident_id FROM investigations WHERE workspace_id IN ({RUNS})"
INVESTIGATIONS = f"SELECT id FROM investigations WHERE workspace_id IN ({RUNS})"
QUERIES = {
    # Every service is in every run, so it is first seen in the first of the 11, ten days back.
    "services": "SELECT NULL AS workspace_id, service AS name,"
    " min(started_at) - interval '10 days' AS first_seen,"
    f" max(started_at) AS last_seen FROM spans WHERE workspace_id IN ({RUNS}) GROUP BY 2 ORDER BY 3",
    "spans": f"SELECT * FROM spans WHERE workspace_id IN ({RUNS}) ORDER BY started_at, span_id",
    "logs": f"SELECT * FROM logs WHERE workspace_id IN ({RUNS}) ORDER BY at, id",
    "changes": f"SELECT * FROM changes WHERE workspace_id IN ({RUNS}) ORDER BY at, id",
    "incidents": f"SELECT * FROM incidents WHERE id IN ({INCIDENTS}) ORDER BY opened_at",
    "signals": f"SELECT * FROM signals WHERE incident_id IN ({INCIDENTS}) ORDER BY first_seen, service, rule",
    "incident_events": f"SELECT * FROM incident_events WHERE incident_id IN ({INCIDENTS}) ORDER BY id",
    "investigations": f"SELECT * FROM investigations WHERE workspace_id IN ({RUNS}) ORDER BY started_at",
    "investigation_steps": f"SELECT * FROM investigation_steps WHERE investigation_id IN ({INVESTIGATIONS})"
    " ORDER BY investigation_id, n",
    "feedback": "SELECT i.id AS investigation_id, i.category IS NOT DISTINCT FROM t.truth AS correct,"
    " CASE WHEN i.category IS DISTINCT FROM t.truth THEN t.truth END AS category, '' AS note,"
    " i.finished_at AS at"
    " FROM investigations i JOIN workspaces w ON w.id = i.workspace_id,"
    " LATERAL (SELECT split_part(split_part(w.name, ' ', 2), ':', 1) AS truth) t"
    f" WHERE w.id IN ({RUNS}) ORDER BY i.started_at",
}
WORKSPACE = uuid5(NAMESPACE_URL, "incident-triage/demo")
OURS = ("id", "incident_id", "investigation_id")
# The first two are made by the database, the rest say who, and nobody else's account comes along.
# What tells which run a row is from.
BELONGS = ("workspace_id", "incident_id", "investigation_id")
LEFT_OUT = ("search", "event_id", "assignee_id", "actor_id", "requested_by")


def line(table: str, row: dict, back: int) -> str:
    """The row as it goes in the file, `back` days earlier. All dates are alike, also inside texts."""
    row = {k: v for k, v in row.items() if k not in LEFT_OUT}
    if table == "incident_events":
        del row["id"]
    if "workspace_id" in row:
        row["workspace_id"] = WORKSPACE
    for k in OURS:
        if isinstance(row.get(k), UUID):
            row[k] = uuid5(WORKSPACE, str(row[k]))
    text = json.dumps(row, default=str, separators=(",", ":"))
    text = re.sub(r"2026-12-(2[34])", lambda date: f"2026-12-{int(date[1]) - back}", text)
    return f"{table} {text}\n"


async def main() -> None:
    workspace = {"id": WORKSPACE, "name": "Sample shop (demo)", "is_demo": True, "keep_telemetry": True}
    async with await AsyncConnection.connect(DATABASE_URL, row_factory=dict_row) as conn:
        runs = await (await conn.execute(f"{RUNS} ORDER BY created_at DESC")).fetchall()
        days_back = {None: 0} | {run["id"]: n for n, run in enumerate(runs)}
        for table in ("incidents", "investigations"):
            for row in await (await conn.execute(f"SELECT id, workspace_id FROM {table}")).fetchall():
                if row["workspace_id"] in days_back:
                    days_back[row["id"]] = days_back[row["workspace_id"]]
        with lzma.open(DEMO, "wt") as f:
            f.write(f"workspaces {json.dumps(workspace, default=str)}\n")
            for table, query in QUERIES.items():
                rows = await (await conn.execute(query)).fetchall()
                f.writelines(
                    line(table, r, days_back[next((r[k] for k in BELONGS if r.get(k)), None)]) for r in rows
                )
                print(f"{table}: {len(rows)}")
    print(f"{DEMO.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    asyncio.run(main())
