from datetime import timedelta
from decimal import Decimal

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import String, and_, cast, func, or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import selectinload

from app.auth.decorators import (
    authenticated_required,
    authorize_branch_access,
    get_current_user,
    roles_required,
)
from app.extensions import db
from app.models import AdminAuditLog, Booking, Branch, ROOM_STATUSES, Room, RoomCategory, User
from app.models.base import format_utc_iso, utcnow
from app.models.room import normalize_amenities
from app.routes.helpers import (
    enforce_operations_read_rate_limit,
    escape_like_pattern,
    get_json_body,
    json_error,
    paginate_select,
    parse_bool,
    parse_int,
    parse_optional_bool_query,
    parse_optional_non_negative_decimal,
    parse_pagination_params,
    resolve_authorized_branch,
    to_optional_money_float,
)
from app.services.availability import (
    compute_duration_and_pricing,
    find_available_rooms,
    lock_room_for_update,
    parse_utc_datetime,
    prefetch_branch_pricing_rules,
    resolve_room_booking_pricing,
    validate_booking_type,
    validate_room_booking_consistency,
)
from app.services.audit_service import record_admin_audit, serialize_admin_audit
from app.services.notification_service import notify_room_status_event

rooms_bp = Blueprint("rooms", __name__, url_prefix="/api/rooms")


def _database_error_response(operation: str):
    db.session.rollback()
    current_app.logger.exception("Database error during %s", operation)
    return json_error(
        "database_error",
        "A database error occurred while processing the room request.",
        503,
    )


def _to_optional_money_float(value) -> float | None:
    if value is None:
        return None
    return float(Decimal(str(value)).quantize(Decimal("0.01")))


def _build_empty_reservation_snapshot() -> dict:
    return {
        "is_reserved": False,
        "reserved_bookings_count": 0,
        "next_confirmed_booking": None,
        "active_checked_in_booking": None,
    }


def _load_room_reservation_snapshots(room_ids: list[int]) -> dict[int, dict]:
    """Compute central active/upcoming reservation snapshots for physical rooms."""
    if not room_ids:
        return {}

    now_utc = utcnow()
    rows = (
        db.session.execute(
            db.select(Booking)
            .where(
                Booking.room_id.in_(room_ids),
                or_(
                    Booking.status == "checked_in",
                    and_(Booking.status == "confirmed", Booking.check_out_at > now_utc),
                ),
            )
            .order_by(Booking.check_in_at.asc(), Booking.id.asc())
        )
        .scalars()
        .all()
    )

    snapshots: dict[int, dict] = {rid: _build_empty_reservation_snapshot() for rid in room_ids}
    for booking in rows:
        snap = snapshots.get(booking.room_id)
        if snap is None:
            continue
        summary = {
            "id": booking.id,
            "booking_reference": booking.booking_reference,
            "status": booking.status,
            "check_in_at": format_utc_iso(booking.check_in_at),
            "check_out_at": format_utc_iso(booking.check_out_at),
        }
        if booking.status == "checked_in":
            if snap["active_checked_in_booking"] is None:
                snap["active_checked_in_booking"] = summary
        elif booking.status == "confirmed":
            snap["reserved_bookings_count"] += 1
            snap["is_reserved"] = True
            if snap["next_confirmed_booking"] is None:
                snap["next_confirmed_booking"] = summary
    return snapshots


def serialize_room(room: Room, *, reservation_snapshot: dict | None = None) -> dict:
    """Serialize a Room model into a JSON-safe dictionary."""
    snapshot = reservation_snapshot or _build_empty_reservation_snapshot()
    data = {
        "id": room.id,
        "branch_id": room.branch_id,
        "category_id": room.category_id,
        "room_number": room.room_number,
        "floor": room.floor,
        "status": room.status,
        "is_active": room.is_active,
        "is_ac": bool(room.is_ac),
        "is_reserved": bool(snapshot["is_reserved"]),
        "reserved_bookings_count": int(snapshot["reserved_bookings_count"]),
        "next_confirmed_booking": snapshot["next_confirmed_booking"],
        "active_checked_in_booking": snapshot["active_checked_in_booking"],
        "amenities": list(room.amenities) if room.amenities else [],
        "hourly_rate": _to_optional_money_float(room.hourly_rate),
        "full_day_rate": _to_optional_money_float(room.full_day_rate),
        "min_booking_hours": room.min_booking_hours,
        "max_occupancy": room.max_occupancy,
        "effective_hourly_rate": _to_optional_money_float(room.effective_hourly_rate),
        "effective_full_day_rate": _to_optional_money_float(room.effective_full_day_rate),
        "effective_min_booking_hours": room.effective_min_booking_hours,
        "effective_max_occupancy": room.effective_max_occupancy,
        "notes": room.notes,
        "created_at": format_utc_iso(room.created_at),
        "updated_at": format_utc_iso(room.updated_at),
    }
    if room.category is not None:
        data["category"] = {
            "id": room.category.id,
            "name": room.category.name,
            "description": room.category.description,
            "base_hourly_rate": to_optional_money_float(room.category.base_hourly_rate),
            "base_full_day_rate": to_optional_money_float(room.category.base_full_day_rate),
            "max_occupancy": room.category.max_occupancy,
            "min_booking_hours": room.category.min_booking_hours,
        }
    if room.branch is not None:
        data["branch"] = {
            "id": room.branch.id,
            "name": room.branch.name,
            "code": room.branch.code,
            "city": room.branch.city,
            "cleaning_buffer_minutes": int(getattr(room.branch, "cleaning_buffer_minutes", 0) or 0),
        }
    return data


def _parse_amenities_field(raw_amenities) -> tuple[list[str] | None, tuple | None]:
    try:
        return normalize_amenities(raw_amenities), None
    except ValueError:
        return None, json_error(
            "validation_error",
            "amenities must be a list of short text labels.",
            400,
        )


def _parse_room_inventory_overrides(
    payload: dict, *, is_create: bool
) -> tuple[dict | None, tuple | None]:
    """Parse is_ac, amenities, and optional pricing/occupancy/duration overrides."""
    parsed: dict = {}

    if "is_ac" in payload:
        is_ac, ac_err = parse_bool(payload.get("is_ac"), "is_ac", allow_null=False)
        if ac_err is not None:
            return None, ac_err
        parsed["is_ac"] = is_ac
    elif is_create:
        parsed["is_ac"] = True

    if "amenities" in payload:
        amenities, amen_err = _parse_amenities_field(payload.get("amenities"))
        if amen_err is not None:
            return None, amen_err
        parsed["amenities"] = amenities
    elif is_create:
        parsed["amenities"] = []

    for rate_field in ("hourly_rate", "full_day_rate"):
        if rate_field in payload:
            rate_val, rate_err = parse_optional_non_negative_decimal(
                payload.get(rate_field), rate_field
            )
            if rate_err is not None:
                return None, rate_err
            parsed[rate_field] = rate_val

    for int_field in ("min_booking_hours", "max_occupancy"):
        if int_field in payload:
            int_val, int_err = parse_int(
                payload.get(int_field), int_field, required=False, minimum=1
            )
            if int_err is not None:
                return None, int_err
            parsed[int_field] = int_val

    return parsed, None


def _validate_room_number(raw_room_number) -> tuple[str | None, tuple | None]:
    if not isinstance(raw_room_number, str) or not raw_room_number.strip():
        return None, json_error("validation_error", "room_number is required.", 400)
    cleaned = raw_room_number.strip()
    if len(cleaned) > 20:
        return None, json_error(
            "validation_error",
            "room_number must not exceed 20 characters.",
            400,
        )
    return cleaned, None


def _validate_room_status(raw_status) -> tuple[str | None, tuple | None]:
    if not isinstance(raw_status, str) or raw_status.strip() not in ROOM_STATUSES:
        return None, json_error(
            "validation_error",
            f"status must be one of: {', '.join(ROOM_STATUSES)}.",
            400,
        )
    return raw_status.strip(), None


def _resolve_branch_category(raw_category_id, target_branch_id: int):
    category_id, err = parse_int(raw_category_id, "category_id", required=True, minimum=1)
    if err is not None:
        return None, err

    category = db.session.get(RoomCategory, category_id)
    if category is None:
        return None, json_error("category_not_found", "Room category was not found.", 404)
    if category.branch_id != target_branch_id:
        return None, json_error(
            "branch_mismatch",
            "Room category must belong to the same branch as the room.",
            400,
        )
    if not category.is_active:
        return None, json_error(
            "category_inactive",
            "Target room category is inactive.",
            400,
        )
    return category, None


def _serialize_available_room(
    room: Room,
    *,
    booking_type: str | None = None,
    check_in_at=None,
    check_out_at=None,
    guest_count: int = 1,
    prefetched_pricing_rules=None,
) -> dict:
    """Serialize a bookable available room without exposing internal staff notes."""
    data = {
        "id": room.id,
        "branch_id": room.branch_id,
        "category_id": room.category_id,
        "room_number": room.room_number,
        "floor": room.floor,
        "status": room.status,
        "is_active": room.is_active,
        "is_ac": bool(room.is_ac),
        "amenities": list(room.amenities) if room.amenities else [],
        "effective_hourly_rate": _to_optional_money_float(room.effective_hourly_rate),
        "effective_full_day_rate": _to_optional_money_float(room.effective_full_day_rate),
        "effective_min_booking_hours": room.effective_min_booking_hours,
        "effective_max_occupancy": room.effective_max_occupancy,
    }
    if room.category is not None:
        data["category"] = {
            "id": room.category.id,
            "name": room.category.name,
            "base_hourly_rate": to_optional_money_float(room.category.base_hourly_rate),
            "base_full_day_rate": to_optional_money_float(room.category.base_full_day_rate),
            "max_occupancy": room.category.max_occupancy,
            "min_booking_hours": room.category.min_booking_hours,
        }
    if booking_type is not None and check_in_at is not None and check_out_at is not None:
        resolved, pricing_err = resolve_room_booking_pricing(
            booking_type,
            check_in_at,
            check_out_at,
            room,
            guest_count=guest_count,
            prefetched_pricing_rules=prefetched_pricing_rules,
        )
        if pricing_err is None and resolved is not None:
            snapshot = resolved.pricing_snapshot if isinstance(resolved.pricing_snapshot, dict) else {}
            data["booking_type"] = booking_type
            data["duration_units"] = resolved.duration_units
            data["unit_rate"] = float(resolved.unit_rate)
            data["estimated_total"] = float(resolved.total_amount)
            data["pricing_mode"] = resolved.pricing_mode
            data["base_package_price"] = (
                float(resolved.base_package_price)
                if resolved.base_package_price is not None
                else None
            )
            data["extra_person_count"] = resolved.extra_person_count
            data["extra_person_fee_total"] = float(resolved.extra_person_fee_total)
            data["applied_offer"] = snapshot.get("special_name")
            data["pricing_error"] = None
            data["pricing_error_code"] = None
        elif pricing_err is not None:
            err_body = pricing_err[0].get_json(silent=True) or {}
            if not isinstance(err_body, dict):
                err_body = {}
            data["booking_type"] = booking_type
            if isinstance(err_body.get("error"), dict):
                data["pricing_error_code"] = err_body["error"].get("code") or "pricing_not_configured"
                data["pricing_error"] = (
                    err_body["error"].get("message") or "Pricing is not configured for this room."
                )
            else:
                data["pricing_error_code"] = err_body.get("error") or "pricing_not_configured"
                data["pricing_error"] = (
                    err_body.get("message") or "Pricing is not configured for this room."
                )
    return data


@rooms_bp.route("/availability", methods=["GET"])
@authenticated_required
def get_room_availability():
    """Return bookable rooms free of overlapping confirmed/checked_in bookings in [check_in_at, check_out_at)."""
    user = get_current_user()
    limit_err = enforce_operations_read_rate_limit("availability", user_id=user.id)
    if limit_err is not None:
        return limit_err
    raw_branch_id = request.args.get("branch_id")
    scoped_branch_id = None

    if user.role in ("owner", "branch_manager"):
        branch, branch_err = resolve_authorized_branch(
            raw_branch_id,
            user,
            required_for_owner=False,
            allow_inactive_for_owner=False,
        )
        if branch_err is not None:
            return branch_err
        scoped_branch_id = branch.id if branch is not None else None
    elif user.role == "customer":
        if raw_branch_id is not None and raw_branch_id != "":
            parsed_bid, b_err = parse_int(raw_branch_id, "branch_id", required=True, minimum=1)
            if b_err is not None:
                return b_err
            branch = db.session.get(Branch, parsed_bid)
            if branch is None:
                return json_error("branch_not_found", "Target branch was not found.", 404)
            if not branch.is_active:
                return json_error("branch_inactive", "Target branch is inactive.", 400)
            scoped_branch_id = branch.id
    else:
        return json_error("forbidden", "You do not have permission to view room availability.", 403)

    check_in_at, ci_err = parse_utc_datetime(request.args.get("check_in_at"), "check_in_at")
    if ci_err is not None:
        return ci_err

    check_out_at, co_err = parse_utc_datetime(request.args.get("check_out_at"), "check_out_at")
    if co_err is not None:
        return co_err

    if check_out_at <= check_in_at:
        return json_error(
            "validation_error",
            "check_out_at must be strictly after check_in_at.",
            400,
        )

    booking_type = None
    duration_units = None
    raw_type = request.args.get("booking_type")
    if raw_type is not None and raw_type != "":
        booking_type, type_err = validate_booking_type(raw_type)
        if type_err is not None:
            return type_err
        delta = check_out_at - check_in_at
        if booking_type == "hourly":
            if delta % timedelta(hours=1) != timedelta(0):
                return json_error(
                    "validation_error",
                    "Hourly bookings must have whole-hour durations.",
                    400,
                )
            duration_units = delta // timedelta(hours=1)
        else:
            if delta % timedelta(days=1) != timedelta(0):
                return json_error(
                    "validation_error",
                    "Full-day bookings must have durations in whole 24-hour days.",
                    400,
                )
            duration_units = delta // timedelta(days=1)

    category_id, cat_err = parse_int(
        request.args.get("category_id"),
        "category_id",
        required=False,
        minimum=1,
    )
    if cat_err is not None:
        return cat_err

    room_id, room_err = parse_int(
        request.args.get("room_id"),
        "room_id",
        required=False,
        minimum=1,
    )
    if room_err is not None:
        return room_err

    if room_id is not None and user.role == "branch_manager":
        target_room = db.session.get(Room, room_id)
        if target_room is not None and target_room.branch_id != user.branch_id:
            return json_error("forbidden", "You do not have access to this branch.", 403)

    guest_count, gc_err = parse_int(
        request.args.get("guest_count"),
        "guest_count",
        required=False,
        minimum=1,
    )
    if gc_err is not None:
        return gc_err

    is_ac_filter, ac_err = parse_optional_bool_query(request.args.get("is_ac"), "is_ac")
    if ac_err is not None:
        return ac_err

    exclude_booking_id, ex_err = parse_int(
        request.args.get("exclude_booking_id"),
        "exclude_booking_id",
        required=False,
        minimum=1,
    )
    if ex_err is not None:
        return ex_err

    if exclude_booking_id is not None:
        excluded_booking = db.session.get(Booking, exclude_booking_id)
        if excluded_booking is None:
            return json_error("not_found", "Booking to exclude was not found.", 404)
        if user.role == "branch_manager" and excluded_booking.branch_id != user.branch_id:
            return json_error("forbidden", "You do not have access to this branch.", 403)
        if user.role == "customer" and excluded_booking.user_id != user.id:
            return json_error("forbidden", "You do not have access to this booking.", 403)

    available_rooms = find_available_rooms(
        check_in_at,
        check_out_at,
        branch_id=scoped_branch_id,
        category_id=category_id,
        room_id=room_id,
        booking_type=booking_type,
        duration_units=duration_units,
        guest_count=guest_count,
        is_ac=is_ac_filter,
        exclude_booking_id=exclude_booking_id,
    )

    prefetched_pricing_rules = (
        prefetch_branch_pricing_rules(r.branch_id for r in available_rooms)
        if (booking_type is not None and available_rooms)
        else None
    )

    return (
        jsonify(
            {
                "check_in_at": check_in_at.isoformat(),
                "check_out_at": check_out_at.isoformat(),
                "branch_id": scoped_branch_id,
                "booking_type": booking_type,
                "available_count": len(available_rooms),
                "available_rooms": [
                    _serialize_available_room(
                        r,
                        booking_type=booking_type,
                        check_in_at=check_in_at,
                        check_out_at=check_out_at,
                        guest_count=guest_count or 1,
                        prefetched_pricing_rules=prefetched_pricing_rules,
                    )
                    for r in available_rooms
                ],
            }
        ),
        200,
    )


@rooms_bp.route("/inventory-summary", methods=["GET"])
@roles_required("owner", "branch_manager")
def get_room_inventory_summary():
    """Return dynamic per-branch/category room inventory counts and optional slot availability."""
    user = get_current_user()
    limit_err = enforce_operations_read_rate_limit("inventory_summary", user_id=user.id)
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

    category_id, cat_err = parse_int(
        request.args.get("category_id"),
        "category_id",
        required=False,
        minimum=1,
    )
    if cat_err is not None:
        return cat_err

    raw_check_in = request.args.get("check_in_at")
    raw_check_out = request.args.get("check_out_at")
    check_in_at = None
    check_out_at = None
    if (raw_check_in is not None and raw_check_in != "") or (
        raw_check_out is not None and raw_check_out != ""
    ):
        check_in_at, ci_err = parse_utc_datetime(raw_check_in, "check_in_at")
        if ci_err is not None:
            return ci_err
        check_out_at, co_err = parse_utc_datetime(raw_check_out, "check_out_at")
        if co_err is not None:
            return co_err
        if check_out_at <= check_in_at:
            return json_error(
                "validation_error",
                "check_out_at must be strictly after check_in_at.",
                400,
            )

    cat_stmt = (
        db.select(RoomCategory)
        .join(Branch, RoomCategory.branch_id == Branch.id)
        .options(selectinload(RoomCategory.branch))
        .order_by(Branch.id.asc(), RoomCategory.id.asc())
    )
    room_stmt = (
        db.select(Room)
        .options(selectinload(Room.branch), selectinload(Room.category))
        .order_by(Room.branch_id.asc(), Room.category_id.asc(), Room.id.asc())
    )
    if branch is not None:
        cat_stmt = cat_stmt.where(RoomCategory.branch_id == branch.id)
        room_stmt = room_stmt.where(Room.branch_id == branch.id)
    if category_id is not None:
        cat_stmt = cat_stmt.where(RoomCategory.id == category_id)
        room_stmt = room_stmt.where(Room.category_id == category_id)

    categories = db.session.execute(cat_stmt).scalars().all()
    rooms = db.session.execute(room_stmt).scalars().all()

    def _new_bucket(
        *,
        bid: int,
        b_obj: Branch | None,
        cid: int,
        c_name: str | None,
        c_active: bool,
    ) -> dict:
        return {
            "branch_id": bid,
            "branch_name": b_obj.name if b_obj else None,
            "cleaning_buffer_minutes": int(getattr(b_obj, "cleaning_buffer_minutes", 0) or 0) if b_obj else 0,
            "category_id": cid,
            "category_name": c_name,
            "is_category_active": c_active,
            "total_physical_rooms": 0,
            "active_rooms_total": 0,
            "inactive_rooms_total": 0,
            "available_rooms_total": 0,
            "occupied_rooms_total": 0,
            "cleaning_rooms_total": 0,
            "maintenance_rooms_total": 0,
            "out_of_service_rooms_total": 0,
            "upcoming_reserved_rooms_total": 0,
            "window_available_rooms_total": 0,
            "window_available_ac_rooms": 0,
            "window_available_non_ac_rooms": 0,
            "active_ac_rooms": 0,
            "active_non_ac_rooms": 0,
            "available_ac_rooms": 0,
            "available_non_ac_rooms": 0,
            "reserved_ac_rooms": 0,
            "reserved_non_ac_rooms": 0,
            "occupied_ac_rooms": 0,
            "occupied_non_ac_rooms": 0,
            "cleaning_ac_rooms": 0,
            "cleaning_non_ac_rooms": 0,
            "maintenance_ac_rooms": 0,
            "maintenance_non_ac_rooms": 0,
            "out_of_service_ac_rooms": 0,
            "out_of_service_non_ac_rooms": 0,
        }

    buckets: dict[tuple[int, int], dict] = {}
    for cat in categories:
        buckets[(cat.branch_id, cat.id)] = _new_bucket(
            bid=cat.branch_id,
            b_obj=cat.branch,
            cid=cat.id,
            c_name=cat.name,
            c_active=bool(cat.is_active),
        )

    now_utc = utcnow()
    reserved_stmt = db.select(Booking.room_id).where(
        Booking.status == "confirmed",
        Booking.check_out_at > now_utc,
    )
    if branch is not None:
        reserved_stmt = reserved_stmt.where(Booking.branch_id == branch.id)
    reserved_room_ids = set(db.session.execute(reserved_stmt).scalars().all())

    window_available_ids: set[int] | None = None
    if check_in_at is not None and check_out_at is not None:
        window_rooms = find_available_rooms(
            check_in_at,
            check_out_at,
            branch_id=branch.id if branch is not None else None,
            category_id=category_id,
        )
        window_available_ids = {r.id for r in window_rooms}

    for room in rooms:
        key = (room.branch_id, room.category_id)
        if key not in buckets:
            buckets[key] = _new_bucket(
                bid=room.branch_id,
                b_obj=room.branch,
                cid=room.category_id,
                c_name=room.category.name if room.category else None,
                c_active=bool(room.category.is_active) if room.category else True,
            )
        bucket = buckets[key]
        bucket["total_physical_rooms"] += 1
        if not room.is_active:
            bucket["inactive_rooms_total"] += 1
            continue

        bucket["active_rooms_total"] += 1
        ac_suffix = "ac_rooms" if room.is_ac else "non_ac_rooms"
        bucket[f"active_{ac_suffix}"] += 1
        status_key = f"{room.status}_{ac_suffix}"
        if status_key in bucket:
            bucket[status_key] += 1
        total_status_key = f"{room.status}_rooms_total"
        if total_status_key in bucket:
            bucket[total_status_key] += 1
        if room.id in reserved_room_ids:
            bucket["upcoming_reserved_rooms_total"] += 1
        if room.status == "available" and room.id in reserved_room_ids:
            bucket[f"reserved_{ac_suffix}"] += 1

        is_window_avail = (
            room.id in window_available_ids
            if window_available_ids is not None
            else room.status == "available"
        )
        if is_window_avail:
            bucket["window_available_rooms_total"] += 1
            bucket[f"window_available_{ac_suffix}"] += 1

    items = list(buckets.values())
    totals = {
        "total_physical_rooms": sum(i["total_physical_rooms"] for i in items),
        "active_rooms": sum(i["active_rooms_total"] for i in items),
        "inactive_rooms": sum(i["inactive_rooms_total"] for i in items),
        "available_rooms": sum(i["available_rooms_total"] for i in items),
        "occupied_rooms": sum(i["occupied_rooms_total"] for i in items),
        "cleaning_rooms": sum(i["cleaning_rooms_total"] for i in items),
        "maintenance_rooms": sum(i["maintenance_rooms_total"] for i in items),
        "out_of_service_rooms": sum(i["out_of_service_rooms_total"] for i in items),
        "upcoming_reserved_rooms": sum(i["upcoming_reserved_rooms_total"] for i in items),
        "window_available_rooms": sum(i["window_available_rooms_total"] for i in items),
        "active_ac_rooms": sum(i["active_ac_rooms"] for i in items),
        "active_non_ac_rooms": sum(i["active_non_ac_rooms"] for i in items),
        "available_ac_rooms": sum(i["available_ac_rooms"] for i in items),
        "available_non_ac_rooms": sum(i["available_non_ac_rooms"] for i in items),
        "reserved_ac_rooms": sum(i["reserved_ac_rooms"] for i in items),
        "reserved_non_ac_rooms": sum(i["reserved_non_ac_rooms"] for i in items),
    }
    return (
        jsonify(
            {
                "summary": items,
                "totals": totals,
                "window_checked": window_available_ids is not None,
                "check_in_at": check_in_at.isoformat() if check_in_at else None,
                "check_out_at": check_out_at.isoformat() if check_out_at else None,
            }
        ),
        200,
    )


@rooms_bp.route("/inventory/adjust", methods=["POST", "PATCH"])
@roles_required("owner", "branch_manager")
def adjust_room_inventory():
    """Safely block/restore rooms or adjust operational category availability with audit trail."""
    user = get_current_user()
    payload, err = get_json_body()
    if err is not None:
        return err

    branch, branch_err = resolve_authorized_branch(
        payload.get("branch_id"),
        user,
        required_for_owner=True,
    )
    if branch_err is not None:
        return branch_err

    category, cat_err = _resolve_branch_category(payload.get("category_id"), branch.id)
    if cat_err is not None:
        return cat_err

    is_ac_filter = None
    if "is_ac" in payload and payload.get("is_ac") is not None:
        is_ac_filter, ac_err = parse_bool(payload.get("is_ac"), "is_ac", allow_null=False)
        if ac_err is not None:
            return ac_err

    reason_text = None
    if "reason" in payload and payload.get("reason") is not None:
        raw_reason = payload.get("reason")
        if not isinstance(raw_reason, str):
            return json_error("validation_error", "reason must be a string.", 400)
        cleaned_reason = raw_reason.strip()
        if len(cleaned_reason) > 500:
            return json_error("validation_error", "reason cannot exceed 500 characters.", 400)
        reason_text = cleaned_reason or None

    has_target_count = "target_available_count" in payload and payload.get("target_available_count") is not None
    raw_room_ids = payload.get("room_ids")
    raw_action = payload.get("action")

    if has_target_count and raw_room_ids is not None:
        return json_error(
            "validation_error",
            "Provide either target_available_count or room_ids, not both.",
            400,
        )
    if not has_target_count and raw_room_ids is None:
        return json_error(
            "validation_error",
            "Either target_available_count or room_ids is required.",
            400,
        )

    target_available_count: int | None = None
    block_status = "maintenance"
    if has_target_count:
        target_available_count, count_err = parse_int(
            payload.get("target_available_count"),
            "target_available_count",
            required=True,
            minimum=0,
        )
        if count_err is not None:
            return count_err
        if "block_status" in payload and payload.get("block_status") is not None:
            raw_bs = str(payload.get("block_status")).strip()
            if raw_bs not in ("maintenance", "out_of_service"):
                return json_error(
                    "validation_error",
                    "block_status must be 'maintenance' or 'out_of_service'.",
                    400,
                )
            block_status = raw_bs
    else:
        if not isinstance(raw_room_ids, list) or not raw_room_ids:
            return json_error("validation_error", "room_ids must be a non-empty list of room IDs.", 400)
        parsed_room_ids: list[int] = []
        for idx, item in enumerate(raw_room_ids):
            rid, rid_err = parse_int(item, f"room_ids[{idx}]", required=True, minimum=1)
            if rid_err is not None:
                return rid_err
            if rid not in parsed_room_ids:
                parsed_room_ids.append(rid)
        if raw_action not in ("block", "restore"):
            return json_error(
                "validation_error",
                "action must be 'block' or 'restore' when room_ids are provided.",
                400,
            )
        if raw_action == "block":
            raw_bs = str(payload.get("status") or payload.get("block_status") or "maintenance").strip()
            if raw_bs not in ("maintenance", "out_of_service"):
                return json_error(
                    "validation_error",
                    "status must be 'maintenance' or 'out_of_service' when blocking rooms.",
                    400,
                )
            block_status = raw_bs

    try:
        db.session.rollback()
        room_stmt = (
            db.select(Room)
            .where(
                Room.branch_id == branch.id,
                Room.category_id == category.id,
                Room.is_active.is_(True),
            )
            .order_by(Room.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if is_ac_filter is not None:
            room_stmt = room_stmt.where(Room.is_ac == is_ac_filter)
        locked_rooms = list(db.session.execute(room_stmt).scalars().all())
        active_physical_count = len(locked_rooms)
        previous_available_count = sum(1 for r in locked_rooms if r.status == "available")

        changed_rooms: list[tuple[Room, str, str]] = []
        if has_target_count and target_available_count is not None:
            if target_available_count > active_physical_count:
                db.session.rollback()
                return json_error(
                    "inventory_limit_exceeded",
                    (
                        f"Available room count ({target_available_count}) cannot exceed active "
                        f"physical inventory ({active_physical_count})."
                    ),
                    409,
                )

            if target_available_count < previous_available_count:
                needed_blocks = previous_available_count - target_available_count
                eligible_to_block: list[Room] = []
                for room in locked_rooms:
                    if room.status != "available":
                        continue
                    if validate_room_booking_consistency(room.id, block_status, room.is_active) is None:
                        eligible_to_block.append(room)
                if len(eligible_to_block) < needed_blocks:
                    db.session.rollback()
                    return json_error(
                        "booking_conflict",
                        (
                            f"Cannot block {needed_blocks} room(s): only {len(eligible_to_block)} "
                            "available room(s) have no active or upcoming confirmed bookings."
                        ),
                        409,
                    )
                for room in eligible_to_block[:needed_blocks]:
                    prev_st = room.status
                    room.status = block_status
                    if reason_text:
                        room.notes = reason_text
                    changed_rooms.append((room, prev_st, block_status))
            elif target_available_count > previous_available_count:
                needed_restores = target_available_count - previous_available_count
                eligible_to_restore: list[Room] = []
                for room in locked_rooms:
                    if room.status not in ("maintenance", "out_of_service"):
                        continue
                    if validate_room_booking_consistency(room.id, "available", room.is_active) is None:
                        eligible_to_restore.append(room)
                if len(eligible_to_restore) < needed_restores:
                    db.session.rollback()
                    occupied_or_protected = sum(
                        1 for r in locked_rooms if r.status in ("occupied", "cleaning")
                    )
                    return json_error(
                        "booking_conflict",
                        (
                            f"Cannot set available rooms to {target_available_count}: only "
                            f"{len(eligible_to_restore)} blocked room(s) can be restored without "
                            f"overriding occupied/cleaning rooms ({occupied_or_protected})."
                        ),
                        409,
                    )
                for room in eligible_to_restore[:needed_restores]:
                    prev_st = room.status
                    room.status = "available"
                    if reason_text:
                        room.notes = reason_text
                    changed_rooms.append((room, prev_st, "available"))
        else:
            locked_by_id = {r.id: r for r in locked_rooms}
            missing_ids = [rid for rid in parsed_room_ids if rid not in locked_by_id]
            if missing_ids:
                db.session.rollback()
                return json_error(
                    "not_found",
                    "One or more selected rooms do not belong to the active category in this branch.",
                    404,
                )
            target_status = block_status if raw_action == "block" else "available"
            for rid in parsed_room_ids:
                room = locked_by_id[rid]
                if raw_action == "block" and room.status == target_status:
                    continue
                if raw_action == "restore":
                    if room.status == "available":
                        continue
                    if room.status not in ("maintenance", "out_of_service"):
                        db.session.rollback()
                        return json_error(
                            "booking_conflict",
                            (
                                f"Room {room.room_number} is currently {room.status!r}; only "
                                "'maintenance' or 'out_of_service' rooms can be restored via inventory adjustment."
                            ),
                            409,
                        )
                conflict_err = validate_room_booking_consistency(room.id, target_status, room.is_active)
                if conflict_err is not None:
                    db.session.rollback()
                    return conflict_err
                prev_st = room.status
                room.status = target_status
                if reason_text:
                    room.notes = reason_text
                changed_rooms.append((room, prev_st, target_status))

        new_available_count = sum(1 for r in locked_rooms if r.status == "available")
        for room, prev_st, next_st in changed_rooms:
            notify_room_status_event(
                room,
                previous_status=prev_st,
                previous_is_active=bool(room.is_active),
            )

        if changed_rooms:
            record_admin_audit(
                actor_user_id=user.id,
                action_type="room_inventory_adjusted",
                target_type="room_inventory",
                target_id=f"{branch.id}:{category.id}",
                branch_id=branch.id,
                reason=reason_text or "Operational room inventory adjustment",
                summary=(
                    f"{category.name} ({branch.name}) available rooms: "
                    f"{previous_available_count} -> {new_available_count}"
                ),
                details={
                    "branch_id": branch.id,
                    "branch_name": branch.name,
                    "category_id": category.id,
                    "category_name": category.name,
                    "is_ac": is_ac_filter,
                    "active_physical_count": active_physical_count,
                    "previous_value": previous_available_count,
                    "new_value": new_available_count,
                    "previous_available_count": previous_available_count,
                    "new_available_count": new_available_count,
                    "changed_rooms": [
                        {
                            "room_id": r.id,
                            "room_number": r.room_number,
                            "previous_status": prev_s,
                            "new_status": next_s,
                        }
                        for r, prev_s, next_s in changed_rooms
                    ],
                },
            )

        db.session.commit()
    except ValueError:
        db.session.rollback()
        return json_error("validation_error", "Invalid room inventory adjustment parameters.", 400)
    except SQLAlchemyError:
        return _database_error_response("adjust_room_inventory")

    return (
        jsonify(
            {
                "message": (
                    f"Updated operational inventory for {category.name}: "
                    f"{new_available_count} of {active_physical_count} active room(s) available."
                ),
                "branch_id": branch.id,
                "category_id": category.id,
                "active_physical_count": active_physical_count,
                "previous_available_count": previous_available_count,
                "new_available_count": new_available_count,
                "updated_rooms": [
                    {
                        "id": r.id,
                        "room_number": r.room_number,
                        "previous_status": prev_s,
                        "status": next_s,
                    }
                    for r, prev_s, next_s in changed_rooms
                ],
            }
        ),
        200,
    )


@rooms_bp.route("/inventory-audit-logs", methods=["GET"])
@roles_required("owner", "branch_manager")
def list_inventory_audit_logs():
    """Return inventory, turnaround, and booking extension audit history scoped by branch."""
    user = get_current_user()
    limit_err = enforce_operations_read_rate_limit("inventory_audit_logs", user_id=user.id)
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

    category_id, cat_err = parse_int(
        request.args.get("category_id"),
        "category_id",
        required=False,
        minimum=1,
    )
    if cat_err is not None:
        return cat_err

    page, limit, page_err = parse_pagination_params(default_limit=25, max_limit=100)
    if page_err is not None:
        return page_err

    inventory_actions = (
        "room_inventory_adjusted",
        "room_inventory_status_updated",
        "room_inventory_created",
        "room_inventory_deleted",
        "rooms_bulk_deleted",
        "branch_turnaround_updated",
        "booking_extended",
    )

    stmt = (
        db.select(AdminAuditLog)
        .options(selectinload(AdminAuditLog.actor))
        .where(AdminAuditLog.action.in_(inventory_actions))
        .order_by(AdminAuditLog.created_at.desc(), AdminAuditLog.id.desc())
    )
    action_filter = (request.args.get("action") or "").strip()
    if action_filter:
        stmt = stmt.where(AdminAuditLog.action == action_filter)

    rows = db.session.execute(stmt).scalars().all()
    filtered = []
    for item in rows:
        details = item.details if isinstance(item.details, dict) else {}
        item_branch_id = details.get("branch_id")
        if branch is not None and item_branch_id != branch.id:
            continue
        if category_id is not None and details.get("category_id") != category_id:
            continue
        filtered.append(item)

    total = len(filtered)
    start = (page - 1) * limit
    end = start + limit
    page_items = filtered[start:end]
    total_pages = max(1, (total + limit - 1) // limit) if total > 0 else 1

    return (
        jsonify(
            {
                "audit_logs": [serialize_admin_audit(item) for item in page_items],
                "pagination": {
                    "page": page,
                    "limit": limit,
                    "total": total,
                    "total_pages": total_pages,
                    "has_next": end < total,
                    "has_prev": page > 1,
                },
            }
        ),
        200,
    )


@rooms_bp.route("", methods=["GET"])
@roles_required("owner", "branch_manager")
def list_rooms():
    """List rooms scoped by user role and optional query filters."""
    user = get_current_user()
    branch, branch_err = resolve_authorized_branch(
        request.args.get("branch_id"),
        user,
        required_for_owner=False,
        allow_inactive_for_owner=True,
    )
    if branch_err is not None:
        return branch_err

    category_id, cat_err = parse_int(
        request.args.get("category_id"),
        "category_id",
        required=False,
        minimum=1,
    )
    if cat_err is not None:
        return cat_err

    raw_status = request.args.get("status")
    status_filter = None
    if raw_status is not None and raw_status != "":
        status_filter, status_err = _validate_room_status(raw_status)
        if status_err is not None:
            return status_err

    is_active_filter, bool_err = parse_bool(
        request.args.get("is_active"),
        "is_active",
        allow_null=True,
    )
    if bool_err is not None:
        return bool_err

    is_ac_filter, ac_err = parse_optional_bool_query(
        request.args.get("is_ac"),
        "is_ac",
    )
    if ac_err is not None:
        return ac_err

    raw_q = request.args.get("q")
    search_term = ""
    if raw_q is not None:
        if not isinstance(raw_q, str):
            return json_error("validation_error", "q must be a string.", 400)
        search_term = raw_q.strip()
        if len(search_term) > 80:
            return json_error("validation_error", "q must not exceed 80 characters.", 400)

    stmt = (
        db.select(Room)
        .options(selectinload(Room.category), selectinload(Room.branch))
        .order_by(Room.branch_id, Room.room_number)
    )
    if branch is not None:
        stmt = stmt.where(Room.branch_id == branch.id)
    if category_id is not None:
        stmt = stmt.where(Room.category_id == category_id)
    if status_filter is not None:
        stmt = stmt.where(Room.status == status_filter)
    if is_active_filter is not None:
        stmt = stmt.where(Room.is_active == is_active_filter)
    if is_ac_filter is not None:
        stmt = stmt.where(Room.is_ac == is_ac_filter)
    if search_term:
        pattern = f"%{escape_like_pattern(search_term)}%"
        stmt = stmt.where(
            or_(
                Room.room_number.ilike(pattern, escape="\\"),
                cast(Room.floor, String).ilike(pattern, escape="\\"),
                Room.notes.ilike(pattern, escape="\\"),
            )
        )

    rooms = db.session.execute(stmt).scalars().all()
    snapshots = _load_room_reservation_snapshots([r.id for r in rooms])
    return jsonify(
        {"rooms": [serialize_room(r, reservation_snapshot=snapshots.get(r.id)) for r in rooms]}
    ), 200


@rooms_bp.route("/<int:room_id>/bookings", methods=["GET"])
@roles_required("owner", "branch_manager")
def get_room_booking_history(room_id: int):
    """Fetch booking history for a specific physical room within authorized branch scope."""
    user = get_current_user()
    limit_err = enforce_operations_read_rate_limit("room_bookings", user_id=user.id)
    if limit_err is not None:
        return limit_err

    room = db.session.execute(
        db.select(Room)
        .options(selectinload(Room.category), selectinload(Room.branch))
        .where(Room.id == room_id)
    ).scalar_one_or_none()
    if room is None:
        return json_error("not_found", "Room was not found.", 404)

    if not authorize_branch_access(room.branch_id, user):
        return json_error("forbidden", "You do not have access to this branch.", 403)

    page, limit, page_err = parse_pagination_params(default_limit=20, max_limit=100)
    if page_err is not None:
        return page_err

    stmt = (
        db.select(Booking)
        .options(selectinload(Booking.customer))
        .where(Booking.room_id == room.id)
        .order_by(Booking.check_in_at.desc(), Booking.id.desc())
    )
    items, pagination = paginate_select(stmt, page, limit)
    history_items = [
        {
            "id": b.id,
            "booking_reference": b.booking_reference,
            "booking_type": b.booking_type,
            "booking_source": b.booking_source,
            "status": b.status,
            "check_in_at": format_utc_iso(b.check_in_at),
            "check_out_at": format_utc_iso(b.check_out_at),
            "actual_check_in_at": format_utc_iso(b.actual_check_in_at),
            "actual_check_out_at": format_utc_iso(b.actual_check_out_at),
            "guest_count": b.guest_count,
            "total_amount": float(b.total_amount),
            "guest_name": b.guest_name or (b.customer.full_name if b.customer else None),
            "created_at": format_utc_iso(b.created_at),
        }
        for b in items
    ]
    return (
        jsonify(
            {
                "room": serialize_room(room),
                "bookings": history_items,
                "pagination": pagination,
            }
        ),
        200,
    )


@rooms_bp.route("/<int:room_id>", methods=["GET"])
@roles_required("owner", "branch_manager")
def get_room(room_id: int):
    """Fetch a single room if authorized for its branch."""
    user = get_current_user()
    room = db.session.execute(
        db.select(Room)
        .options(selectinload(Room.category), selectinload(Room.branch))
        .where(Room.id == room_id)
    ).scalar_one_or_none()
    if room is None:
        return json_error("not_found", "Room was not found.", 404)

    if not authorize_branch_access(room.branch_id, user):
        return json_error("forbidden", "You do not have access to this branch.", 403)

    snapshots = _load_room_reservation_snapshots([room.id])
    return jsonify({"room": serialize_room(room, reservation_snapshot=snapshots.get(room.id))}), 200


@rooms_bp.route("", methods=["POST"])
@roles_required("owner", "branch_manager")
def create_room():
    """Create a physical room within an authorized branch."""
    user = get_current_user()
    payload, err = get_json_body()
    if err is not None:
        return err

    branch, branch_err = resolve_authorized_branch(
        payload.get("branch_id"),
        user,
        required_for_owner=True,
    )
    if branch_err is not None:
        return branch_err

    category, cat_err = _resolve_branch_category(payload.get("category_id"), branch.id)
    if cat_err is not None:
        return cat_err

    room_number, num_err = _validate_room_number(payload.get("room_number"))
    if num_err is not None:
        return num_err

    floor, floor_err = parse_int(payload.get("floor"), "floor", required=False)
    if floor_err is not None:
        return floor_err

    status = "available"
    if "status" in payload:
        status, status_err = _validate_room_status(payload.get("status"))
        if status_err is not None:
            return status_err

    if status == "occupied":
        return json_error(
            "booking_conflict",
            "Room cannot be set to 'occupied' without an active checked-in booking.",
            409,
        )

    if "is_active" in payload:
        is_active, active_err = parse_bool(
            payload.get("is_active"),
            "is_active",
            allow_null=False,
        )
        if active_err is not None:
            return active_err
    else:
        is_active = True

    notes = payload.get("notes")
    if notes is not None and not isinstance(notes, str):
        return json_error("validation_error", "notes must be a string.", 400)

    inventory_fields, inv_err = _parse_room_inventory_overrides(payload, is_create=True)
    if inv_err is not None:
        return inv_err

    duplicate = db.session.execute(
        db.select(Room.id).where(
            Room.branch_id == branch.id,
            func.lower(Room.room_number) == room_number.lower(),
        )
    ).scalar_one_or_none()
    if duplicate is not None:
        return json_error(
            "duplicate_room",
            "A room with this room_number already exists in this branch.",
            409,
        )

    room = Room(
        branch_id=branch.id,
        category_id=category.id,
        room_number=room_number,
        floor=floor,
        status=status,
        is_active=is_active,
        notes=notes.strip() if isinstance(notes, str) else None,
        **inventory_fields,
    )
    room.branch = branch
    room.category = category

    try:
        db.session.add(room)
        db.session.flush()
        record_admin_audit(
            actor_user_id=user.id if user else None,
            action_type="room_inventory_created",
            target_type="room",
            target_id=room.id,
            branch_id=room.branch_id,
            reason=notes.strip() if isinstance(notes, str) and notes.strip() else "Added physical room",
            summary=f"Created Room {room.room_number} ({category.name})",
            details={
                "branch_id": room.branch_id,
                "category_id": room.category_id,
                "room_id": room.id,
                "room_number": room.room_number,
                "previous_value": None,
                "new_value": room.status,
                "is_ac": bool(room.is_ac),
                "is_active": bool(room.is_active),
            },
        )
        db.session.commit()
    except ValueError:
        db.session.rollback()
        current_app.logger.warning("Validation error saving room")
        return json_error("validation_error", "Provided room details are invalid.", 400)
    except IntegrityError:
        db.session.rollback()
        return json_error(
            "duplicate_room",
            "A room with this room_number already exists in this branch.",
            409,
        )

    return (
        jsonify(
            {
                "message": "Room created successfully.",
                "room": serialize_room(room),
            }
        ),
        201,
    )


@rooms_bp.route("/<int:room_id>", methods=["PUT"])
@roles_required("owner", "branch_manager")
def update_room(room_id: int):
    """Update room details within an authorized branch with Room -> Booking locking."""
    user = get_current_user()
    initial_room = db.session.get(Room, room_id)
    if initial_room is None:
        return json_error("not_found", "Room was not found.", 404)

    if not authorize_branch_access(initial_room.branch_id, user):
        return json_error("forbidden", "You do not have access to this branch.", 403)

    payload, err = get_json_body()
    if err is not None:
        db.session.rollback()
        return err

    if "branch_id" in payload and payload.get("branch_id") is not None:
        supplied_branch_id, b_err = parse_int(
            payload.get("branch_id"),
            "branch_id",
            required=True,
            minimum=1,
        )
        if b_err is not None:
            db.session.rollback()
            return b_err
        if supplied_branch_id != initial_room.branch_id:
            db.session.rollback()
            if user.role == "branch_manager":
                return json_error("forbidden", "You do not have access to this branch.", 403)
            return json_error(
                "invalid_branch_change",
                "Cannot reassign an existing room to a different branch.",
                400,
            )

    category_supplied = "category_id" in payload
    raw_category_id = payload.get("category_id") if category_supplied else None

    room_number_supplied = "room_number" in payload
    parsed_room_number = None
    if room_number_supplied:
        parsed_room_number, num_err = _validate_room_number(payload.get("room_number"))
        if num_err is not None:
            db.session.rollback()
            return num_err

    floor_supplied = "floor" in payload
    parsed_floor = None
    if floor_supplied:
        parsed_floor, floor_err = parse_int(payload.get("floor"), "floor", required=False)
        if floor_err is not None:
            db.session.rollback()
            return floor_err

    status_supplied = "status" in payload
    parsed_status = None
    if status_supplied:
        parsed_status, status_err = _validate_room_status(payload.get("status"))
        if status_err is not None:
            db.session.rollback()
            return status_err

    is_active_supplied = "is_active" in payload
    parsed_is_active = None
    if is_active_supplied:
        parsed_is_active, active_err = parse_bool(
            payload.get("is_active"),
            "is_active",
            allow_null=False,
        )
        if active_err is not None:
            db.session.rollback()
            return active_err

    notes_supplied = "notes" in payload
    parsed_notes = None
    if notes_supplied:
        notes = payload.get("notes")
        if notes is not None and not isinstance(notes, str):
            db.session.rollback()
            return json_error("validation_error", "notes must be a string.", 400)
        parsed_notes = notes.strip() if isinstance(notes, str) else None

    inventory_fields, inv_err = _parse_room_inventory_overrides(payload, is_create=False)
    if inv_err is not None:
        db.session.rollback()
        return inv_err

    try:
        # End prior read snapshot and lock Room row first (Room -> Booking order)
        db.session.rollback()
        room = lock_room_for_update(room_id)
        if room is None:
            db.session.rollback()
            return json_error("not_found", "Room was not found.", 404)

        if not authorize_branch_access(room.branch_id, user):
            db.session.rollback()
            return json_error("forbidden", "You do not have access to this branch.", 403)

        if category_supplied:
            category, cat_err = _resolve_branch_category(raw_category_id, room.branch_id)
            if cat_err is not None:
                db.session.rollback()
                return cat_err
            room.category_id = category.id
            room.category = category

        if room_number_supplied:
            duplicate = db.session.execute(
                db.select(Room.id).where(
                    Room.branch_id == room.branch_id,
                    func.lower(Room.room_number) == parsed_room_number.lower(),
                    Room.id != room.id,
                )
            ).scalar_one_or_none()
            if duplicate is not None:
                db.session.rollback()
                return json_error(
                    "duplicate_room",
                    "A room with this room_number already exists in this branch.",
                    409,
                )
            room.room_number = parsed_room_number

        if floor_supplied:
            room.floor = parsed_floor

        target_status = parsed_status if status_supplied else room.status
        target_is_active = parsed_is_active if is_active_supplied else room.is_active

        conflict_err = validate_room_booking_consistency(
            room.id,
            target_status,
            target_is_active,
            lock_rows=False,
        )
        if conflict_err is not None:
            db.session.rollback()
            return conflict_err

        previous_status = room.status
        previous_is_active = bool(room.is_active)

        room.status = target_status
        room.is_active = target_is_active

        if notes_supplied:
            room.notes = parsed_notes

        for field_name, field_value in inventory_fields.items():
            setattr(room, field_name, field_value)

        notify_room_status_event(
            room,
            previous_status=previous_status,
            previous_is_active=previous_is_active,
        )
        if previous_status != room.status or previous_is_active != bool(room.is_active):
            record_admin_audit(
                actor_user_id=user.id if user else None,
                action_type="room_inventory_status_updated",
                target_type="room",
                target_id=room.id,
                branch_id=room.branch_id,
                reason=parsed_notes if notes_supplied and parsed_notes else None,
                summary=f"Updated Room {room.room_number}: {previous_status} -> {room.status}",
                details={
                    "branch_id": room.branch_id,
                    "category_id": room.category_id,
                    "room_id": room.id,
                    "room_number": room.room_number,
                    "previous_value": f"{previous_status} (active={previous_is_active})",
                    "new_value": f"{room.status} (active={bool(room.is_active)})",
                    "previous_status": previous_status,
                    "new_status": room.status,
                    "previous_is_active": previous_is_active,
                    "new_is_active": bool(room.is_active),
                },
            )
        db.session.commit()
    except ValueError:
        db.session.rollback()
        current_app.logger.warning("Validation error saving room")
        return json_error("validation_error", "Provided room details are invalid.", 400)
    except IntegrityError:
        db.session.rollback()
        return json_error(
            "duplicate_room",
            "A room with this room_number already exists in this branch.",
            409,
        )
    except SQLAlchemyError:
        return _database_error_response("update_room")

    snapshots = _load_room_reservation_snapshots([room.id])
    return (
        jsonify(
            {
                "message": "Room updated successfully.",
                "room": serialize_room(room, reservation_snapshot=snapshots.get(room.id)),
            }
        ),
        200,
    )


@rooms_bp.route("/<int:room_id>/status", methods=["PATCH"])
@roles_required("owner", "branch_manager")
def update_room_status(room_id: int):
    """Update only a room's operational status (and optional notes) with Room -> Booking locking."""
    user = get_current_user()
    initial_room = db.session.get(Room, room_id)
    if initial_room is None:
        return json_error("not_found", "Room was not found.", 404)

    if not authorize_branch_access(initial_room.branch_id, user):
        return json_error("forbidden", "You do not have access to this branch.", 403)

    payload, err = get_json_body()
    if err is not None:
        db.session.rollback()
        return err

    status, status_err = _validate_room_status(payload.get("status"))
    if status_err is not None:
        db.session.rollback()
        return status_err

    notes_supplied = "notes" in payload
    parsed_notes = None
    if notes_supplied:
        notes = payload.get("notes")
        if notes is not None and not isinstance(notes, str):
            db.session.rollback()
            return json_error("validation_error", "notes must be a string.", 400)
        parsed_notes = notes.strip() if isinstance(notes, str) else None

    reason_text = None
    if "reason" in payload and payload.get("reason") is not None:
        raw_reason = payload.get("reason")
        if not isinstance(raw_reason, str):
            db.session.rollback()
            return json_error("validation_error", "reason must be a string.", 400)
        cleaned_reason = raw_reason.strip()
        if len(cleaned_reason) > 500:
            db.session.rollback()
            return json_error("validation_error", "reason cannot exceed 500 characters.", 400)
        reason_text = cleaned_reason or None

    try:
        db.session.rollback()
        room = lock_room_for_update(room_id)
        if room is None:
            db.session.rollback()
            return json_error("not_found", "Room was not found.", 404)

        if not authorize_branch_access(room.branch_id, user):
            db.session.rollback()
            return json_error("forbidden", "You do not have access to this branch.", 403)

        conflict_err = validate_room_booking_consistency(
            room.id,
            status,
            room.is_active,
            lock_rows=False,
        )
        if conflict_err is not None:
            db.session.rollback()
            return conflict_err

        previous_status = room.status
        previous_is_active = bool(room.is_active)
        room.status = status
        if notes_supplied:
            room.notes = parsed_notes
        elif reason_text is not None:
            room.notes = reason_text

        notify_room_status_event(
            room,
            previous_status=previous_status,
            previous_is_active=previous_is_active,
        )
        if previous_status != room.status:
            record_admin_audit(
                actor_user_id=user.id if user else None,
                action_type="room_inventory_status_updated",
                target_type="room",
                target_id=room.id,
                branch_id=room.branch_id,
                reason=reason_text or (parsed_notes if notes_supplied else None),
                summary=f"Room {room.room_number} status: {previous_status} -> {room.status}",
                details={
                    "branch_id": room.branch_id,
                    "category_id": room.category_id,
                    "room_id": room.id,
                    "room_number": room.room_number,
                    "previous_value": previous_status,
                    "new_value": room.status,
                    "previous_status": previous_status,
                    "new_status": room.status,
                },
            )
        db.session.commit()
    except ValueError:
        db.session.rollback()
        current_app.logger.warning("Validation error saving room")
        return json_error("validation_error", "Provided room details are invalid.", 400)
    except SQLAlchemyError:
        return _database_error_response("update_room_status")

    snapshots = _load_room_reservation_snapshots([room.id])
    return (
        jsonify(
            {
                "message": "Room status updated successfully.",
                "room": serialize_room(room, reservation_snapshot=snapshots.get(room.id)),
            }
        ),
        200,
    )


@rooms_bp.route("/<int:room_id>", methods=["DELETE"])
@roles_required("owner", "branch_manager")
def delete_room(room_id: int):
    """Delete a room only if no bookings reference it."""
    user = get_current_user()
    initial_room = db.session.get(Room, room_id)
    if initial_room is None:
        return json_error("not_found", "Room was not found.", 404)

    if not authorize_branch_access(initial_room.branch_id, user):
        return json_error("forbidden", "You do not have access to this branch.", 403)

    try:
        db.session.rollback()
        room = lock_room_for_update(room_id)
        if room is None:
            db.session.rollback()
            return json_error("not_found", "Room was not found.", 404)

        if not authorize_branch_access(room.branch_id, user):
            db.session.rollback()
            return json_error("forbidden", "You do not have access to this branch.", 403)

        linked_booking = db.session.execute(
            db.select(Booking.id)
            .where(Booking.room_id == room.id)
            .limit(1)
        ).scalar_one_or_none()
        if linked_booking is not None:
            db.session.rollback()
            return json_error(
                "room_in_use",
                "Cannot delete room because bookings reference it.",
                409,
            )

        deleted_branch_id = room.branch_id
        deleted_cat_id = room.category_id
        deleted_room_number = room.room_number
        deleted_status = room.status
        db.session.delete(room)
        record_admin_audit(
            actor_user_id=user.id if user else None,
            action_type="room_inventory_deleted",
            target_type="room",
            target_id=room_id,
            branch_id=deleted_branch_id,
            reason="Deleted unused room",
            summary=f"Deleted Room {deleted_room_number}",
            details={
                "branch_id": deleted_branch_id,
                "category_id": deleted_cat_id,
                "room_id": room_id,
                "room_number": deleted_room_number,
                "previous_value": deleted_status,
                "new_value": "deleted",
            },
        )
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return json_error(
            "room_in_use",
            "Cannot delete room because it is referenced by existing records.",
            409,
        )
    except SQLAlchemyError:
        return _database_error_response("delete_room")

    return jsonify({"message": "Room deleted successfully."}), 200


@rooms_bp.route("/bulk-delete", methods=["POST"])
@roles_required("owner", "branch_manager")
def bulk_delete_rooms():
    """Bulk-delete selected rooms safely, skipping any rooms referenced by bookings."""
    user = get_current_user()
    payload, err = get_json_body()
    if err is not None:
        return err

    raw_ids = payload.get("room_ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        return json_error("validation_error", "room_ids must be a non-empty list of integers.", 400)
    if len(raw_ids) > 200:
        return json_error("validation_error", "Cannot delete more than 200 rooms at once.", 400)

    room_ids: list[int] = []
    seen: set[int] = set()
    for raw_id in raw_ids:
        if isinstance(raw_id, bool) or not isinstance(raw_id, int) or raw_id < 1:
            return json_error("validation_error", "Every room_id must be a positive integer.", 400)
        if raw_id not in seen:
            seen.add(raw_id)
            room_ids.append(raw_id)

    sorted_ids = sorted(room_ids)

    try:
        db.session.rollback()
        locked_rooms = (
            db.session.execute(
                db.select(Room)
                .where(Room.id.in_(sorted_ids))
                .order_by(Room.id.asc())
                .with_for_update()
            )
            .scalars()
            .all()
        )
        rooms_by_id = {room.id: room for room in locked_rooms}

        # Enforce strict branch authorization across all requested existing rooms before deleting any.
        for room in locked_rooms:
            if not authorize_branch_access(room.branch_id, user):
                db.session.rollback()
                return json_error(
                    "forbidden",
                    "You do not have access to delete one or more selected rooms.",
                    403,
                )

        existing_ids = list(rooms_by_id.keys())
        blocked_room_ids: set[int] = set()
        if existing_ids:
            blocked_rows = (
                db.session.execute(
                    db.select(Booking.room_id)
                    .where(Booking.room_id.in_(existing_ids))
                    .distinct()
                )
                .scalars()
                .all()
            )
            blocked_room_ids = set(blocked_rows)

        deleted_ids: list[int] = []
        deleted_labels: list[str] = []
        skipped_rooms: list[dict] = []
        not_found_ids: list[int] = []

        for rid in sorted_ids:
            room = rooms_by_id.get(rid)
            if room is None:
                not_found_ids.append(rid)
                continue
            if rid in blocked_room_ids:
                skipped_rooms.append(
                    {
                        "id": room.id,
                        "room_number": room.room_number,
                        "branch_id": room.branch_id,
                        "reason": "Referenced by existing booking(s).",
                    }
                )
                continue
            deleted_ids.append(room.id)
            deleted_labels.append(str(room.room_number))
            db.session.delete(room)

        if not deleted_ids:
            db.session.rollback()
            if skipped_rooms:
                return (
                    jsonify(
                        {
                            "error": "rooms_in_use",
                            "message": (
                                f"None of the {len(skipped_rooms)} selected room(s) could be deleted "
                                "because existing bookings reference them."
                            ),
                            "deleted_ids": [],
                            "deleted_count": 0,
                            "skipped_rooms": skipped_rooms,
                            "not_found_ids": not_found_ids,
                        }
                    ),
                    409,
                )
            return json_error("not_found", "None of the selected rooms were found.", 404)

        from app.services.audit_service import record_admin_audit

        record_admin_audit(
            actor_user_id=user.id if user else None,
            action_type="rooms_bulk_deleted",
            target_type="room",
            target_id=",".join(str(i) for i in deleted_ids[:10]),
            summary=f"Bulk deleted {len(deleted_ids)} room(s): {', '.join(deleted_labels[:12])}",
            details={
                "deleted_ids": deleted_ids,
                "deleted_count": len(deleted_ids),
                "skipped_count": len(skipped_rooms),
                "not_found_count": len(not_found_ids),
            },
        )
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return json_error(
            "rooms_in_use",
            "Bulk deletion failed because one or more selected rooms are referenced by existing records.",
            409,
        )
    except SQLAlchemyError:
        return _database_error_response("bulk_delete_rooms")

    msg = f"Deleted {len(deleted_ids)} room(s)."
    if skipped_rooms:
        msg += f" Skipped {len(skipped_rooms)} room(s) referenced by existing bookings."
    if not_found_ids:
        msg += f" {len(not_found_ids)} room(s) were not found."

    return (
        jsonify(
            {
                "message": msg,
                "deleted_ids": deleted_ids,
                "deleted_count": len(deleted_ids),
                "skipped_rooms": skipped_rooms,
                "not_found_ids": not_found_ids,
            }
        ),
        200,
    )
