"""Production observability helpers: X-Request-ID correlation, structured JSON logging, optional Sentry."""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from flask import Flask, g, has_request_context, request

REQUEST_ID_HEADER = "X-Request-ID"
_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

_SENSITIVE_LOG_KEYS = frozenset(
    {
        "authorization",
        "cookie",
        "set-cookie",
        "password",
        "password_hash",
        "secret",
        "secret_key",
        "token",
        "access_token",
        "refresh_token",
        "x-guest-token",
        "guest_token",
        "x-razorpay-signature",
        "razorpay_signature",
        "api_key",
        "api_secret",
        "key_secret",
        "webhook_secret",
        "smtp_password",
        "database_url",
    }
)


def _redact_value(key: str, value: Any) -> Any:
    if key.lower() in _SENSITIVE_LOG_KEYS:
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): _redact_value(str(k), v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_value(key, item) for item in value]
    return value


class StructuredJsonFormatter(logging.Formatter):
    """Emit single-line JSON log records with request correlation and secret redaction."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if has_request_context():
            req_id = getattr(g, "request_id", None)
            if req_id:
                payload["request_id"] = req_id
            payload["method"] = request.method
            payload["path"] = request.path

        extra_fields = getattr(record, "structured_fields", None)
        if isinstance(extra_fields, dict):
            for key, value in extra_fields.items():
                payload[str(key)] = _redact_value(str(key), value)

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str)


def _normalize_incoming_request_id(raw_value: str | None) -> str:
    if raw_value:
        cleaned = raw_value.strip()
        if _SAFE_REQUEST_ID_RE.match(cleaned):
            return cleaned
    return uuid.uuid4().hex


def _init_optional_sentry(app: Flask) -> None:
    dsn = (os.getenv("SENTRY_DSN") or "").strip()
    if not dsn:
        return
    try:
        import sentry_sdk  # type: ignore[import-not-found]
        from sentry_sdk.integrations.flask import FlaskIntegration  # type: ignore[import-not-found]

        traces_raw = (os.getenv("SENTRY_TRACES_SAMPLE_RATE") or "0.1").strip()
        try:
            traces_sample_rate = max(0.0, min(1.0, float(traces_raw)))
        except ValueError:
            traces_sample_rate = 0.1

        sentry_sdk.init(
            dsn=dsn,
            environment=str(app.config.get("APP_ENV", "development")),
            integrations=[FlaskIntegration()],
            traces_sample_rate=traces_sample_rate,
            send_default_pii=False,
        )
        app.logger.info("Sentry error tracking initialized.")
    except ImportError:
        app.logger.warning(
            "SENTRY_DSN is set but sentry-sdk is not installed; skipping Sentry initialization."
        )


def init_observability(app: Flask) -> None:
    """Attach X-Request-ID correlation, request timing logs, JSON formatter, and optional Sentry."""
    log_format = (os.getenv("LOG_FORMAT") or "").strip().lower()
    is_production = str(app.config.get("APP_ENV", "")).strip().lower() == "production"
    if log_format == "json" or (is_production and log_format != "text"):
        handler = logging.StreamHandler()
        handler.setFormatter(StructuredJsonFormatter())
        app.logger.handlers = [handler]
        app.logger.setLevel(logging.INFO)
        app.logger.propagate = False

    _init_optional_sentry(app)

    @app.before_request
    def _attach_request_context():
        g.request_id = _normalize_incoming_request_id(request.headers.get(REQUEST_ID_HEADER))
        g.request_start_ns = time.monotonic_ns()

    @app.after_request
    def _attach_request_id_and_log(response):
        req_id = getattr(g, "request_id", None)
        if req_id:
            response.headers.setdefault(REQUEST_ID_HEADER, req_id)

        start_ns = getattr(g, "request_start_ns", None)
        duration_ms = (
            round((time.monotonic_ns() - start_ns) / 1_000_000, 2)
            if isinstance(start_ns, int)
            else None
        )
        # Skip noisy health check access logs unless failing.
        if request.path not in ("/api/health",) or response.status_code >= 400:
            app.logger.info(
                "http_request",
                extra={
                    "structured_fields": {
                        "event": "http_request",
                        "status_code": response.status_code,
                        "duration_ms": duration_ms,
                    }
                },
            )
        return response
