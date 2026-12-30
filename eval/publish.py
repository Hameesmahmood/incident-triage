"""Condenses results files into the summary the app's Accuracy page shows (backend/triage/suite.json).

    backend/.venv/bin/python eval/publish.py eval/results/<pass 1>.json [<pass 2>.json ...]

Name the files of one measurement: every pass over the same recordings, with the same model.
"""

import json
import sys
from pathlib import Path
from statistics import mean, median

from scoring import interval

TARGET = Path(__file__).parent.parent / "backend/triage/suite.json"


def condense(files: list[Path]) -> dict:
    passes = [json.loads(Path(f).read_text()) for f in files]
    first = passes[0]
    for p in passes:
        if (
            any(p[k] != first[k] for k in ("set", "model"))
            or p["recordings"].keys() != first["recordings"].keys()
        ):
            raise SystemExit("These files are not passes of the same measurement")
        if len(p["runs"]) != len(p["recordings"]):
            raise SystemExit("A pass is missing runs, or has more than one for a recording")
    runs = [r for p in passes for r in p["runs"]]
    n = len(first["recordings"])
    return {
        "set": first["set"],
        "measured_at": first["started"],
        "commit": first["commit"],
        "recordings": n,
        "passes": len(passes),
        "agent": {
            "model": first["model"],
            **_score(runs, n),
            "inconclusive": sum(r["status"] == "inconclusive" for r in runs),
            "cost_usd": round(mean(r["cost_usd"] for r in runs), 4),
            "seconds": round(median(r["seconds"] for r in runs), 1),
        },
        # The rules answer the same every time, so one pass is all there is to count.
        "rules": _score(first["baseline"], n),
    }


def _score(rows: list[dict], n: int) -> dict:
    right = sum(r["correct"] for r in rows)
    low, high = interval(right / len(rows), n)
    by_category: dict[str, list[int]] = {}
    for r in rows:
        tally = by_category.setdefault(r["recording"].rsplit("-", 1)[0], [0, 0])
        tally[0] += r["correct"]
        tally[1] += 1
    return {
        "right": right,
        "runs": len(rows),
        "low": low,
        "high": high,
        "by_category": by_category,
        "evidence": {k: sum(r["evidence"][k] for r in rows) for k in ("tied", "contrast", "unrelated")},
    }


if __name__ == "__main__":
    TARGET.write_text(json.dumps(condense([Path(a) for a in sys.argv[1:]]), indent=1) + "\n")
    print(f"Wrote {TARGET}")
