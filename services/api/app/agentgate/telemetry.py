import logging

from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from ..observability import JsonFormatter

log = logging.getLogger("agentgate")
tracer = trace.get_tracer("agentgate")
meter = metrics.get_meter("agentgate")
calls = meter.create_counter("agentgate.calls")
latency = meter.create_histogram("agentgate.duration", unit="ms")
rejected = meter.create_counter("agentgate.rejected")


def setup(endpoint):
    # Never enable automatic payload/header capture or SDK error dumps.
    logging.getLogger("mcp").setLevel(logging.CRITICAL)
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False
    provider = TracerProvider(resource=Resource.create({"service.name": "agentgate"}))
    if endpoint:
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint))
        )
    trace.set_tracer_provider(provider)
