"""OTLP/HTTP ingest: what an OpenTelemetry exporter posts, turned into rows."""

import hashlib
import json
import math
import time
import zlib
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Request, Response
from google.protobuf.message import DecodeError, Message
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
    ExportLogsServiceResponse,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)

from triage.auth import token_hash
from triage.errors import ApiError

router = APIRouter()

PROTOBUF = "application/x-protobuf"
# Before and after decompression. Small messages grow about 75 times when parsed, so 4 MB of them already
# takes 300 MB of memory; parsing happens on the event loop, so only one body is ever in that state.
MAX_BODY = 4_000_000
MAX_RECORDS = 10_000  # an exporter sends 512 at a time by default
MAX_TEXT = 8_000
MAX_ATTRIBUTES = 64
MAX_EVENTS = 20
CHANGE_KINDS = ("deploy", "config_change")

# Lookups, not tuples: an OTLP enum can hold any integer.
_KINDS = {1: "internal", 2: "server", 3: "client", 4: "producer", 5: "consumer"}
_STATUSES = {1: "ok", 2: "error"}


@router.post("/v1/traces")
async def traces(request: Request) -> Response:
    workspace_id = await _workspace(request)
    rows, rejected = _span_rows(_parse(ExportTraceServiceRequest, await _body(request)))
    request.app.state.limits.ingest_records.spend(workspace_id, len(rows))
    async with request.app.state.pool.connection() as conn:
        await _touch_services(conn, workspace_id, [(r["service"], r["started_at"]) for r in rows])
        await conn.execute(
            "INSERT INTO spans SELECT %s, r.* FROM jsonb_to_recordset(%s::jsonb) AS r(trace_id text,"
            " span_id text, parent_id text, service text, name text, kind text, started_at timestamptz,"
            " duration_ms float8, status text, status_message text, attributes jsonb, events jsonb)"
            " ON CONFLICT DO NOTHING",
            [workspace_id, json.dumps(rows)],
        )
    reply = ExportTraceServiceResponse()
    if rejected:
        reply.partial_success.rejected_spans = rejected
        reply.partial_success.error_message = "Spans need a 16-byte trace id and an 8-byte span id"
    return Response(reply.SerializeToString(), media_type=PROTOBUF)


@router.post("/v1/logs")
async def logs(request: Request) -> Response:
    workspace_id = await _workspace(request)
    rows, changes = _log_rows(_parse(ExportLogsServiceRequest, await _body(request)))
    request.app.state.limits.ingest_records.spend(workspace_id, len(rows))
    async with request.app.state.pool.connection() as conn:
        await _touch_services(conn, workspace_id, [(r["service"], r["at"]) for r in rows])
        await conn.execute(
            "INSERT INTO logs SELECT %s, r.* FROM jsonb_to_recordset(%s::jsonb) AS r(id text, at timestamptz,"
            " service text, severity text, body text, trace_id text, span_id text, attributes jsonb)"
            " ON CONFLICT DO NOTHING",
            [workspace_id, json.dumps(rows)],
        )
        if changes:
            await conn.execute(
                "INSERT INTO changes SELECT %s, r.* FROM jsonb_to_recordset(%s::jsonb) AS r(id text,"
                " at timestamptz, service text, kind text, summary text, attributes jsonb)"
                " ON CONFLICT DO NOTHING",
                [workspace_id, json.dumps(changes)],
            )
    return Response(ExportLogsServiceResponse().SerializeToString(), media_type=PROTOBUF)


async def _workspace(request: Request) -> UUID:
    workspace_id = await _sender(request)
    request.app.state.limits.ingest_requests.spend(workspace_id)
    return workspace_id


async def _sender(request: Request) -> UUID:
    # Takes its own short connection: a slow upload must not hold one from the pool.
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and token:
        async with request.app.state.pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT id, workspace_id, last_used_at IS NULL"
                    " OR last_used_at < now() - interval '1 minute' AS stale"
                    " FROM ingest_tokens WHERE token_hash = %s AND revoked_at IS NULL",
                    [token_hash(token.strip())],
                )
            ).fetchone()
            if row:
                if row["stale"]:
                    await conn.execute(
                        "UPDATE ingest_tokens SET last_used_at = now() WHERE id = %s", [row["id"]]
                    )
                return row["workspace_id"]
    raise ApiError(401, "unauthenticated", "Send a valid ingest token as Authorization: Bearer <token>")


async def _body(request: Request) -> bytes:
    if request.headers.get("content-type", "").partition(";")[0].strip() != PROTOBUF:
        raise ApiError(415, "unsupported_media_type", f"Send OTLP as {PROTOBUF}")
    encoding = request.headers.get("content-encoding", "identity")
    if encoding not in ("identity", "gzip", "deflate"):
        raise ApiError(415, "unsupported_media_type", "Content-Encoding must be gzip or deflate")
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BODY:
            raise ApiError(413, "too_large", f"The body is over {MAX_BODY} bytes")
    if encoding == "identity":
        return bytes(raw)
    # Stops at the limit instead of inflating first and checking after. 47 accepts gzip and zlib headers.
    inflater = zlib.decompressobj(wbits=47)
    try:
        body = inflater.decompress(raw, MAX_BODY)
    except zlib.error as e:
        raise ApiError(400, "invalid_request", "The body could not be decompressed") from e
    if inflater.unconsumed_tail:
        raise ApiError(413, "too_large", f"The body is over {MAX_BODY} bytes once decompressed")
    if not inflater.eof:
        raise ApiError(400, "invalid_request", "The compressed body is cut short")
    return body


def _parse[M: Message](kind: type[M], body: bytes) -> M:
    try:
        return kind.FromString(body)
    except DecodeError as e:
        raise ApiError(400, "invalid_request", "The body is not a valid OTLP message") from e


async def _touch_services(conn, workspace_id: UUID, seen: list[tuple[str, str]]) -> None:
    # Sorted, so two exports naming the same services lock their rows in the same order.
    latest = sorted(dict(sorted(seen)).items())
    await conn.execute(
        "INSERT INTO services (workspace_id, name, last_seen)"
        " SELECT %s, * FROM unnest(%s::text[], %s::timestamptz[])"
        " ON CONFLICT (workspace_id, name)"
        " DO UPDATE SET last_seen = greatest(services.last_seen, excluded.last_seen)",
        [workspace_id, [name for name, _ in latest], [at for _, at in latest]],
    )


def _span_rows(message: ExportTraceServiceRequest) -> tuple[list[dict], int]:
    _limit(message.resource_spans, "scope_spans", "spans")
    rows, rejected = [], 0
    for rs in message.resource_spans:
        service, resource = _resource(rs.resource)
        for scope in rs.scope_spans:
            for s in scope.spans:
                if not (_valid(s.trace_id, 16) and _valid(s.span_id, 8)):
                    rejected += 1
                    continue
                start = s.start_time_unix_nano or time.time_ns()
                rows.append(
                    {
                        "trace_id": s.trace_id.hex(),
                        "span_id": s.span_id.hex(),
                        "parent_id": s.parent_span_id.hex() or None,
                        "service": service,
                        "name": _text(s.name),
                        "kind": _KINDS.get(s.kind, "unspecified"),
                        "started_at": _iso(start),
                        "duration_ms": max(s.end_time_unix_nano - start, 0) / 1e6,
                        "status": _STATUSES.get(s.status.code, "unset"),
                        "status_message": _text(s.status.message),
                        "attributes": _attributes(s.attributes) | resource,
                        "events": [
                            {
                                "name": _text(e.name),
                                "at": _iso(e.time_unix_nano),
                                "attributes": _attributes(e.attributes),
                            }
                            for e in s.events[:MAX_EVENTS]
                        ],
                    }
                )
    return rows, rejected


def _log_rows(message: ExportLogsServiceRequest) -> tuple[list[dict], list[dict]]:
    _limit(message.resource_logs, "scope_logs", "log_records")
    rows, changes = [], []
    for rl in message.resource_logs:
        service, resource = _resource(rl.resource)
        for scope in rl.scope_logs:
            for r in scope.log_records:
                nanos = r.time_unix_nano or r.observed_time_unix_nano or time.time_ns()
                body = _value(r.body)
                row = {
                    "at": _iso(nanos),
                    "service": service,
                    "severity": _severity(r.severity_number),
                    "body": body if isinstance(body, str) else _text(json.dumps(body)),
                    "trace_id": r.trace_id.hex() if _valid(r.trace_id, 16) else None,
                    "span_id": r.span_id.hex() if _valid(r.span_id, 8) else None,
                    "attributes": _attributes(r.attributes) | resource,
                }
                content = json.dumps([nanos, row], sort_keys=True).encode()
                row["id"] = hashlib.sha256(content).hexdigest()[:32]
                rows.append(row)
                event = r.event_name or row["attributes"].get("event.name")
                if event in CHANGE_KINDS:
                    changes.append(
                        {k: row[k] for k in ("id", "at", "service", "attributes")}
                        | {"kind": event, "summary": row["body"]}
                    )
    return rows, changes


def _limit(resources, scopes: str, records: str) -> None:
    # Level by level: millions of empty wrappers fit in a small body and are as slow to walk as records.
    if len(resources) <= MAX_RECORDS and sum(len(getattr(r, scopes)) for r in resources) <= MAX_RECORDS:
        total = sum(len(getattr(scope, records)) for r in resources for scope in getattr(r, scopes))
        if total <= MAX_RECORDS:
            return
    raise ApiError(413, "too_large", f"Send at most {MAX_RECORDS} records at a time")


def _resource(resource) -> tuple[str, dict]:
    attributes = _attributes(resource.attributes)
    # Repeated on every row, so keep only what tells one release or process from another.
    kept = {k: attributes[k] for k in ("service.version", "service.instance.id") if k in attributes}
    # One line: it ends up in incident titles and in what the agent reads.
    return " ".join(str(attributes.get("service.name", "")).split())[:200] or "unknown", kept


def _attributes(pairs) -> dict:
    return {_text(p.key): _value(p.value) for p in pairs[:MAX_ATTRIBUTES]}


def _value(v):
    match v.WhichOneof("value"):
        case None:
            return None
        case "string_value":
            return _text(v.string_value)
        case "double_value":
            # JSON has no NaN or infinity.
            return v.double_value if math.isfinite(v.double_value) else str(v.double_value)
        case "bytes_value":
            return _text(v.bytes_value.hex())
        case "array_value":
            return [_value(x) for x in v.array_value.values[:MAX_ATTRIBUTES]]
        case "kvlist_value":
            return _attributes(v.kvlist_value.values)
        case simple:
            return getattr(v, simple)


def _text(s: str) -> str:
    # Postgres can't store NUL in text or jsonb. Long text loses its middle: a stack trace's first and
    # last lines are the useful ones.
    s = s.replace("\0", "")
    return s if len(s) <= MAX_TEXT else f"{s[: MAX_TEXT // 2]}\n…\n{s[-MAX_TEXT // 2 :]}"


def _severity(number: int) -> str:
    # OTLP numbers severities 1-24 in bands of four; 0 means the sender didn't say.
    return (
        ("trace", "debug", "info", "warn", "error", "fatal")[min(number - 1, 23) // 4]
        if number > 0
        else "info"
    )


def _valid(raw_id: bytes, length: int) -> bool:
    return len(raw_id) == length and any(raw_id)


def _iso(nanos: int) -> str:
    return datetime.fromtimestamp(nanos / 1e9, UTC).isoformat()
