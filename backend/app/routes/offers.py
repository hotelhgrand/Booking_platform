from datetime import date, datetime, timezone
import re

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from app.auth.decorators import authorize_branch_access, get_current_user, roles_required
from app.extensions import db
from app.models import Branch, PromotionalOffer
from app.models.promotional_offer import (
    format_offer_schedule_label,
    normalize_offer_weekdays,
)
from app.routes.helpers import (
    enforce_operations_read_rate_limit,
    get_json_body,
    json_error,
    parse_bool,
    parse_int,
    parse_optional_bool_query,
    resolve_authorized_branch,
)
from app.services.audit_service import record_admin_audit

offers_bp = Blueprint("offers", __name__, url_prefix="/api/offers")

_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_OFFER_TITLE_LENGTH = 140
MAX_OFFER_TEXT_LENGTH = 300
MAX_OFFER_BADGE_LENGTH = 40


def _format_dt(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.isoformat()


def serialize_promotional_offer(
    offer: PromotionalOffer,
    *,
    reference_time: datetime | None = None,
) -> dict:
    """Serialize a PromotionalOffer for Owner/Manager administration."""
    weekdays = list(offer.weekdays) if offer.weekdays else []
    return {
        "id": offer.id,
        "branch_id": offer.branch_id,
        "branch_name": offer.branch.name if offer.branch is not None else None,
        "branch_code": offer.branch.code if offer.branch is not None else None,
        "scope": "company_wide" if offer.branch_id is None else "branch",
        "title": offer.title,
        "marquee_text": offer.marquee_text,
        "badge_text": offer.badge_text,
        "start_date": offer.start_date.isoformat() if offer.start_date else None,
        "end_date": offer.end_date.isoformat() if offer.end_date else None,
        "weekdays": weekdays,
        "schedule_label": format_offer_schedule_label(
            start_date=offer.start_date,
            end_date=offer.end_date,
            weekdays=weekdays or None,
        ),
        "is_active": bool(offer.is_active),
        "is_currently_visible": offer.is_displayable_at(reference_time),
        "is_offering_day_today": offer.is_offering_day_at(reference_time),
        "display_status": offer.compute_display_status(reference_time),
        "created_by_user_id": offer.created_by_user_id,
        "created_by_name": offer.created_by.full_name if offer.created_by is not None else None,
        "updated_by_user_id": offer.updated_by_user_id,
        "created_at": _format_dt(offer.created_at),
        "updated_at": _format_dt(offer.updated_at),
    }


def _parse_optional_date(raw_val, field_name: str) -> tuple[date | None, tuple | None]:
    if raw_val is None or (isinstance(raw_val, str) and not raw_val.strip()):
        return None, None
    if not isinstance(raw_val, str) or not _DATE_ONLY_RE.fullmatch(raw_val.strip()):
        return None, json_error(
            "validation_error",
            f"{field_name} must be a valid YYYY-MM-DD date.",
            400,
        )
    try:
        return date.fromisoformat(raw_val.strip()), None
    except ValueError:
        return None, json_error(
            "validation_error",
            f"{field_name} must be a valid YYYY-MM-DD date.",
            400,
        )


def _parse_required_text(
    raw_val, field_name: str, *, max_length: int
) -> tuple[str | None, tuple | None]:
    if not isinstance(raw_val, str) or not raw_val.strip():
        return None, json_error("validation_error", f"{field_name} is required.", 400)
    cleaned = raw_val.strip()
    if len(cleaned) > max_length:
        return None, json_error(
            "validation_error",
            f"{field_name} must not exceed {max_length} characters.",
            400,
        )
    return cleaned, None


def _parse_optional_text(
    raw_val, field_name: str, *, max_length: int
) -> tuple[str | None, tuple | None]:
    if raw_val is None:
        return None, None
    if not isinstance(raw_val, str):
        return None, json_error("validation_error", f"{field_name} must be a string.", 400)
    cleaned = raw_val.strip()
    if not cleaned:
        return None, None
    if len(cleaned) > max_length:
        return None, json_error(
            "validation_error",
            f"{field_name} must not exceed {max_length} characters.",
            400,
        )
    return cleaned, None


def _parse_weekdays_payload(raw_val) -> tuple[list[int] | None, tuple | None]:
    if raw_val is None or raw_val == "":
        return None, None
    try:
        return normalize_offer_weekdays(raw_val), None
    except ValueError as exc:
        return None, json_error("validation_error", str(exc), 400)


def _resolve_offer_target_branch_for_write(
    raw_branch_id,
    user,
    *,
    has_branch_field: bool,
) -> tuple[int | None, tuple | None]:
    if user.role == "owner":
        if raw_branch_id is None or raw_branch_id == "":
            return None, None
        parsed_id, b_err = parse_int(raw_branch_id, "branch_id", required=True, minimum=1)
        if b_err is not None:
            return None, b_err
        branch = db.session.get(Branch, parsed_id)
        if branch is None:
            return None, json_error("branch_not_found", "Target branch was not found.", 404)
        if not branch.is_active:
            return None, json_error("branch_inactive", "Target branch is inactive.", 400)
        return branch.id, None

    # Branch manager can only post/manage offers for their own assigned branch.
    if user.branch_id is None:
        return None, json_error(
            "forbidden",
            "Branch manager account is not assigned to a branch.",
            403,
        )
    if not has_branch_field:
        return user.branch_id, None
    if raw_branch_id is None or raw_branch_id == "":
        return None, json_error(
            "forbidden",
            "Only the Owner can publish company-wide offers across all branches.",
            403,
        )
    parsed_id, b_err = parse_int(raw_branch_id, "branch_id", required=True, minimum=1)
    if b_err is not None:
        return None, b_err
    if parsed_id != user.branch_id:
        return None, json_error(
            "forbidden",
            "You can only manage offers for your assigned branch.",
            403,
        )
    return user.branch_id, None


@offers_bp.route("", methods=["GET"])
@roles_required("owner", "branch_manager")
def list_offers():
    """List promotional marquee offers scoped by role and branch access."""
    user = get_current_user()
    limit_err = enforce_operations_read_rate_limit("offers_list", user_id=user.id)
    if limit_err is not None:
        return limit_err

    branch, branch_err = resolve_authorized_branch(
        request.args.get("branch_id"),
        user,
        required_for_owner=False,
        allow_inactive_for_owner=True,
    )
    if branch_err is not None:
        return branch_err

    is_active_filter, active_err = parse_optional_bool_query(
        request.args.get("is_active"), "is_active"
    )
    if active_err is not None:
        return active_err

    stmt = (
        db.select(PromotionalOffer)
        .options(
            selectinload(PromotionalOffer.branch),
            selectinload(PromotionalOffer.created_by),
        )
        .order_by(PromotionalOffer.created_at.desc(), PromotionalOffer.id.desc())
    )
    if branch is not None:
        stmt = stmt.where(PromotionalOffer.branch_id == branch.id)
    elif user.role == "branch_manager":
        stmt = stmt.where(PromotionalOffer.branch_id == user.branch_id)

    if is_active_filter is not None:
        stmt = stmt.where(PromotionalOffer.is_active == is_active_filter)

    offers = db.session.execute(stmt).scalars().all()
    return jsonify({"offers": [serialize_promotional_offer(o) for o in offers]}), 200


@offers_bp.route("", methods=["POST"])
@roles_required("owner", "branch_manager")
def create_offer():
    """Create a scheduled or weekday-recurring promotional marquee offer."""
    user = get_current_user()
    payload, err = get_json_body()
    if err is not None:
        return err

    target_branch_id, branch_err = _resolve_offer_target_branch_for_write(
        payload.get("branch_id"),
        user,
        has_branch_field="branch_id" in payload,
    )
    if branch_err is not None:
        return branch_err

    title, title_err = _parse_required_text(
        payload.get("title"), "title", max_length=MAX_OFFER_TITLE_LENGTH
    )
    if title_err is not None:
        return title_err

    marquee_text, text_err = _parse_required_text(
        payload.get("marquee_text"), "marquee_text", max_length=MAX_OFFER_TEXT_LENGTH
    )
    if text_err is not None:
        return text_err

    badge_text, badge_err = _parse_optional_text(
        payload.get("badge_text"), "badge_text", max_length=MAX_OFFER_BADGE_LENGTH
    )
    if badge_err is not None:
        return badge_err

    start_date, sd_err = _parse_optional_date(payload.get("start_date"), "start_date")
    if sd_err is not None:
        return sd_err

    end_date, ed_err = _parse_optional_date(payload.get("end_date"), "end_date")
    if ed_err is not None:
        return ed_err

    if start_date is not None and end_date is not None and end_date < start_date:
        return json_error(
            "validation_error",
            "end_date must be on or after start_date.",
            400,
        )

    weekdays, wd_err = _parse_weekdays_payload(payload.get("weekdays"))
    if wd_err is not None:
        return wd_err

    if start_date is None and end_date is None and not weekdays:
        return json_error(
            "validation_error",
            "Please select an offer date period (start/end date) or at least one recurring weekday.",
            400,
        )

    is_active = True
    if "is_active" in payload and payload.get("is_active") is not None:
        is_active, active_err = parse_bool(payload.get("is_active"), "is_active", allow_null=False)
        if active_err is not None:
            return active_err

    offer = PromotionalOffer(
        branch_id=target_branch_id,
        title=title,
        marquee_text=marquee_text,
        badge_text=badge_text,
        start_date=start_date,
        end_date=end_date,
        weekdays=weekdays,
        is_active=bool(is_active),
        created_by_user_id=user.id,
        updated_by_user_id=user.id,
    )

    try:
        db.session.add(offer)
        db.session.flush()
        record_admin_audit(
            action_type="offer_created",
            target_type="promotional_offer",
            target_id=offer.id,
            branch_id=offer.branch_id,
            actor_user_id=user.id,
            summary=f"Created promotional offer '{offer.title}'",
            details={
                "start_date": offer.start_date.isoformat() if offer.start_date else None,
                "end_date": offer.end_date.isoformat() if offer.end_date else None,
                "weekdays": offer.weekdays,
                "is_active": bool(offer.is_active),
            },
        )
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        return json_error("validation_error", str(exc), 400)
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Database error while creating promotional offer")
        return json_error("database_error", "Could not create promotional offer.", 503)

    loaded = db.session.execute(
        db.select(PromotionalOffer)
        .options(
            selectinload(PromotionalOffer.branch),
            selectinload(PromotionalOffer.created_by),
        )
        .where(PromotionalOffer.id == offer.id)
    ).scalar_one()

    return (
        jsonify(
            {
                "message": "Promotional offer created successfully.",
                "offer": serialize_promotional_offer(loaded),
            }
        ),
        201,
    )


@offers_bp.route("/<int:offer_id>", methods=["PUT", "PATCH"])
@roles_required("owner", "branch_manager")
def update_offer(offer_id: int):
    """Update an existing promotional marquee offer with strict branch authorization."""
    user = get_current_user()
    offer = db.session.execute(
        db.select(PromotionalOffer)
        .options(
            selectinload(PromotionalOffer.branch),
            selectinload(PromotionalOffer.created_by),
        )
        .where(PromotionalOffer.id == offer_id)
    ).scalar_one_or_none()
    if offer is None:
        return json_error("not_found", "Promotional offer was not found.", 404)

    if offer.branch_id is None:
        if user.role != "owner":
            return json_error("forbidden", "Only the Owner can modify company-wide offers.", 403)
    elif not authorize_branch_access(offer.branch_id, user):
        return json_error("forbidden", "You do not have access to this branch offer.", 403)

    payload, err = get_json_body()
    if err is not None:
        return err

    if "branch_id" in payload:
        target_branch_id, branch_err = _resolve_offer_target_branch_for_write(
            payload.get("branch_id"),
            user,
            has_branch_field=True,
        )
        if branch_err is not None:
            return branch_err
        offer.branch_id = target_branch_id

    if "title" in payload:
        title, title_err = _parse_required_text(
            payload.get("title"), "title", max_length=MAX_OFFER_TITLE_LENGTH
        )
        if title_err is not None:
            return title_err
        offer.title = title

    if "marquee_text" in payload:
        marquee_text, text_err = _parse_required_text(
            payload.get("marquee_text"), "marquee_text", max_length=MAX_OFFER_TEXT_LENGTH
        )
        if text_err is not None:
            return text_err
        offer.marquee_text = marquee_text

    if "badge_text" in payload:
        badge_text, badge_err = _parse_optional_text(
            payload.get("badge_text"), "badge_text", max_length=MAX_OFFER_BADGE_LENGTH
        )
        if badge_err is not None:
            return badge_err
        offer.badge_text = badge_text

    if "start_date" in payload:
        start_date, sd_err = _parse_optional_date(payload.get("start_date"), "start_date")
        if sd_err is not None:
            return sd_err
        offer.start_date = start_date

    if "end_date" in payload:
        end_date, ed_err = _parse_optional_date(payload.get("end_date"), "end_date")
        if ed_err is not None:
            return ed_err
        offer.end_date = end_date

    if offer.start_date is not None and offer.end_date is not None and offer.end_date < offer.start_date:
        return json_error(
            "validation_error",
            "end_date must be on or after start_date.",
            400,
        )

    if "weekdays" in payload:
        weekdays, wd_err = _parse_weekdays_payload(payload.get("weekdays"))
        if wd_err is not None:
            return wd_err
        offer.weekdays = weekdays

    if offer.start_date is None and offer.end_date is None and not offer.weekdays:
        return json_error(
            "validation_error",
            "Please select an offer date period (start/end date) or at least one recurring weekday.",
            400,
        )

    if "is_active" in payload:
        is_active, active_err = parse_bool(payload.get("is_active"), "is_active", allow_null=False)
        if active_err is not None:
            return active_err
        offer.is_active = bool(is_active)

    offer.updated_by_user_id = user.id

    try:
        db.session.flush()
        record_admin_audit(
            action_type="offer_updated",
            target_type="promotional_offer",
            target_id=offer.id,
            branch_id=offer.branch_id,
            actor_user_id=user.id,
            summary=f"Updated promotional offer '{offer.title}'",
            details={
                "start_date": offer.start_date.isoformat() if offer.start_date else None,
                "end_date": offer.end_date.isoformat() if offer.end_date else None,
                "weekdays": offer.weekdays,
                "is_active": bool(offer.is_active),
            },
        )
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        return json_error("validation_error", str(exc), 400)
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Database error while updating promotional offer")
        return json_error("database_error", "Could not update promotional offer.", 503)

    db.session.refresh(offer)
    return (
        jsonify(
            {
                "message": "Promotional offer updated successfully.",
                "offer": serialize_promotional_offer(offer),
            }
        ),
        200,
    )


@offers_bp.route("/<int:offer_id>/status", methods=["PATCH"])
@roles_required("owner", "branch_manager")
def toggle_offer_status(offer_id: int):
    """Activate or pause a promotional marquee offer."""
    user = get_current_user()
    offer = db.session.execute(
        db.select(PromotionalOffer)
        .options(
            selectinload(PromotionalOffer.branch),
            selectinload(PromotionalOffer.created_by),
        )
        .where(PromotionalOffer.id == offer_id)
    ).scalar_one_or_none()
    if offer is None:
        return json_error("not_found", "Promotional offer was not found.", 404)

    if offer.branch_id is None:
        if user.role != "owner":
            return json_error("forbidden", "Only the Owner can modify company-wide offers.", 403)
    elif not authorize_branch_access(offer.branch_id, user):
        return json_error("forbidden", "You do not have access to this branch offer.", 403)

    payload, err = get_json_body()
    if err is not None:
        return err

    is_active, active_err = parse_bool(payload.get("is_active"), "is_active", allow_null=False)
    if active_err is not None:
        return active_err

    offer.is_active = bool(is_active)
    offer.updated_by_user_id = user.id

    try:
        db.session.flush()
        record_admin_audit(
            action_type="offer_activated" if offer.is_active else "offer_paused",
            target_type="promotional_offer",
            target_id=offer.id,
            branch_id=offer.branch_id,
            actor_user_id=user.id,
            summary=f"{'Activated' if offer.is_active else 'Paused'} promotional offer '{offer.title}'",
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Database error while toggling promotional offer status")
        return json_error("database_error", "Could not update promotional offer status.", 503)

    db.session.refresh(offer)
    return (
        jsonify(
            {
                "message": "Promotional offer status updated.",
                "offer": serialize_promotional_offer(offer),
            }
        ),
        200,
    )


@offers_bp.route("/<int:offer_id>", methods=["DELETE"])
@roles_required("owner", "branch_manager")
def delete_offer(offer_id: int):
    """Delete a promotional marquee offer."""
    user = get_current_user()
    offer = db.session.get(PromotionalOffer, offer_id)
    if offer is None:
        return json_error("not_found", "Promotional offer was not found.", 404)

    if offer.branch_id is None:
        if user.role != "owner":
            return json_error("forbidden", "Only the Owner can delete company-wide offers.", 403)
    elif not authorize_branch_access(offer.branch_id, user):
        return json_error("forbidden", "You do not have access to this branch offer.", 403)

    title = offer.title
    branch_id = offer.branch_id
    try:
        db.session.delete(offer)
        record_admin_audit(
            action_type="offer_deleted",
            target_type="promotional_offer",
            target_id=offer_id,
            branch_id=branch_id,
            actor_user_id=user.id,
            summary=f"Deleted promotional offer '{title}'",
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Database error while deleting promotional offer")
        return json_error("database_error", "Could not delete promotional offer.", 503)

    return jsonify({"message": "Promotional offer deleted successfully."}), 200
