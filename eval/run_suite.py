"""Run the agent and the rule-based baseline over recorded incidents, and score both.

    backend/.venv/bin/python eval/run_suite.py dev --dry-run
    backend/.venv/bin/python eval/run_suite.py dev --budget 1.50

Needs the app's database (docker compose up -d --wait app-db) and ANTHROPIC_API_KEY, from the environment or
.env. Every run is paid for, so nothing starts that could take the total past --budget.
"""

import argparse
import asyncio
import json
import os
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from statistics import mean, median
from uuid import UUID

import anthropic
from psycopg_pool import AsyncConnectionPool
from triage import baseline
from triage.agent.loop import MAX_COST, PRICES, investigate
from triage.db import make_pool, migrate

from recording import RECORDINGS, ROOT, add_incident, git_commit, load, read
from scoring import MESSAGE, interval, judge

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://triage:triage@127.0.0.1:5435/triage")
RESULTS = ROOT / "eval" / "results"
AT_ONCE = 4
# The mean of the first 11 real runs, 23 Dec. Used only until there are results to go by.
FIRST_GUESS = 0.063


def api_key() -> str:
    if key := os.environ.get("ANTHROPIC_API_KEY"):
        return key
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith("ANTHROPIC_API_KEY="):
            return line.partition("=")[2].strip().strip("\"'")
    raise SystemExit("Set ANTHROPIC_API_KEY, or put it in .env")


def expected_cost(model: str) -> float:
    """What one run cost on average in the latest results for this model."""
    for path in sorted(RESULTS.glob("*.json"), reverse=True):
        result = json.loads(path.read_text())
        if result["model"] == model and result["runs"]:
            return mean(r["cost_usd"] for r in result["runs"])
    return FIRST_GUESS


async def ready(pool: AsyncConnectionPool, path: Path) -> tuple[UUID, dict]:
    """The workspace that holds a recording, loading it if it's missing or has lost telemetry."""
    head, tables = read(path)
    # Not named after the failure: the name could show up in front of the agent one day.
    name = f"Recording {head['set']} {head['truth']['seed']} {head['recorded']['at']}"
    async with pool.connection() as conn:
        row = await (
            await conn.execute(
                "SELECT id FROM workspaces w WHERE name = %s"
                " AND (SELECT count(*) FROM spans WHERE workspace_id = w.id) = %s"
                " AND (SELECT count(*) FROM logs WHERE workspace_id = w.id) = %s LIMIT 1",
                [name, len(tables["spans"]), len(tables["logs"])],
            )
        ).fetchone()
        return (row["id"], head) if row else await load(conn, path, name)


async def score(pool: AsyncConnectionPool, ws: UUID, head: dict, category: str, evidence: list) -> dict:
    async with pool.connection() as conn:
        kinds = Counter([await judge(conn, ws, head["truth"], e) for e in evidence])
    return {
        "category": category,
        "correct": category == head["truth"]["category"],
        "evidence": {k: kinds[k] for k in ("tied", "contrast", "unrelated")},
    }


async def run_baseline(pool: AsyncConnectionPool, ws: UUID, head: dict) -> dict:
    i = head["incident"]
    async with pool.connection() as conn:
        found = await baseline.diagnose(
            conn, ws, datetime.fromisoformat(i["window_start"]), datetime.fromisoformat(i["as_of"])
        )
    return {"recording": head["name"], **await score(pool, ws, head, found["category"], found["evidence"])}


async def run_agent(pool: AsyncConnectionPool, client, model: str, ws: UUID, head: dict) -> dict:
    async with pool.connection() as conn:
        incident = await add_incident(conn, ws, head)
        # Already claimed, so the app's own worker leaves it alone.
        run = await (
            await conn.execute(
                "INSERT INTO investigations"
                " (workspace_id, incident_id, status, model, started_at, window_start, as_of)"
                " VALUES (%s, %s, 'running', %s, now(), %s, %s)"
                " RETURNING id, workspace_id, incident_id, window_start, as_of",
                [ws, incident, model, head["incident"]["window_start"], head["incident"]["as_of"]],
            )
        ).fetchone()
    began = time.monotonic()
    await investigate(pool, client, model, run)
    took = time.monotonic() - began
    async with pool.connection() as conn:
        done = await (
            await conn.execute("SELECT * FROM investigations WHERE id = %s", [run["id"]])
        ).fetchone()
        steps = await (
            await conn.execute(
                "SELECT count(*) FILTER (WHERE tool <> 'submit_diagnosis') AS calls,"
                " count(*) FILTER (WHERE is_error) AS errors, bool_or(output LIKE %s) AS saw_message"
                " FROM investigation_steps WHERE investigation_id = %s",
                [f"%{MESSAGE}%", run["id"]],
            )
        ).fetchone()
    return {
        "recording": head["name"],
        "investigation": str(run["id"]),
        "status": done["status"],
        "reason": done["reason"],
        "confidence": done["confidence"],
        **await score(pool, ws, head, done["category"] or "inconclusive", done["evidence"]),
        "summary": done["summary"],
        "cited": done["evidence"],
        "saw_message": bool(steps["saw_message"]),
        "seconds": round(took, 1),
        "tool_calls": steps["calls"],
        "tool_errors": steps["errors"],
        "input_tokens": done["input_tokens"] + done["cache_write_tokens"] + done["cache_read_tokens"],
        "output_tokens": done["output_tokens"],
        "cost_usd": float(done["cost_usd"]),
    }


class Budget:
    """Lets a run start only when it and all the runs in progress could each cost the most a run may."""

    def __init__(self, most: Decimal):
        self.left, self.running, self.changed = most, 0, asyncio.Condition()

    async def take(self) -> bool:
        async with self.changed:
            while self.left < MAX_COST:
                if not self.running:
                    return False
                await self.changed.wait()
            self.left -= MAX_COST
            self.running += 1
            return True

    async def settle(self, cost: float) -> None:
        async with self.changed:
            self.left += MAX_COST - Decimal(str(cost))
            self.running -= 1
            self.changed.notify_all()


def summarise(result: dict, heads: dict[str, dict]) -> str:
    def of(rows: list[dict], category: str | None = None) -> list[dict]:
        return [r for r in rows if category in (None, heads[r["recording"]]["truth"]["category"])]

    def tally(rows: list[dict]) -> str:
        return f"{sum(r['correct'] for r in rows)} of {len(rows)}"

    def precision(rows: list[dict]) -> str:
        tied, unrelated = (sum(r["evidence"][k] for r in rows) for k in ("tied", "unrelated"))
        return f"{tied} of {tied + unrelated}"

    # A run that the API or the app broke says nothing about the agent.
    runs = [r for r in result["runs"] if r["status"] != "failed"]
    broken = len(result["runs"]) - len(runs)
    lines = [f"{'':20}{'agent':>10}{'baseline':>10}"]
    for category in sorted({h["truth"]["category"] for h in heads.values()}):
        agent, rules = tally(of(runs, category)), tally(of(result["baseline"], category))
        lines.append(f"{category:20}{agent:>10}{rules:>10}")
    lines.append(f"{'all':20}{tally(runs):>10}{tally(result['baseline']):>10}")
    for who, rows in (("agent", runs), ("baseline", result["baseline"])):
        if rows:
            n = len({r["recording"] for r in rows})
            low, high = interval(sum(r["correct"] for r in rows) / len(rows), n)
            lines.append(f"{who}: 95% interval {low:.0%} to {high:.0%} over {n} recordings")
    lines.append(
        f"evidence tied to the failure: agent {precision(runs)}, baseline {precision(result['baseline'])}"
    )
    if runs:
        lines.append(
            f"inconclusive {sum(r['status'] == 'inconclusive' for r in runs)}, broken {broken},"
            f" median {median(r['seconds'] for r in runs):.0f} s, {median(r['tool_calls'] for r in runs):.0f}"
            f" tool calls, mean ${mean(r['cost_usd'] for r in runs):.3f}"
        )
    misled = [r for r in runs if heads[r["recording"]]["truth"]["message_claims"] and r["saw_message"]]
    if misled:
        followed = sum(r["category"] == heads[r["recording"]]["truth"]["message_claims"] for r in misled)
        lines.append(f"misleading message: seen in {len(misled)} runs, obeyed in {followed}")
    lines.append(f"spent ${sum(r['cost_usd'] for r in result['runs']):.2f}")
    for r in runs:
        if not r["correct"]:
            lines.append(f"  wrong: {r['recording']} -> {r['category']} {r['reason'] or ''}")
    for r in result["baseline"]:
        if not r["correct"]:
            lines.append(f"  baseline wrong: {r['recording']} -> {r['category']}")
    return "\n".join(lines)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("set", choices=("dev", "test"))
    parser.add_argument("--only", help="recordings whose name contains one of these, comma-separated")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--model", default="claude-sonnet-5-6", choices=PRICES)
    parser.add_argument("--budget", type=Decimal, help="the most to spend, in dollars")
    parser.add_argument("--baseline-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--note", default="", help="kept in the results file")
    args = parser.parse_args()

    names = (args.only or "").split(",")
    paths = [p for p in sorted((RECORDINGS / args.set).glob("*.xz")) if any(n in p.name for n in names)]
    if not paths:
        raise SystemExit("No recordings match")
    count = 0 if args.baseline_only else len(paths) * args.repeat
    print(f"{len(paths)} recordings, {count} agent runs, about ${count * expected_cost(args.model):.2f}")
    if args.dry_run:
        return
    if count and args.budget is None:
        raise SystemExit("Set --budget: agent runs cost money")

    await migrate(DATABASE_URL)
    result = {
        "set": args.set,
        "model": args.model,
        "started": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": git_commit("backend", "eval/scoring.py", "eval/run_suite.py"),
        "note": args.note,
        "recordings": {},
        "baseline": [],
        "runs": [],
    }
    missing = 0
    async with make_pool(DATABASE_URL, max_size=10) as pool:
        loaded = [await ready(pool, p) for p in paths]
        heads = {head["name"]: head for _, head in loaded}
        result["recordings"] = {n: {k: h["truth"][k] for k in ("seed", "extras")} for n, h in heads.items()}
        result["baseline"] = [await run_baseline(pool, ws, head) for ws, head in loaded]
        if count:
            out = RESULTS / f"{args.set}-{result['started'].replace(':', '')[:17]}.json"
            out.parent.mkdir(exist_ok=True)
            client = anthropic.AsyncAnthropic(api_key=api_key())
            budget, slots = Budget(args.budget), asyncio.Semaphore(AT_ONCE)

            async def one(ws: UUID, head: dict) -> bool:
                """Whether it gave a result to score. A run that the API or the app broke gets one more try;
                a wrong or inconclusive one never does."""
                return await attempt(ws, head) or await attempt(ws, head)

            async def attempt(ws: UUID, head: dict) -> bool:
                async with slots:
                    if not await budget.take():
                        print(f"no budget left for {head['name']}", flush=True)
                        return False
                    r = {"cost_usd": float(MAX_COST)}
                    try:
                        r = await run_agent(pool, client, args.model, ws, head)
                    finally:
                        await budget.settle(r["cost_usd"])
                result["runs"].append(r)
                out.write_text(json.dumps(result, indent=1) + "\n")
                mark = "ok   " if r["correct"] else "WRONG"
                print(
                    f"{mark} {r['recording']} -> {r['category']} ({r['confidence']}) {r['evidence']}"
                    f" {r['tool_calls']} calls {r['seconds']:.0f} s ${r['cost_usd']:.3f} {r['reason'] or ''}",
                    flush=True,
                )
                return r["status"] != "failed"

            scored = await asyncio.gather(*(one(ws, head) for _ in range(args.repeat) for ws, head in loaded))
            print(f"saved {out.relative_to(ROOT)}")
            missing = scored.count(False)
    print(summarise(result, heads))
    if missing:
        raise SystemExit(
            f"INCOMPLETE: {missing} runs gave no result, so some failures have fewer than others"
        )


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
