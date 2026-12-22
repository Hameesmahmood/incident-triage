"""Plain OpenTelemetry setup. Where to send it, and the token, come from the standard OTEL_* variables."""

import logging
import uuid

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.logging.handler import LoggingHandler
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from psycopg import AsyncConnection, AsyncCursor

tracer = trace.get_tracer("shop")


def setup() -> None:
    resource = Resource.create({"service.instance.id": uuid.uuid4().hex[:8]})
    tracers = TracerProvider(resource=resource)
    tracers.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(tracers)
    loggers = LoggerProvider(resource=resource)
    loggers.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger().addHandler(LoggingHandler(logger_provider=loggers))
    # These log every request, including its status code; the traces already carry that.
    for name in ("httpx", "uvicorn.access"):
        logging.getLogger(name).setLevel(logging.WARNING)
    # An exporter that can't send must not log its failure into the queue it can't send.
    exporter_log = logging.getLogger("opentelemetry")
    exporter_log.propagate = False
    exporter_log.addHandler(logging.StreamHandler())
    HTTPXClientInstrumentor().instrument()


async def query(conn: AsyncConnection, sql: str, args: tuple = ()) -> AsyncCursor:
    with tracer.start_as_current_span(
        f"{sql.split()[0]} shop",
        kind=trace.SpanKind.CLIENT,
        attributes={"db.system.name": "postgresql", "db.query.text": sql},
    ):
        return await conn.execute(sql, args)
