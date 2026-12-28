import json
from importlib import resources

from fastapi import APIRouter

from triage.auth import CurrentMember, Db

router = APIRouter(prefix="/api/workspaces/{ws}")

# Condensed from eval/results by eval/publish.py, because the recordings and the suite aren't deployed.
_SUITE = json.loads(resources.files("triage").joinpath("suite.json").read_text())


@router.get("/accuracy")
async def get_accuracy(m: CurrentMember, conn: Db):
    """The suite's result, the same for everyone, and this workspace's own verdicts on its investigations."""
    team = await (
        await conn.execute(
            "SELECT count(*) AS finished, count(f.*) AS judged, count(*) FILTER (WHERE f.correct) AS right,"
            " avg(r.cost_usd)::float AS cost_usd, percentile_cont(0.5) WITHIN GROUP"
            " (ORDER BY extract(epoch FROM r.finished_at - r.started_at)) AS seconds"
            " FROM investigations r LEFT JOIN feedback f ON f.investigation_id = r.id"
            " WHERE r.workspace_id = %s AND r.status IN ('diagnosed', 'inconclusive')",
            [m.workspace_id],
        )
    ).fetchone()
    # Under what it really was, as the suite counts: a wrong answer belongs to the failure it missed.
    rows = await conn.execute(
        "SELECT CASE WHEN f.correct THEN r.category ELSE f.category END AS category,"
        " count(*) FILTER (WHERE f.correct) AS right, count(*) AS total"
        " FROM investigations r JOIN feedback f ON f.investigation_id = r.id"
        " WHERE r.workspace_id = %s GROUP BY 1",
        [m.workspace_id],
    )
    by_category = {r["category"]: [r["right"], r["total"]] async for r in rows if r["category"]}
    return {"suite": _SUITE, "team": {**team, "by_category": by_category}}
