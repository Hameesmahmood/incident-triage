"""Rebuilds the published figures from the raw results of the final test: the tables in docs/RESULTS.md and
the chart in the README.

    backend/.venv/bin/python eval/report.py           # write them
    backend/.venv/bin/python eval/report.py --check   # fail if they differ from the raw results
"""

import json
import sys
from html import escape
from pathlib import Path
from statistics import mean, median

from scoring import interval

ROOT = Path(__file__).parent.parent
PASSES = sorted((ROOT / "eval/results").glob("test-2026-12-30T*.json"))
# As in the app (web/src/words.ts).
NAMES = {
    "db_unavailable": "Database unreachable",
    "db_pool_exhausted": "Connection pool used up",
    "dependency_slow": "Slow dependency",
    "dependency_errors": "Failing dependency",
    "bad_deploy": "Bad release",
    "config_change": "Wrong setting",
    "poison_message": "Stuck job",
    "deadlock": "Deadlock",
    "credential_expired": "Rejected credentials",
    "worker_crash": "Crashing worker",
}
START, END = "<!-- tables: eval/report.py -->\n", "<!-- end of tables -->\n"

THEMES = {
    "light": dict(surface="#fcfcfb", ink="#0b0b0b", ink2="#52514e", muted="#6f6d67", grid="#e1e0d9")
    | dict(agent="#257de0", rules="#f47230"),
    "dark": dict(surface="#1a1a19", ink="#f0efec", ink2="#c3c2b7", muted="#a09e97", grid="#2c2c2a")
    | dict(agent="#338ced", rules="#e76624"),
}


def kind(row: dict) -> str:
    return row["recording"].rsplit("-", 1)[0]


def tied(rows: list[dict]) -> tuple[int, int]:
    """Citations that belong to the failure, out of those that aren't there to show what is normal."""
    yes = sum(r["evidence"]["tied"] for r in rows)
    return yes, yes + sum(r["evidence"]["unrelated"] for r in rows)


def tables(passes: list[dict]) -> str:
    runs, rules = [r for p in passes for r in p["runs"]], passes[0]["baseline"]
    n = len(passes[0]["recordings"])

    def right(rows: list[dict]) -> str:
        yes = sum(r["correct"] for r in rows)
        low, high = interval(yes / len(rows), n)
        return f"{yes} of {len(rows)} ({low:.0%} to {high:.{0 if yes == len(rows) else 1}%})"

    def share(rows: list[dict]) -> str:
        yes, of = tied(rows)
        return f"{yes} of {of} ({yes / of:.0%})"

    cost, seconds = [r["cost_usd"] for r in runs], [r["seconds"] for r in runs]
    beside = sum(r["evidence"]["contrast"] for r in runs)
    stray = sum(r["evidence"]["unrelated"] > 0 for r in runs)
    out = [
        "| | Agent (Sonnet 5.6) | Rules, no AI |",
        "| --- | --- | --- |",
        f"| Right cause, out of ten (95% interval) | {right(runs)} | {right(rules)} |",
        f"| Inconclusive, or broken off | {sum(r['status'] != 'diagnosed' for r in runs)} | 0 |",
        f"| Evidence that belongs to the failure | {share(runs)} | {share(rules)} |",
        f"| Evidence cited to show what is normal | {beside} | 0 |",
        f"| Runs that cite something unrelated | {stray} of {len(runs)}"
        f" | {sum(r['evidence']['unrelated'] > 0 for r in rules)} of {len(rules)} |",
        f"| Cost of a run: mean (range) | ${mean(cost):.3f} (${min(cost):.3f} to ${max(cost):.3f}) | free |",
        f"| Time of a run: median (range) | {median(seconds):.0f} s ({min(seconds):.0f} to {max(seconds):.0f}) | not timed |",
        f"| Tool calls in a run: median (range) | {median(r['tool_calls'] for r in runs):.0f}"
        f" ({min(r['tool_calls'] for r in runs)} to {max(r['tool_calls'] for r in runs)}) | |",
        "",
        "| Failure | Agent right | Rules right | Agent's evidence | Rules' evidence | Mean cost | Median time |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for key in order(runs):
        a, b = [r for r in runs if kind(r) == key], [r for r in rules if kind(r) == key]
        out.append(
            f"| {NAMES[key]} | {sum(r['correct'] for r in a)} of {len(a)} | {sum(r['correct'] for r in b)} of {len(b)}"
            f" | {share(a)} | {share(b)} | ${mean(r['cost_usd'] for r in a):.3f} | {median(r['seconds'] for r in a):.0f} s |"
        )
    return "\n".join(out) + "\n"


def order(runs: list[dict]) -> list[str]:
    return sorted(NAMES, key=lambda k: median(r["seconds"] for r in runs if kind(r) == k), reverse=True)


def chart(passes: list[dict], t: dict) -> str:
    runs, rules = [r for p in passes for r in p["runs"]], passes[0]["baseline"]
    width, row, top, label = 820, 30, 156, 186
    bottom = top + row * len(NAMES)

    def time(v: float) -> float:
        return 206 + v / 60 * 270

    def part(v: float) -> float:
        return 536 + (v - 0.6) / 0.4 * 244

    def text(x: float, y: float, s: str, size: float, fill: str, more: str = "") -> str:
        return f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" {more}>{escape(s)}</text>'

    seconds, said = [r["seconds"] for r in runs], [sum(r["correct"] for r in x) for x in (runs, rules)]
    (a, a_of), (b, b_of) = tied(runs), tied(rules)
    title = f"The agent picked the right cause out of ten in {said[0]} of {len(runs)} runs, the plain rules in {said[1]} of {len(rules)}"
    desc = (
        f"By type of failure. Left: seconds each run took, from {min(seconds):.0f} to {max(seconds):.0f}, longest for a"
        f" crashing worker. Right: the share of cited evidence that belongs to the failure, {a / a_of:.0%} for the"
        f" agent and {b / b_of:.0%} for the rules."
    )
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{bottom + 40}"'
        f' viewBox="0 0 {width} {bottom + 40}" role="img" aria-labelledby="title desc"'
        " font-family='system-ui, -apple-system, \"Segoe UI\", sans-serif'>",
        f'<title id="title">{escape(title)}</title><desc id="desc">{escape(desc)}</desc>',
        f'<rect width="{width}" height="{bottom + 40}" rx="8" fill="{t["surface"]}"/>',
        text(24, 36, title, 17, t["ink"], 'font-weight="600"'),
        text(
            24,
            60,
            "So few mistakes can't show which is better. Where the two differ is below, on 40 recorded",
            13,
            t["ink2"],
        ),
        text(
            24,
            78,
            "failures of one sample shop. The rules answer the same way each time, so they ran once.",
            13,
            t["ink2"],
        ),
        text(time(0), top - 40, "Seconds for a run", 13, t["ink"], 'font-weight="600"'),
        text(time(0), top - 22, "each dot is one of the agent's 12, the line their median", 12, t["ink2"]),
        text(part(0.6), top - 40, "Evidence that belongs to the failure", 13, t["ink"], 'font-weight="600"'),
    ]
    for x, who in ((part(0.6) + 5, "agent"), (part(0.6) + 70, "rules")):
        out += [mark(who, x, top - 26, t), text(x + 10, top - 22, who, 12, t["ink2"])]
    for v in (0, 20, 40, 60):
        out.append(f'<path d="M{time(v):.1f} {top}V{bottom}" stroke="{t["grid"]}"/>')
        out.append(text(time(v), bottom + 18, f"{v} s" if v else "0", 11, t["muted"], 'text-anchor="middle"'))
    for v in (0.6, 0.7, 0.8, 0.9, 1):
        out.append(f'<path d="M{part(v):.1f} {top}V{bottom}" stroke="{t["grid"]}"/>')
        out.append(text(part(v), bottom + 18, f"{v:.0%}", 11, t["muted"], 'text-anchor="middle"'))
    for i, key in enumerate(order(runs)):
        y = top + row * i + row / 2
        mine = [r for r in runs if kind(r) == key]
        out.append(text(label, y + 4, NAMES[key], 12.5, t["ink"], 'text-anchor="end"'))
        out += [
            f'<circle cx="{time(r["seconds"]):.1f}" cy="{y}" r="4.5" fill="{t["agent"]}" fill-opacity=".45"/>'
            for r in mine
        ]
        middle = time(median(r["seconds"] for r in mine))
        out.append(f'<path d="M{middle:.1f} {y - 9}v18" stroke="{t["ink"]}" stroke-width="2"/>')
        shares = [yes / of for yes, of in (tied(mine), tied([r for r in rules if kind(r) == key]))]
        out.append(f'<path d="M{part(shares[0]):.1f} {y}H{part(shares[1]):.1f}" stroke="{t["muted"]}"/>')
        out += [mark(who, part(v), y, t) for who, v in zip(("rules", "agent"), reversed(shares), strict=True)]
    return "\n".join([*out, "</svg>"]) + "\n"


def mark(who: str, x: float, y: float, t: dict) -> str:
    """A dot for the agent and a diamond for the rules, so that colour isn't the only difference."""
    look = f'fill="{t[who]}" stroke="{t["surface"]}" stroke-width="1.5"'
    if who == "agent":
        return f'<circle cx="{x:.1f}" cy="{y}" r="5.5" {look}/>'
    return f'<path d="M{x:.1f} {y - 7}l7 7l-7 7l-7 -7z" {look}/>'


def main() -> None:
    passes = [json.loads(p.read_text()) for p in PASSES]
    page = ROOT / "docs/RESULTS.md"
    before, rest = page.read_text().split(START)
    files = {page: before + START + tables(passes) + END + rest.split(END)[1]}
    files |= {ROOT / f"docs/results-{name}.svg": chart(passes, t) for name, t in THEMES.items()}
    if sys.argv[1:] == ["--check"]:
        if wrong := [p.name for p, s in files.items() if not p.exists() or p.read_text() != s]:
            raise SystemExit(f"Not what the raw results give: {', '.join(wrong)}. Run eval/report.py")
        print("The published tables and charts match the raw results")
        return
    for path, content in files.items():
        path.write_text(content)
        print(f"Wrote {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
