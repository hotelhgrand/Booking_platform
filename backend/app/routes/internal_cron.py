"""Internal cron endpoints secured by CRON_SECRET for serverless schedulers (Vercel Cron / QStash)."""

from __future__ import annotations

import hmac
import os

from flask import Blueprint, current_app, jsonify, request

from app.routes.helpers import json_error
from app.services.booking_service import cancel_expired_unpaid_bookings

internal_cron_bp = Blueprint("internal_cron", __name__, url_prefix="/api/internal/cron")


def _verify_cron_bearer_secret() -> tuple | None:
    expected = (
        str(current_app.config.get("CRON_SECRET") or os.getenv("CRON_SECRET") or "").strip()
    )
    if not expected:
        return json_error(
            "cron_not_configured",
            "CRON_SECRET is not configured on this server.",
            503,
        )

    auth_header = (request.headers.get("Authorization") or "").strip()
    if not auth_header.startswith("Bearer "):
        return json_error("unauthorized", "Missing bearer authorization token.", 401)

    provided = auth_header[len("Bearer ") :].strip()
    if not provided or not hmac.compare_digest(provided, expected):
        return json_error("unauthorized", "Invalid cron authorization token.", 401)
    return None


@internal_cron_bp.route("/cancel-expired-unpaid", methods=["GET", "POST"])
def trigger_cancel_expired_unpaid():
    """Idempotently cancel confirmed online bookings left unpaid past the check-in grace window."""
    auth_err = _verify_cron_bearer_secret()
    if auth_err is not None:
        return auth_err

    dry_run = request.args.get("dry_run", "").strip().lower() in ("1", "true", "yes")
    try:
        summary = cancel_expired_unpaid_bookings(dry_run=dry_run)
    except ValueError as exc:
        return json_error("validation_error", str(exc), 400)

    current_app.logger.info(
        "cron_cancel_expired_unpaid",
        extra={
            "structured_fields": {
                "event": "cron_cancel_expired_unpaid",
                "dry_run": summary.get("dry_run"),
                "evaluated_count": summary.get("evaluated_count"),
                "cancelled_count": summary.get("cancelled_count"),
            }
        },
    )
    resp = jsonify(summary)
    resp.headers["Cache-Control"] = "no-store"
    return resp, 200
