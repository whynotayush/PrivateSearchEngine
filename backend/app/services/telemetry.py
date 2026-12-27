"""Optional privacy-safe OpenTelemetry tracing (zero raw query PII, no-op when disabled)."""

from __future__ import annotations

import importlib
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from app.config import Settings

logger = logging.getLogger(__name__)

_TRACER: Any | None = None
_OTEL_ENABLED = False


def init_telemetry(settings: Settings) -> bool:
    """Initialize optional OpenTelemetry SDK exporter if enabled and installed."""
    global _TRACER, _OTEL_ENABLED
    if not settings.otel_enabled:
        _OTEL_ENABLED = False
        _TRACER = None
        return False
    try:
        trace_mod: Any = importlib.import_module("opentelemetry.trace")
        res_mod: Any = importlib.import_module("opentelemetry.sdk.resources")
        sdk_trace_mod: Any = importlib.import_module("opentelemetry.sdk.trace")
        export_mod: Any = importlib.import_module("opentelemetry.sdk.trace.export")

        resource = res_mod.Resource.create({"service.name": settings.otel_service_name})
        provider = sdk_trace_mod.TracerProvider(resource=resource)
        if settings.otel_exporter_endpoint.strip():
            otlp_mod: Any = importlib.import_module(
                "opentelemetry.exporter.otlp.proto.http.trace_exporter"
            )
            exporter = otlp_mod.OTLPSpanExporter(endpoint=settings.otel_exporter_endpoint.strip())
            provider.add_span_processor(export_mod.BatchSpanProcessor(exporter))
        trace_mod.set_tracer_provider(provider)
        _TRACER = trace_mod.get_tracer(settings.otel_service_name)
        _OTEL_ENABLED = True
        logger.info("OpenTelemetry tracing enabled for %s", settings.otel_service_name)
        return True
    except ImportError:
        logger.warning(
            "PSE_OTEL_ENABLED=true but OpenTelemetry SDK extras are not installed; using no-op."
        )
        _OTEL_ENABLED = False
        _TRACER = None
        return False


def current_trace_ids() -> tuple[str | None, str | None]:
    """Return (trace_id_hex, span_id_hex) when an active OTel span exists."""
    if not _OTEL_ENABLED:
        return None, None
    try:
        trace_mod: Any = importlib.import_module("opentelemetry.trace")
        span = trace_mod.get_current_span()
        ctx = span.get_span_context() if span is not None else None
        if ctx is not None and ctx.is_valid:
            return f"{ctx.trace_id:032x}", f"{ctx.span_id:016x}"
    except Exception:
        return None, None
    return None, None


_FORBIDDEN_ATTRS = frozenset(
    {"query", "q", "raw_query", "authorization", "x-admin-token", "password", "secret", "token"}
)


def _sanitize_attrs(attributes: dict[str, Any] | None) -> dict[str, Any]:
    if not attributes:
        return {}
    clean: dict[str, Any] = {}
    for key, val in attributes.items():
        if key.lower() in _FORBIDDEN_ATTRS:
            continue
        if isinstance(val, (str, int, float, bool)):
            clean[key] = val[:128] if isinstance(val, str) else val
    return clean


@contextmanager
def start_span(name: str, attributes: dict[str, Any] | None = None) -> Iterator[None]:
    """Start a privacy-safe tracing span (drops PII/secret keys, no-op when disabled)."""
    if not _OTEL_ENABLED or _TRACER is None:
        yield
        return
    with _TRACER.start_as_current_span(name) as span:
        for k, v in _sanitize_attrs(attributes).items():
            span.set_attribute(k, v)
        yield
