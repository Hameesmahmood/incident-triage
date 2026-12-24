"""What the agent can do: read one workspace's telemetry between two moments, and submit a diagnosis.

Everything shown gets a short name (L3 a log, S7 a span, T2 a trace, C1 a change). The model cites those, so
it can't miscopy a long id, and a name that was never shown can't be cited.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from psycopg import DataError
from psycopg.errors import QueryCanceled
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, ConfigDict, ValidationError

from triage.categories import CATEGORIES

MAX_CHARS = 6_000
MAX_LINE = 400
_SEVERITIES = ("trace", "debug", "info", "warn", "error", "fatal")
# True of every request, so they say nothing about a failure.
_BORING = re.compile(
    r"^(url\.(scheme|full)|client\.|server\.|network\.|user_agent\.|service\.(name|instance)|http\.request\."
    r"method|http\.route|db\.system|exception\.)"
)
_ENDED = "started_at + duration_ms * interval '1 ms' <= %(as_of)s"


class _Input(BaseModel):
    """Every field is required and says so with null when it has no value, as strict tool schemas want."""

    model_config = ConfigDict(extra="forbid")


class SearchLogs(_Input):
    """Search the logs, newest first. Similar messages are also counted together, with when each was first
    and last seen, so one call shows both what is common and when it began. The query matches whole words in
    the message and in exception types and messages; use "quotes" for a phrase, OR between alternatives and
    -word to leave one out. min_severity "warn" also returns errors."""

    query: str | None
    service: str | None
    min_severity: Literal["info", "warn", "error"] | None
    start: str | None
    end: str | None
    limit: int | None


class FindTraces(_Input):
    """Find requests and jobs, newest first. A trace is returned when at least one of its spans matches every
    filter. operation is a span name, such as "GET /items". The result also counts the matching spans by
    service and operation."""

    service: str | None
    operation: str | None
    status: Literal["error", "ok"] | None
    min_duration_ms: int | None
    start: str | None
    end: str | None
    limit: int | None


class GetTrace(_Input):
    """Show one trace as a tree: each span's service, timing, status, details and exceptions, then its logs.
    trace is a name from an earlier result: a trace (T2), or a log or span (L3, S7) to open the trace it
    belongs to. A log marked (no trace) can't be opened."""

    trace: str


class ListChanges(_Input):
    """List the deploys and configuration changes that were announced, newest first. A change shortly before
    the trouble began is worth checking, but unrelated releases happen too."""

    start: str | None
    end: str | None


class CompareWindows(_Input):
    """Compare a service's operations in the minutes before a moment with the same number of minutes after it:
    how many, what share failed, and the 95th percentile duration."""

    service: str
    at: str
    minutes: int


class Evidence(_Input):
    ref: str
    shows: str


class SubmitDiagnosis(_Input):
    """Finish the investigation. evidence lists the names (L3, S7, T2, C1) that prove the cause, most
    convincing first, with what each one shows. Leave out what you ruled out; that belongs in the summary. Use
    the category "inconclusive" when the evidence doesn't support any cause."""

    category: Literal[(*CATEGORIES, "inconclusive")]
    summary: str
    evidence: list[Evidence]
    confidence: Literal["low", "medium", "high"]
    suggested_fix: str


TOOLS: dict[str, type[_Input]] = {
    "search_logs": SearchLogs,
    "find_traces": FindTraces,
    "get_trace": GetTrace,
    "list_changes": ListChanges,
    "compare_windows": CompareWindows,
    "submit_diagnosis": SubmitDiagnosis,
}


def definitions() -> list[dict]:
    """The tools as the API takes them. The same bytes every time, or the prompt cache would miss."""
    return [
        {
            "name": name,
            "description": " ".join(model.__doc__.split()),
            "strict": True,
            "input_schema": {k: v for k, v in model.model_json_schema().items() if k != "description"},
        }
        for name, model in TOOLS.items()
    ]


@dataclass
class Output:
    text: str
    is_error: bool = False
    refs: dict[str, dict] = field(default_factory=dict)


class BadInput(Exception):
    """Something the model can put right; the message is for it."""


class Toolbox:
    def __init__(
        self, pool: AsyncConnectionPool, workspace_id: UUID, window_start: datetime, as_of: datetime
    ):
        self._pool = pool
        self._scope = {"ws": workspace_id, "from": window_start, "as_of": as_of}
        self.window_start, self.as_of = window_start, as_of
        self.refs: dict[str, dict] = {}
        self._names: dict[tuple[str, str], str] = {}
        self.diagnosis: dict | None = None

    async def call(self, name: str, args: Any) -> Output:
        if name not in TOOLS:
            return Output(f"There is no tool called {name}.", is_error=True)
        try:
            parsed = TOOLS[name].model_validate(args)
            shown: dict[str, dict] = {}
            text = await getattr(self, f"_{name}")(parsed, shown)
            return Output(text, refs=shown)
        except ValidationError as e:
            problems = "; ".join(f"{'.'.join(map(str, p['loc']))}: {p['msg']}" for p in e.errors())
            return Output(f"Invalid input. {problems}", is_error=True)
        except BadInput as e:
            return Output(str(e), is_error=True)
        except DataError:
            return Output("Invalid input: a value can't be searched for.", is_error=True)
        except QueryCanceled:
            return Output("That took too long. Narrow it with a service or a shorter time.", is_error=True)

    async def _rows(self, sql: str, **args) -> list[dict]:
        async with self._pool.connection() as conn:
            await conn.execute("SET TRANSACTION READ ONLY")
            await conn.execute("SET LOCAL statement_timeout = '10s'")
            return await (await conn.execute(sql, {**self._scope, **args})).fetchall()

    def _name(self, shown: dict, kind: str, id: str, trace_id: str | None, **more) -> str:
        """The short name for something about to be shown."""
        name = self._names.get((kind, id))
        if name is None:
            letter = kind[0].upper()
            name = f"{letter}{1 + sum(1 for k, _ in self._names if k == kind)}"
            self._names[kind, id] = name
            self.refs[name] = {"kind": kind, "id": id, "trace_id": trace_id, **more}
        shown[name] = self.refs[name]
        return name

    def _time(self, text: str | None, default: datetime) -> datetime:
        """A full ISO time, or a time of day, which means the last such moment before the run began."""
        if text is None:
            return default
        text = text.strip().removesuffix("Z")
        try:
            if "-" in text:
                at = datetime.fromisoformat(text)
                return at if at.tzinfo else at.replace(tzinfo=UTC)
            time = datetime.strptime(text, "%H:%M:%S.%f" if "." in text else "%H:%M:%S").time()  # noqa: DTZ007
        except ValueError as e:
            raise BadInput(f"{text!r} is not a time. Use HH:MM:SS, in UTC.") from e
        at = datetime.combine(self.as_of.astimezone(UTC).date(), time, UTC)
        return at if at <= self.as_of else at - timedelta(days=1)

    def _range(self, start: str | None, end: str | None) -> dict:
        # The run's own limits are in every query as well; these only narrow them.
        return {"start": self._time(start, self.window_start), "end": self._time(end, self.as_of)}

    async def _search_logs(self, q: SearchLogs, shown: dict) -> str:
        where = (
            "workspace_id = %(ws)s AND at >= %(from)s AND at <= %(as_of)s"
            " AND at >= %(start)s AND at <= %(end)s"
        )
        if q.query:
            where += " AND search @@ websearch_to_tsquery('simple', %(query)s)"
        if q.service:
            where += " AND service = %(service)s"
        if q.min_severity:
            where += " AND severity = ANY(%(severities)s)"
        args = {
            **self._range(q.start, q.end),
            "query": q.query,
            "service": q.service,
            "severities": list(_SEVERITIES[_SEVERITIES.index(q.min_severity or "info") :]),
            "limit": _clamp(q.limit, 15, 50),
        }
        groups = await self._rows(
            "SELECT severity, service, regexp_replace(body, '[0-9]+', '#', 'g') AS pattern, count(*) AS n,"
            " min(at) AS first, max(at) AS last, sum(count(*)) OVER () AS total, count(*) OVER () AS kinds"
            f" FROM logs WHERE {where} GROUP BY 1, 2, 3 ORDER BY n DESC, first LIMIT 12",
            **args,
        )
        if not groups:
            return "No logs match."
        rows = await self._rows(
            "SELECT id, at, service, severity, body, trace_id, attributes FROM logs"
            f" WHERE {where} ORDER BY at DESC, id DESC LIMIT %(limit)s",
            **args,
        )
        head = [f"{groups[0]['total']} logs match, of {groups[0]['kinds']} kinds. The most common:"]
        head += [
            f"{g['n']} × {g['severity']} {g['service']} {_flat(g['pattern'], 160)}"
            f" ({_clock(g['first'])} to {_clock(g['last'])})"
            for g in groups
        ]

        def line(r: dict) -> str:
            name = self._name(shown, "log", r["id"], r["trace_id"], at=r["at"].isoformat())
            alone = "" if r["trace_id"] else " (no trace)"
            return f"{name} {_clock(r['at'])} {r['severity']} {r['service']} {_describe_log(r)}{alone}"

        return _fit([*head, "", "Newest first:"], rows, line, "logs")

    async def _find_traces(self, q: FindTraces, shown: dict) -> str:
        where = f"workspace_id = %(ws)s AND started_at >= %(from)s AND {_ENDED}"
        where += " AND started_at >= %(start)s AND started_at <= %(end)s"
        if q.service:
            where += " AND service = %(service)s"
        if q.operation:
            where += " AND name = %(operation)s"
        if q.status:
            where += f" AND status {'=' if q.status == 'error' else '<>'} 'error'"
        if q.min_duration_ms is not None:
            where += " AND duration_ms >= %(min_ms)s"
        args = {
            **self._range(q.start, q.end),
            "service": q.service,
            "operation": q.operation,
            "min_ms": q.min_duration_ms,
            "limit": _clamp(q.limit, 10, 30),
        }
        groups = await self._rows(
            "SELECT service, name, count(*) AS n, min(started_at) AS first, max(started_at) AS last,"
            " percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) AS median"
            f" FROM spans WHERE {where} GROUP BY 1, 2 ORDER BY n DESC, first LIMIT 12",
            **args,
        )
        if not groups:
            return "No spans match."
        rows = await self._rows(
            f"WITH hits AS (SELECT trace_id, max(started_at) AS latest FROM spans WHERE {where}"
            " GROUP BY trace_id ORDER BY latest DESC, trace_id LIMIT %(limit)s)"
            " SELECT DISTINCT ON (h.latest, h.trace_id) h.trace_id, s.service, s.name, s.started_at,"
            " s.duration_ms, count(*) OVER t AS spans,"
            " count(*) FILTER (WHERE s.status = 'error') OVER t AS errors"
            " FROM hits h JOIN spans s ON s.workspace_id = %(ws)s AND s.trace_id = h.trace_id"
            f" AND s.{_ENDED.replace('duration_ms', 's.duration_ms')} WINDOW t AS (PARTITION BY h.trace_id)"
            " ORDER BY h.latest DESC, h.trace_id, s.started_at, s.parent_id NULLS FIRST",
            **args,
        )
        head = ["Matching spans by operation:"]
        head += [
            f"{g['n']} × {g['service']} {_flat(g['name'], 80)}, median {g['median']:.0f} ms"
            f" ({_clock(g['first'])} to {_clock(g['last'])})"
            for g in groups
        ]

        def line(r: dict) -> str:
            name = self._name(shown, "trace", r["trace_id"], r["trace_id"], at=r["started_at"].isoformat())
            return (
                f"{name} {_clock(r['started_at'])} {r['service']} {_flat(r['name'], 80)}"
                f" {r['duration_ms']:.0f} ms, {r['spans']} spans, {r['errors']} failed"
            )

        return _fit([*head, "", "Traces, newest first:"], rows, line, "traces")

    async def _get_trace(self, q: GetTrace, shown: dict) -> str:
        ref = self.refs.get(q.trace.strip())
        if ref is None:
            raise BadInput(f"{q.trace} has not been shown. Use a name from an earlier result.")
        if ref["trace_id"] is None:
            raise BadInput(f"{q.trace} is not part of a trace.")
        spans = await self._rows(
            "SELECT span_id, parent_id, service, name, kind, started_at, duration_ms, status, status_message,"
            " attributes, events FROM spans WHERE workspace_id = %(ws)s AND trace_id = %(trace)s"
            f" AND started_at >= %(from)s AND {_ENDED} ORDER BY started_at, parent_id NULLS FIRST LIMIT 300",
            trace=ref["trace_id"],
        )
        logs = await self._rows(
            "SELECT id, at, service, severity, body, trace_id, attributes FROM logs"
            " WHERE workspace_id = %(ws)s AND trace_id = %(trace)s"
            " AND at >= %(from)s AND at <= %(as_of)s ORDER BY at, id LIMIT 20",
            trace=ref["trace_id"],
        )
        began = min(x.get("started_at") or x["at"] for x in [*spans, *logs])
        title = self._name(shown, "trace", ref["trace_id"], ref["trace_id"], at=began.isoformat())

        def line(item: tuple[int, dict]) -> str:
            depth, s = item
            if "body" in s:
                name = self._name(shown, "log", s["id"], s["trace_id"], at=s["at"].isoformat())
                return f"{name} {_clock(s['at'])} {s['severity']} {s['service']} {_describe_log(s)}"
            name = self._name(shown, "span", s["span_id"], ref["trace_id"], at=s["started_at"].isoformat())
            return "  " * depth + f"{name} {_clock(s['started_at'])} {_describe_span(s, '  ' * depth)}"

        return _fit([f"{title}:"], [*_tree(spans), *((0, x) for x in logs)], line, "spans and logs")

    async def _list_changes(self, q: ListChanges, shown: dict) -> str:
        rows = await self._rows(
            "SELECT id, at, service, kind, summary, attributes FROM changes WHERE workspace_id = %(ws)s"
            " AND at >= %(from)s AND at <= %(as_of)s AND at >= %(start)s AND at <= %(end)s"
            " ORDER BY at DESC, id LIMIT 50",
            **self._range(q.start, q.end),
        )
        if not rows:
            return "No changes were announced in that time."

        def line(r: dict) -> str:
            name = self._name(shown, "change", r["id"], None, at=r["at"].isoformat())
            return f"{name} {_clock(r['at'])} {r['kind']} {r['service']} {_flat(r['summary'], MAX_LINE)}"

        return _fit([], rows, line, "changes")

    async def _compare_windows(self, q: CompareWindows, shown: dict) -> str:
        at, length = self._time(q.at, self.as_of), timedelta(minutes=_clamp(q.minutes, 5, 30))
        rows = await self._rows(
            "SELECT name, kind,"
            " count(*) FILTER (WHERE NOT later) AS n0, count(*) FILTER (WHERE later) AS n1,"
            " count(*) FILTER (WHERE NOT later AND status = 'error') AS e0,"
            " count(*) FILTER (WHERE later AND status = 'error') AS e1,"
            " percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) FILTER (WHERE NOT later) AS p0,"
            " percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) FILTER (WHERE later) AS p1"
            " FROM (SELECT *, started_at >= %(at)s AS later FROM spans WHERE workspace_id = %(ws)s"
            f" AND service = %(service)s AND started_at >= %(from)s AND {_ENDED}"
            " AND started_at >= %(at)s - %(length)s AND started_at < %(at)s + %(length)s) s"
            " GROUP BY name, kind ORDER BY count(*) DESC, name LIMIT 20",
            service=q.service,
            at=at,
            length=length,
        )
        if not rows:
            return f"No spans from {q.service} around that time."
        first, last = max(at - length, self.window_start), min(at + length, self.as_of)
        # The two sides can differ in length near the edge of what the run may see, so counts alone mislead.
        head = (
            f"{q.service}, {_clock(first)} to {_clock(at)} → {_clock(at)} to {_clock(last)}."
            " Count, share that failed, 95th percentile ms:"
        )

        def line(r: dict) -> str:
            return (
                f"{_flat(r['name'], 80)} ({r['kind']}): {r['n0']} → {r['n1']},"
                f" {_share(r['e0'], r['n0'])} → {_share(r['e1'], r['n1'])}, {_ms(r['p0'])} → {_ms(r['p1'])}"
            )

        return _fit([head], rows, line, "operations")

    async def _submit_diagnosis(self, q: SubmitDiagnosis, shown: dict) -> str:
        unknown = [e.ref for e in q.evidence if e.ref not in self.refs]
        if unknown:
            raise BadInput(
                f"Not accepted: {', '.join(unknown)} was never shown to you. Cite only names from results."
            )
        if "<parameter" in q.summary:
            raise BadInput(
                "Not accepted: other fields were written inside the summary. Keep the summary to plain"
                " sentences and put the evidence in the evidence field, as a list."
            )
        if not q.evidence and q.category != "inconclusive":
            raise BadInput("Not accepted: cite the evidence, or use the category inconclusive.")
        self.diagnosis = {
            **q.model_dump(exclude={"evidence"}),
            "evidence": [{"ref": e.ref, **self.refs[e.ref], "shows": e.shows} for e in q.evidence],
        }
        return "Accepted."


def _fit(head: list[str], rows: list, line: Callable[[Any], str], what: str) -> str:
    """As many rows as fit. A row gets its name only when it is shown, so nothing unseen can be cited."""
    lines, used = list(head), sum(len(x) + 1 for x in head)
    for i, row in enumerate(rows):
        if used > MAX_CHARS - MAX_LINE:
            lines.append(f"({len(rows) - i} more {what} not shown; narrow the search to see them)")
            break
        lines.append(line(row))
        used += len(lines[-1]) + 1
    return "\n".join(lines)


def _tree(spans: list[dict]) -> list[tuple[int, dict]]:
    ids = {s["span_id"] for s in spans}
    children: dict[str | None, list[dict]] = {}
    for s in spans:
        children.setdefault(s["parent_id"] if s["parent_id"] in ids else None, []).append(s)
    ordered, stack, seen = [], [(0, s) for s in reversed(children.get(None, []))], set()
    while stack:
        depth, s = stack.pop()
        if s["span_id"] in seen:
            continue
        seen.add(s["span_id"])
        ordered.append((min(depth, 10), s))
        stack += [(depth + 1, c) for c in reversed(children.get(s["span_id"], []))]
    return ordered


def _describe_log(r: dict) -> str:
    text = _flat(r["body"], 200)
    if raised := _describe_exception(r["attributes"]):
        text += f" | {raised}"
    if details := _details(r["attributes"]):
        text += f" [{details}]"
    return text


def _describe_span(s: dict, indent: str) -> str:
    text = f"{s['service']} {_flat(s['name'], 80)} ({s['kind']}) {s['duration_ms']:.0f} ms"
    text += " ERROR" if s["status"] == "error" else ""
    text += f" {_flat(s['status_message'], 160)}" if s["status_message"] else ""
    if details := _details(s["attributes"]):
        text += f" [{details}]"
    for e in [e for e in s["events"] if e["name"] == "exception"][:1]:
        text += f"\n{indent}  ! {_describe_exception(e['attributes'])}"
    return text


def _details(attributes: dict) -> str:
    kept = (f"{k}={_flat(_plain(v), 100)}" for k, v in attributes.items() if not _BORING.match(k))
    return _flat(", ".join(kept), MAX_LINE)


def _describe_exception(attributes: dict) -> str:
    parts = [_plain(attributes[k]) for k in ("exception.type", "exception.message") if k in attributes]
    text = _flat(": ".join(parts), 200)
    where = _raised_at(attributes)
    return f"{text} | {where}" if where else text


def _plain(value) -> str:
    return value if isinstance(value, str) else json.dumps(value)


def _raised_at(attributes: dict) -> str | None:
    """The last line of the stack trace that is in the application rather than in a library."""
    frames = re.findall(
        r'File "([^"\n]{1,200})", line (\d+), in (\S+)', str(attributes.get("exception.stacktrace", ""))
    )
    own = [f for f in frames if "site-packages" not in f[0] and "/lib/python" not in f[0]]
    return f"raised at {own[-1][0]}:{own[-1][1]} in {own[-1][2]}" if own else None


def _flat(text: str, most: int) -> str:
    """One line, so text from the monitored system can't pass for a line of the tool's own."""
    text = " ".join(text.split())
    return text if len(text) <= most else text[: most - 1] + "…"


def _clamp(value: int | None, default: int, most: int) -> int:
    return default if value is None else max(1, min(value, most))


def _clock(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%H:%M:%S.%f")[:-3]


def _share(part: int, whole: int) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "-"


def _ms(value: float | None) -> str:
    return "-" if value is None else f"{value:.0f}"
