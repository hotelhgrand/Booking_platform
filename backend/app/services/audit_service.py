from __future__ import annotations

from typing import Any

from app.extensions import db
from app.models import AdminAuditLog, User
from app.models.base import ensure_utc, format_utc_iso
from app.services.booking_service import PROPERTY_TIMEZONE


def record_admin_audit(
    *,
    action_type: str,
    target_type: str,
    summary: str,
    actor_user_id: int | None = None,
    target_id: str | int | None = None,
    branch_id: int | None = None,
    reason: str | None = None,
    details: dict[str, Any] | None = None,
) -> AdminAuditLog:
    """Append an immutable administrative audit log entry into the current DB session."""
    cleaned_reason = reason.strip()[:500] if isinstance(reason, str) and reason.strip() else None
    merged_details: dict[str, Any] = dict(details) if isinstance(details, dict) else {}
    if branch_id is not None:
        merged_details.setdefault("branch_id", branch_id)
    cleaned_summary = str(summary).strip()[:255]
    if summary and len(str(summary).strip()) > 255:
        merged_details["full_summary"] = str(summary).strip()

    actor_email: str | None = None
    if actor_user_id is not None:
        actor = db.session.get(User, actor_user_id)
        if actor is not None:
            actor_email = actor.email

    entry = AdminAuditLog(
        actor_user_id=actor_user_id,
        actor_email=actor_email,
        action=str(action_type).strip()[:80],
        target_type=str(target_type).strip()[:50],
        target_id=str(target_id)[:80] if target_id is not None else None,
        target_label=cleaned_summary,
        reason=cleaned_reason,
        details=merged_details or None,
    )
    db.session.add(entry)
    return entry


def serialize_admin_audit(entry: AdminAuditLog) -> dict[str, Any]:
    """Serialize an AdminAuditLog record without exposing sensitive credentials."""
    parsed_details: dict[str, Any] | None = entry.details if isinstance(entry.details, dict) else None
    created_utc = ensure_utc(entry.created_at)
    created_ist = created_utc.astimezone(PROPERTY_TIMEZONE).isoformat() if created_utc else None

    actor_obj = getattr(entry, "actor", None)
    actor_payload = None
    if actor_obj is not None:
        actor_payload = {
            "id": actor_obj.id,
            "full_name": actor_obj.full_name,
            "email": actor_obj.email,
            "role": actor_obj.role,
        }

    summary = (
        (parsed_details or {}).get("full_summary")
        or entry.target_label
        or entry.action
    )
    branch_id = (parsed_details or {}).get("branch_id")

    return {
        "id": entry.id,
        "action": entry.action,
        "action_type": entry.action,
        "target_type": entry.target_type,
        "target_id": entry.target_id,
        "target_label": entry.target_label,
        "branch_id": branch_id,
        "reason": entry.reason,
        "summary": summary,
        "details": parsed_details,
        "actor_user_id": entry.actor_user_id,
        "actor_email": entry.actor_email,
        "actor_user": actor_payload,
        "created_at": format_utc_iso(entry.created_at),
        "created_at_ist": created_ist,
    }
