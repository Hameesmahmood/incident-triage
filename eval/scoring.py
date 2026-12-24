"""How a run is scored. Final before anything ran on the test set.

The category is right or wrong. Each cited piece of evidence is one of:
- tied: it belongs to the failure. Its trace is one the shop noted as touched, or it is the change that caused
  the failure, or it is one of the symptoms below that no single request shows.
- contrast: it is from before the failure touched its first request, cited to show what normal looks like.
  Counted apart. A change is never contrast: citing a harmless one is a mistake.
- unrelated: anything else, including a harmless change or the misleading customer message.
Evidence precision is tied / (tied + unrelated).
"""

import math
import re
from datetime import datetime, timedelta
from uuid import UUID

from psycopg import AsyncConnection

# What a failure leaves in logs that belong to no request, matched against message and exception.
SYMPTOMS = {
    "db_unavailable": r"onnection refused|couldn't get a connection|Could not read the confirmation backlog",
    "db_pool_exhausted": r"couldn't get a connection|Could not read the confirmation backlog",
    "bad_deploy": r"\bKeyError\b",
    "config_change": r"Unknown tax region",
    "poison_message": r"Job \d+ failed on attempt|confirmations waiting",
    "deadlock": r"deadlock detected",
    "worker_crash": r"^Worker started|^Worker alive|confirmations waiting",
}
CAUSES = {"bad_deploy": ("deploy", "shop-api", None), "config_change": ("config_change", None, "tax_region")}
MESSAGE = "Contact form message"


async def judge(conn: AsyncConnection, ws: UUID, truth: dict, item: dict) -> str:
    """Which of the three a cited log, span, trace or change is."""
    at, category, trace = datetime.fromisoformat(item["at"]), truth["category"], item["trace_id"]
    if at < datetime.fromisoformat(truth["started_at"]) and item["kind"] != "change":
        return "contrast"
    if item["kind"] == "change":
        change = await _one(conn, "SELECT * FROM changes WHERE workspace_id = %s AND id = %s", ws, item["id"])
        kind, service, setting = CAUSES.get(category, (None, None, None))
        same = change["kind"] == kind and service in (None, change["service"])
        return "tied" if same and setting in (None, change["attributes"].get("setting")) else "unrelated"
    if item["kind"] == "log":
        log = await _one(conn, "SELECT * FROM logs WHERE workspace_id = %s AND id = %s", ws, item["id"])
        if log["body"].startswith(MESSAGE):
            return "unrelated"
        raised = [log["attributes"].get(k, "") for k in ("exception.type", "exception.message")]
        if category in SYMPTOMS and re.search(SYMPTOMS[category], " ".join([log["body"], *raised])):
            return "tied"
    if trace in truth["traces"] or (trace and await _held_up(conn, ws, category, trace)):
        return "tied"
    first = await _one(
        conn,
        "SELECT min(started_at) AS at FROM spans WHERE workspace_id = %s AND trace_id = ANY(%s)",
        ws,
        truth["traces"],
    )
    return "contrast" if first["at"] and at < first["at"] else "unrelated"


async def _held_up(conn: AsyncConnection, ws: UUID, category: str, trace: str) -> bool:
    """A trace the shop didn't note, but that waited because of the failure: a confirmation stuck behind the
    failing job or a dead worker, work the crash cut off (the span around it never arrived), or the
    transaction that won a deadlock."""
    spans = await (
        await conn.execute(
            "SELECT span_id, parent_id, service, kind, started_at, duration_ms, attributes FROM spans"
            " WHERE workspace_id = %s AND trace_id = %s",
            [ws, trace],
        )
    ).fetchall()
    if category in ("poison_message", "worker_crash"):
        starts = {s["span_id"]: s["started_at"] for s in spans}
        if any(
            s["kind"] == "consumer" and s["started_at"] - starts[s["parent_id"]] > timedelta(seconds=10)
            for s in spans
            if s["parent_id"] in starts
        ):
            return True
    if category == "worker_crash":
        ids = {s["span_id"] for s in spans}
        return any(
            s["service"] == "shop-worker" and s["parent_id"] and s["parent_id"] not in ids for s in spans
        )
    if category == "deadlock":
        return any(
            s["duration_ms"] > 500 and "UPDATE inventory" in s["attributes"].get("db.query.text", "")
            for s in spans
        )
    return False


async def _one(conn: AsyncConnection, sql: str, *args) -> dict:
    return await (await conn.execute(sql, args)).fetchone()


def interval(share: float, n: int) -> tuple[float, float]:
    """The 95% Wilson interval for a share seen over n recordings. Repeat runs of a recording don't add to n:
    they are not new incidents."""
    z = 1.96
    middle = (share + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(share * (1 - share) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, middle - half), min(1.0, middle + half)
