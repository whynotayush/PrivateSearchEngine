"""Structured, privacy-safe logging configuration."""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

_SENSITIVE_PATTERN = re.compile(
    r"(?i)(authorization|x-admin-token|api[_-]?key|password|secret|token)\s*[:=]\s*([^\s,;]+)"
)


def redact_sensitive(message: str) -> str:
    """Redact potential credential/token values from log strings."""
    return _SENSITIVE_PATTERN.sub(r"\1=[REDACTED]", message)


class SafeJsonFormatter(logging.Formatter):
    """Emit structured JSON log lines with sensitive field redaction."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_sensitive(record.getMessage()),
        }
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception"] = redact_sensitive(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str = "INFO") -> None:
    """Configure root logger for clean structured output without leaking secrets."""
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(SafeJsonFormatter())

    root.handlers.clear()
    root.addHandler(handler)

    # Keep noisy HTTP client headers out of standard info logs
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
