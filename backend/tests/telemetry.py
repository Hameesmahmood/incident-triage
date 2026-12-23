"""Builds the OTLP requests a monitored system would send, at chosen times."""

import secrets
from datetime import datetime, timedelta

from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

KINDS = {"internal": 1, "server": 2, "client": 3, "consumer": 5}
SEVERITIES = {"info": 9, "warn": 13, "error": 17}


def nanos(at: datetime) -> int:
    return int(at.timestamp() * 1_000_000) * 1000


def set_attrs(attributes, values: dict) -> None:
    for key, value in values.items():
        attributes.add(key=key).value.string_value = str(value)


class Telemetry:
    """Collects spans and logs, then posts them with a workspace's ingest token."""

    def __init__(self):
        self.spans, self.logs = ExportTraceServiceRequest(), ExportLogsServiceRequest()

    def span(
        self,
        at: datetime,
        service="shop-api",
        name="POST /orders",
        ms=20,
        kind="server",
        error: str | None = None,
        trace: str | None = None,
        parent: str | None = None,
        exception: tuple[str, str] | None = None,
        **attributes,
    ) -> tuple[str, str]:
        trace, span = trace or secrets.token_hex(16), secrets.token_hex(8)
        rs = self.spans.resource_spans.add()
        set_attrs(rs.resource.attributes, {"service.name": service})
        s = rs.scope_spans.add().spans.add(
            trace_id=bytes.fromhex(trace), span_id=bytes.fromhex(span), name=name, kind=KINDS[kind]
        )
        if parent:
            s.parent_span_id = bytes.fromhex(parent)
        s.start_time_unix_nano = nanos(at)
        s.end_time_unix_nano = nanos(at + timedelta(milliseconds=ms))
        set_attrs(s.attributes, attributes)
        if error is not None:
            s.status.code, s.status.message = 2, error
        if exception:
            event = s.events.add(time_unix_nano=nanos(at), name="exception")
            set_attrs(event.attributes, {"exception.type": exception[0], "exception.message": exception[1]})
        return trace, span

    def log(
        self,
        at: datetime,
        body: str,
        service="shop-api",
        severity="info",
        event: str | None = None,
        trace: str | None = None,
        **attributes,
    ) -> None:
        rl = self.logs.resource_logs.add()
        set_attrs(rl.resource.attributes, {"service.name": service})
        r = rl.scope_logs.add().log_records.add(
            time_unix_nano=nanos(at), severity_number=SEVERITIES[severity], event_name=event or ""
        )
        r.body.string_value = body
        if trace:
            r.trace_id = bytes.fromhex(trace)
        set_attrs(r.attributes, {k.replace("__", "."): v for k, v in attributes.items()})

    async def send(self, client) -> None:
        for path, message in (("/v1/traces", self.spans), ("/v1/logs", self.logs)):
            r = await client.post(path, content=message.SerializeToString(), headers=client.otlp)
            assert r.status_code == 200, r.text
        self.__init__()
