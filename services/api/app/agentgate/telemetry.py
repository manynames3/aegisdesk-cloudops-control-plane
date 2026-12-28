import json
import logging
from itertools import accumulate

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from ..observability import JsonFormatter

log = logging.getLogger("agentgate")
tracer = trace.get_tracer("agentgate")
# Dedicated provider so the reviewer API's global instrumentation is unaffected.
reader = InMemoryMetricReader()
metric_provider = MeterProvider(metric_readers=[reader])
meter = metric_provider.get_meter("agentgate")
calls = meter.create_counter("agentgate.calls", description="Completed tool calls.")
latency = meter.create_histogram(
    "agentgate.duration", unit="ms", description="Tool call latency."
)
rejected = meter.create_counter(
    "agentgate.rejected",
    description="Rejected credentials, overloads and interrupted requests.",
)


# Establish a scrape baseline before the first failure so increase() sees it.
for reason in (
    "admission",
    "overload",
    "quota",
    "storage_unavailable",
    "timeout",
    "unauthorized",
    "identity_unavailable",
):
    rejected.add(0, {"outcome": reason})


def reject(outcome):
    rejected.add(1, {"outcome": outcome})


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


def exposition(ready):
    """Only bounded tool/outcome labels. Never send request or subject identifiers."""
    lines = [
        "# HELP agentgate_ready Policy and storage readiness.",
        "# TYPE agentgate_ready gauge",
        f"agentgate_ready {int(ready)}",
    ]
    data = reader.get_metrics_data()
    if data:
        for resource in data.resource_metrics:
            for scope in resource.scope_metrics:
                for metric in scope.metrics:
                    name, kind = {
                        "agentgate.calls": ("agentgate_calls_total", "counter"),
                        "agentgate.duration": (
                            "agentgate_duration_seconds",
                            "histogram",
                        ),
                        "agentgate.rejected": ("agentgate_rejected_total", "counter"),
                    }[metric.name]
                    lines.append(f"# HELP {name} {metric.description}")
                    lines.append(f"# TYPE {name} {kind}")
                    for point in metric.data.data_points:
                        labels = ",".join(
                            f"{key}={json.dumps(value)}"
                            for key, value in point.attributes.items()
                            if key in {"tool", "outcome"}
                        )
                        series = "{" + labels + "}" if labels else ""
                        if kind == "counter":
                            lines.append(f"{name}{series} {point.value}")
                        else:
                            bounds = (
                                *(b / 1000 for b in point.explicit_bounds),
                                "+Inf",
                            )
                            for limit, n in zip(
                                bounds, accumulate(point.bucket_counts), strict=True
                            ):
                                lines.append(
                                    f'{name}_bucket{{{labels},le="{limit}"}} {n}'
                                )
                            lines.extend(
                                [
                                    f"{name}_count{series} {point.count}",
                                    f"{name}_sum{series} {point.sum / 1000}",
                                ]
                            )
    return "\n".join(lines) + "\n"
