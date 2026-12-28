"""Structured logging with request correlation and secret redaction.

Rules enforced here:
* every record carries the current request/job correlation id;
* values that look like secrets (passwords, tokens, cookies, API keys) are masked;
* document text is never logged by application code - only ids, sizes and counts.
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
from datetime import UTC, datetime

correlation_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("correlation_id", default=None)

_REDACTIONS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)bearer\s+[a-z0-9._\-]+"), "Bearer [REDACTED]"),
    (
        re.compile(
            r"(?i)(password|passwd|secret|token|api[_-]?key|authorization|cookie)"
            r"(\"?\s*[:=]\s*\"?)(?!Bearer \[)([^\s\",;]+)"
        ),
        r"\1\2[REDACTED]",
    ),
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "sk-[REDACTED]"),
    (re.compile(r"(?i)(dm_session|dm_csrf)=([^;\s]+)"), r"\1=[REDACTED]"),
    (re.compile(r"postgres(?:ql)?(\+\w+)?://([^:/@\s]+):([^@\s]+)@"), r"postgresql\1://\2:[REDACTED]@"),
]


def redact(text: str) -> str:
    for pattern, repl in _REDACTIONS:
        text = pattern.sub(repl, text)
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.correlation_id = correlation_id.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        cid = getattr(record, "correlation_id", None)
        if cid:
            payload["correlation_id"] = cid
        extra = getattr(record, "fields", None)
        if isinstance(extra, dict):
            payload.update({k: redact(str(v)) if isinstance(v, str) else v for k, v in extra.items()})
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        cid = getattr(record, "correlation_id", None)
        extra = getattr(record, "fields", None)
        tail = f" {extra}" if isinstance(extra, dict) and extra else ""
        return redact(f"{base}{' [' + cid + ']' if cid else ''}{tail}")


def configure_logging(level: str | None = None, json_logs: bool | None = None) -> None:
    from app.core.config import get_settings

    settings = get_settings()
    level = level or settings.log_level
    json_logs = settings.log_json if json_logs is None else json_logs
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RedactingFilter())
    handler.setFormatter(
        JsonFormatter() if json_logs else TextFormatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    for noisy in ("pdfminer", "PIL", "botocore", "urllib3", "httpx", "httpx2", "httpcore", "multipart", "alembic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # Uvicorn's access log duplicates our request log and prints query strings; keep ours only.
    logging.getLogger("uvicorn.access").disabled = True


def log_event(logger: logging.Logger, msg: str, level: int = logging.INFO, **fields: object) -> None:
    logger.log(level, msg, extra={"fields": fields})
