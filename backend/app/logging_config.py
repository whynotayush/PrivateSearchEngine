"""Structured, privacy-safe logging configuration with secret and query redaction."""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

_SENSITIVE_KV_RE = re.compile(
    r"(?i)(authorization|x-admin-token|api[_-]?key|password|secret|token)\s*[:=]\s*([^\s,;]+)"
)
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}")
_QUERY_PARAM_RE = re.compile(r"([?&](?:q|query|token|api_key|key)=)[^&\s\"']+", re.IGNORECASE)


def redact_sensitive(message: str) -> str:
    """Redact credentials, Bearer tokens, and raw search query parameters from logs."""
    cleaned = _SENSITIVE_KV_RE.sub(r"\1=[REDACTED]", message)
    cleaned = _BEARER_RE.sub("Bearer [REDACTED]", cleaned)
    return _QUERY_PARAM_RE.sub(r"\1[REDACTED]", cleaned)


class SafeJsonFormatter(logging.Formatter):
    """Emit structured JSON log lines with sensitive field redaction."""

    def format(self, record: logging.LogRecord) -> str:
        from app.services.telemetry import current_trace_ids

        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_sensitive(record.getMessage()),
        }
        trace_id, span_id = current_trace_ids()
        if trace_id and span_id:
            payload["trace_id"] = trace_id
            payload["span_id"] = span_id
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception"] = redact_sensitive(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str = "INFO") -> None:
    """Configure root logger for clean structured output without leaking secrets or queries."""
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(SafeJsonFormatter())

    root.handlers.clear()
    root.addHandler(handler)

    # Keep noisy HTTP client headers and raw ?q= URLs out of access logs
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
