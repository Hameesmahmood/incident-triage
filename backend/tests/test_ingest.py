import asyncio
import gzip
import logging
import time
from dataclasses import replace

import pytest
import uvicorn
from opentelemetry.exporter.otlp.proto.http import Compression
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.logging.handler import LoggingHandler
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import SimpleLogRecordProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

TRACE = "0af7651916cd43dd8448eb211c80319c"
SPAN = "b7ad6b7169203331"


@pytest.fixture
async def shop(signed_up):
    """An owner, their workspace path, and the headers an exporter in it would send."""
    owner = await signed_up()
    ws = (await owner.post("/api/workspaces", json={"name": "Shop"})).json()["id"]
    r = await owner.post(f"/api/workspaces/{ws}/ingest-tokens", json={"name": "shop"})
    assert r.status_code == 201, r.text
    owner.ws = f"/api/workspaces/{ws}"
    owner.otlp = {
        "authorization": f"Bearer {r.json()['token']}",
        "content-type": "application/x-protobuf",
    }
    return owner


@pytest.fixture
async def server(app):
    s = uvicorn.Server(uvicorn.Config(app, port=0, lifespan="off", log_level="error"))
    task = asyncio.create_task(s.serve())
    while not s.started:  # noqa: ASYNC110 (uvicorn offers only this flag)
        await asyncio.sleep(0.01)
    yield f"http://127.0.0.1:{s.servers[0].sockets[0].getsockname()[1]}"
    s.should_exit = True
    await task


def set_attrs(attributes, **values):
    for key, value in values.items():
        attributes.add(key=key).value.string_value = value


def one_span(trace=TRACE, span=SPAN, name="GET /orders", attribute="x") -> ExportTraceServiceRequest:
    req = ExportTraceServiceRequest()
    rs = req.resource_spans.add()
    set_attrs(rs.resource.attributes, **{"service.name": "shop-api"})
    s = rs.scope_spans.add().spans.add(trace_id=bytes.fromhex(trace), span_id=bytes.fromhex(span), name=name)
    s.start_time_unix_nano = time.time_ns()
    s.end_time_unix_nano = s.start_time_unix_nano + 25_000_000
    set_attrs(s.attributes, note=attribute)
    return req


def one_log(body: str, at: int | None = None) -> ExportLogsServiceRequest:
    req = ExportLogsServiceRequest()
    rl = req.resource_logs.add()
    set_attrs(rl.resource.attributes, **{"service.name": "shop-api"})
    record = rl.scope_logs.add().log_records.add(time_unix_nano=at or time.time_ns(), severity_number=9)
    record.body.string_value = body
    return req


async def test_real_exporters_deliver_a_failed_request(shop, server):
    headers = {"authorization": shop.otlp["authorization"]}
    resource = Resource.create({"service.name": "shop-api", "service.version": "1.4.0"})
    tracers, loggers = TracerProvider(resource=resource), LoggerProvider(resource=resource)
    tracers.add_span_processor(
        SimpleSpanProcessor(
            OTLPSpanExporter(f"{server}/v1/traces", headers=headers, compression=Compression.Gzip)
        )
    )
    loggers.add_log_record_processor(
        SimpleLogRecordProcessor(OTLPLogExporter(f"{server}/v1/logs", headers=headers))
    )
    log = logging.Logger("shop")
    log.addHandler(LoggingHandler(logger_provider=loggers))

    def handle_request() -> str:
        log.info("Deployed shop-api 1.4.0", extra={"event.name": "deploy", "version": "1.4.0"})
        tracer = tracers.get_tracer("shop")
        with (
            pytest.raises(ValueError),
            tracer.start_as_current_span("POST /orders") as root,
            tracer.start_as_current_span("price order"),
        ):
            log.error("Could not price order %s", 42)
            raise ValueError("no price for sku A-1")
        return f"{root.get_span_context().trace_id:032x}"

    trace_id = await asyncio.to_thread(handle_request)

    trace = (await shop.get(f"{shop.ws}/traces/{trace_id}")).json()
    root, child = trace["spans"]
    assert (root["name"], root["parent_id"], root["service"]) == ("POST /orders", None, "shop-api")
    assert (child["name"], child["parent_id"], child["status"]) == ("price order", root["span_id"], "error")
    assert child["events"][0]["attributes"]["exception.message"] == "no price for sku A-1"
    assert child["attributes"]["service.version"] == "1.4.0"

    [found] = (await shop.get(f"{shop.ws}/logs", params={"q": "could price", "severity": "error"})).json()[
        "logs"
    ]
    assert (found["body"], found["trace_id"]) == ("Could not price order 42", trace_id)
    assert found["span_id"] == child["span_id"]

    [change] = (await shop.get(f"{shop.ws}/changes")).json()
    assert (change["kind"], change["service"], change["summary"]) == (
        "deploy",
        "shop-api",
        "Deployed shop-api 1.4.0",
    )


async def test_a_retried_export_is_stored_once(shop):
    span, log = one_span().SerializeToString(), one_log("hello").SerializeToString()
    for _ in range(2):
        r = await shop.post(
            "/v1/traces", content=gzip.compress(span), headers=shop.otlp | {"content-encoding": "gzip"}
        )
        assert r.status_code == 200
        assert (await shop.post("/v1/logs", content=log, headers=shop.otlp)).status_code == 200
    assert len((await shop.get(f"{shop.ws}/traces/{TRACE}")).json()["spans"]) == 1
    assert len((await shop.get(f"{shop.ws}/logs")).json()["logs"]) == 1


async def test_values_postgres_cannot_store_do_not_lose_the_batch(shop):
    r = await shop.post(
        "/v1/traces", content=one_span(attribute="a\x00b").SerializeToString(), headers=shop.otlp
    )
    assert r.status_code == 200
    [span] = (await shop.get(f"{shop.ws}/traces/{TRACE}")).json()["spans"]
    assert span["attributes"]["note"] == "ab"
    long = "start " + "x" * 50_000 + " end"
    await shop.post("/v1/logs", content=one_log(long + "\x00").SerializeToString(), headers=shop.otlp)
    [log] = (await shop.get(f"{shop.ws}/logs")).json()["logs"]
    assert log["body"].startswith("start ") and log["body"].endswith(" end") and len(log["body"]) < 10_000


async def test_a_span_with_a_bad_id_is_reported_and_the_rest_kept(shop):
    req = one_span()
    req.MergeFrom(one_span(span="0000000000000000"))
    r = await shop.post("/v1/traces", content=req.SerializeToString(), headers=shop.otlp)
    assert r.status_code == 200
    assert ExportTraceServiceResponse.FromString(r.content).partial_success.rejected_spans == 1
    assert len((await shop.get(f"{shop.ws}/traces/{TRACE}")).json()["spans"]) == 1


async def test_ingest_refuses_bad_tokens_and_bad_bodies(shop):
    good = one_span().SerializeToString()

    async def status(content=good, **headers):
        return (await shop.post("/v1/traces", content=content, headers=shop.otlp | headers)).status_code

    assert await status(authorization="Bearer nope") == 401
    assert await status(authorization="") == 401
    assert await status(content=b"\xff\xff not protobuf") == 400
    assert await status(**{"content-encoding": "gzip"}) == 400
    assert await status(**{"content-type": "application/json"}) == 415
    assert await status(content=b"x" * 5_000_000) == 413
    bomb = gzip.compress(b"\0" * 50_000_000)
    assert await status(content=bomb, **{"content-encoding": "gzip"}) == 413


async def test_a_revoked_token_stops_working(shop):
    [token] = (await shop.get(f"{shop.ws}/ingest-tokens")).json()
    assert "token" not in token
    assert (await shop.delete(f"{shop.ws}/ingest-tokens/{token['id']}")).status_code == 204
    r = await shop.post("/v1/traces", content=one_span().SerializeToString(), headers=shop.otlp)
    assert r.status_code == 401
    assert (await shop.get(f"{shop.ws}/ingest-tokens")).json() == []


async def test_telemetry_is_private_to_its_workspace(shop, signed_up):
    await shop.post("/v1/traces", content=one_span().SerializeToString(), headers=shop.otlp)
    other = await signed_up("Grace")
    theirs = (await other.post("/api/workspaces", json={"name": "Other"})).json()["id"]
    for path in ("logs", "changes", "ingest-tokens", f"traces/{TRACE}"):
        assert (await other.get(f"{shop.ws}/{path}")).status_code == 404
    assert (await other.get(f"/api/workspaces/{theirs}/traces/{TRACE}")).status_code == 404
    [token] = (await shop.get(f"{shop.ws}/ingest-tokens")).json()
    assert (await other.delete(f"/api/workspaces/{theirs}/ingest-tokens/{token['id']}")).status_code == 404


async def test_only_admins_manage_ingest_tokens(shop, signed_up):
    invite = (await shop.post(f"{shop.ws}/invites", json={"role": "responder"})).json()["token"]
    responder = await signed_up("Grace")
    await responder.post("/api/invites/accept", json={"token": invite})
    assert (await responder.get(f"{shop.ws}/logs")).status_code == 200
    assert (await responder.get(f"{shop.ws}/ingest-tokens")).status_code == 403
    r = await responder.post(f"{shop.ws}/ingest-tokens", json={"name": "x"})
    assert r.status_code == 403


async def test_logs_page_without_gaps_or_repeats(shop):
    at = time.time_ns()
    # Every log shares one timestamp, the case a cursor on time alone gets wrong.
    for n in range(5):
        await shop.post("/v1/logs", content=one_log(f"line {n}", at).SerializeToString(), headers=shop.otlp)
    seen, cursor = [], None
    while True:
        params = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        page = (await shop.get(f"{shop.ws}/logs", params=params)).json()
        seen += [log["body"] for log in page["logs"]]
        if not (cursor := page["next_cursor"]):
            break
    assert sorted(seen) == [f"line {n}" for n in range(5)]
    assert (await shop.get(f"{shop.ws}/logs", params={"cursor": "junk"})).status_code == 400


async def test_odd_but_parseable_input_is_not_a_server_error(shop):
    req = one_span()
    req.resource_spans[0].scope_spans[0].spans[0].kind = -100
    req.resource_spans[0].scope_spans[0].spans[0].status.code = -100
    assert (
        await shop.post("/v1/traces", content=req.SerializeToString(), headers=shop.otlp)
    ).status_code == 200
    [span] = (await shop.get(f"{shop.ws}/traces/{TRACE}")).json()["spans"]
    assert (span["kind"], span["status"]) == ("unspecified", "unset")
    assert (await shop.get(f"{shop.ws}/logs", params={"q": "a\x00b"})).status_code == 400


async def test_a_flood_of_tiny_records_is_refused(shop):
    req = ExportLogsServiceRequest()
    records = req.resource_logs.add().scope_logs.add().log_records
    for _ in range(20_000):
        records.add()
    r = await shop.post("/v1/logs", content=req.SerializeToString(), headers=shop.otlp)
    assert r.status_code == 413
    assert (await shop.get(f"{shop.ws}/logs")).json()["logs"] == []


async def test_a_hosted_app_gives_ingest_tokens_only_to_listed_accounts(shop, app):
    original = app.state.settings
    try:
        app.state.settings = replace(original, live_run_emails=frozenset(["someone@example.com"]))
        assert (await shop.post(f"{shop.ws}/ingest-tokens", json={"name": "x"})).status_code == 403
        app.state.settings = replace(original, live_run_emails=frozenset([shop.user["email"]]))
        assert (await shop.post(f"{shop.ws}/ingest-tokens", json={"name": "x"})).status_code == 201
    finally:
        app.state.settings = original


async def test_a_flood_of_empty_wrappers_is_refused(shop):
    # Field 1 with no content, over and over: a million resources, or a million scopes in one resource.
    empties = b"\x0a\x00" * 1_000_000
    scopes = b"\x12\x00" * 1_000_000
    one_resource = b"\x0a" + _varint(len(scopes)) + scopes
    for body in (empties, one_resource):
        for path in ("/v1/traces", "/v1/logs"):
            r = await shop.post(path, content=body, headers=shop.otlp)
            assert r.status_code == 413


def _varint(n: int) -> bytes:
    out = b""
    while n > 127:
        out, n = out + bytes([n & 127 | 128]), n >> 7
    return out + bytes([n])
