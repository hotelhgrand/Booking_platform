import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import case, func, or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import joinedload, selectinload

from app.auth.decorators import (
    authenticated_required,
    authorize_branch_access,
    get_current_user,
    roles_required,
)
from app.extensions import db
from app.models import (
    BOOKING_STATUSES,
    CANCELLATION_INITIATORS,
    Branch,
    Booking,
    Payment,
    Room,
    User,
)
from app.models.base import ensure_utc, utcnow
from app.models.payment import PAYMENT_METHODS, PAYMENT_STATUSES
from app.routes.helpers import (
    INT32_MAX,
    build_user_phone_search_clauses,
    enforce_operations_read_rate_limit,
    escape_like_pattern,
    get_json_body,
    json_error,
    paginate_select,
    parse_bool,
    parse_date_range,
    parse_int,
    parse_pagination_params,
    resolve_authorized_branch,
)
from app.services.availability import (
    BLOCKING_BOOKING_STATUSES,
    SUCCESSFUL_PAYMENT_STATUSES,
    SUPPORTED_CURRENCY,
    ZERO_MONEY,
    _format_ist_timestamp_label,
    compute_booking_balance,
    get_branch_cleaning_buffer_delta,
    get_room_active_turnaround_until,
    has_overlapping_blocking_booking,
    is_room_available,
    lock_booking_payments_for_update,
    lock_room_and_booking,
    lock_room_for_update,
    parse_utc_datetime,
    resolve_booking_extension_pricing,
    resolve_room_booking_pricing,
    to_money_decimal,
    validate_booking_source,
    validate_booking_type,
    validate_room_and_category_bookable,
)

from app.services.booking_service import (
    EDITABLE_BOOKING_STATUSES as _SHARED_EDITABLE_BOOKING_STATUSES,
    MAX_SPECIAL_REQUESTS_LENGTH as _SHARED_MAX_SPECIAL_REQUESTS_LENGTH,
    compute_public_booking_request_hash,
    compute_public_category_booking_request_hash,
    execute_locked_booking_cancellation,
    execute_locked_booking_creation,
    execute_locked_category_booking_creation,
    resolve_booking_cancellation_audit,
    resolve_booking_no_show_audit,
    resolve_or_create_guest_customer,
    validate_guest_contact,
    validate_idempotency_key_header,
    validate_special_requests as _validate_special_requests,
)
from app.services.audit_service import record_admin_audit
from app.services.notification_service import (
    notify_booking_checked_in,
    notify_booking_checked_out,
    notify_booking_no_show,
    notify_partially_paid_no_show_review,
    notify_payment_succeeded,
)

bookings_bp = Blueprint("bookings", __name__, url_prefix="/api/bookings")

EDITABLE_BOOKING_STATUSES = _SHARED_EDITABLE_BOOKING_STATUSES
HISTORY_BOOKING_STATUSES = ("checked_out", "cancelled", "no_show")
MAX_SPECIAL_REQUESTS_LENGTH = _SHARED_MAX_SPECIAL_REQUESTS_LENGTH
PROHIBITED_BOOKING_UPDATE_FIELDS = (
    "booking_type",
    "check_in_at",
    "check_out_at",
    "duration_units",
    "duration_hours",
    "duration",
    "extend_hours",
    "extend_days",
)


def _database_error_response(operation: str):
    db.session.rollback()
    current_app.logger.exception("Database error during %s", operation)
    return json_error(
        "database_error",
        "A database error occurred while processing the booking request.",
        503,
    )


def _format_dt(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def serialize_booking(booking: Booking) -> dict:
    """Serialize a Booking model into a JSON-safe dictionary."""
    payments_list = list(booking.payments or [])
    booking_total, paid_amount, refunded_amount, outstanding_balance = compute_booking_balance(
        booking, payments_list
    )
    if paid_amount <= ZERO_MONEY and refunded_amount > ZERO_MONEY:
        payment_status = "refunded"
    elif booking_total <= ZERO_MONEY or paid_amount <= ZERO_MONEY:
        payment_status = "unpaid"
    elif outstanding_balance <= ZERO_MONEY:
        payment_status = "paid"
    else:
        payment_status = "partially_paid"

    late_payment_review = any(
        bool(getattr(p, "post_cancellation", False))
        and bool(getattr(p, "requires_investigation", False))
        and getattr(p, "investigation_status", None) == "late_payment_review"
        for p in payments_list
    )

    guest_name = booking.guest_name or (booking.customer.full_name if booking.customer else None)
    guest_email = booking.guest_email or (booking.customer.email if booking.customer else None)
    guest_phone = booking.guest_phone or (booking.customer.phone if booking.customer else None)

    cancellation_audit = resolve_booking_cancellation_audit(booking)
    no_show_audit = resolve_booking_no_show_audit(booking)

    data = {
        "id": booking.id,
        "booking_reference": booking.booking_reference,
        "branch_id": booking.branch_id,
        "room_id": booking.room_id,
        "user_id": booking.user_id,
        "booking_type": booking.booking_type,
        "booking_source": booking.booking_source,
        "status": booking.status,
        "check_in_at": _format_dt(booking.check_in_at),
        "check_out_at": _format_dt(booking.check_out_at),
        "actual_check_in_at": _format_dt(booking.actual_check_in_at),
        "actual_check_out_at": _format_dt(booking.actual_check_out_at),
        "guest_count": booking.guest_count,
        "duration_units": booking.duration_units,
        "unit_rate": float(booking.unit_rate),
        "total_amount": float(booking.total_amount),
        "pricing_mode": booking.pricing_mode or booking.booking_type,
        "base_package_price": (
            float(booking.base_package_price)
            if booking.base_package_price is not None
            else None
        ),
        "extra_person_count": booking.extra_person_count or 0,
        "extra_person_fee_total": float(booking.extra_person_fee_total or 0),
        "pricing_snapshot": booking.pricing_snapshot,
        "currency": SUPPORTED_CURRENCY,
        "payment_status": payment_status,
        "late_payment_review": late_payment_review,
        "paid_amount": float(paid_amount),
        "refunded_amount": float(refunded_amount),
        "outstanding_balance": float(outstanding_balance),
        "special_requests": booking.special_requests,
        "cancellation_reason": cancellation_audit["cancellation_reason"],
        "cancelled_by": cancellation_audit["cancelled_by_user_id"],
        "cancelled_at": cancellation_audit["cancelled_at"],
        "cancelled_at_ist": cancellation_audit["cancelled_at_ist"],
        "cancellation_initiator": cancellation_audit["initiated_by"],
        "cancellation_source": cancellation_audit["cancellation_source"],
        "cancellation_audit": cancellation_audit,
        "cancelled_by_user": cancellation_audit["cancelled_by_user"],
        "no_show_reason": no_show_audit["no_show_reason"],
        "no_show_marked_by": no_show_audit["marked_by_user_id"],
        "no_show_marked_at": no_show_audit["marked_at"],
        "no_show_marked_at_ist": no_show_audit["marked_at_ist"],
        "no_show_initiator": no_show_audit["initiated_by"],
        "no_show_source": no_show_audit["no_show_source"],
        "no_show_audit": no_show_audit,
        "no_show_marked_by_user": no_show_audit["marked_by_user"],
        "created_at": _format_dt(booking.created_at),
        "updated_at": _format_dt(booking.updated_at),
        "guest": {
            "full_name": guest_name,
            "email": guest_email,
            "phone": guest_phone,
        },
    }
    if booking.branch is not None:
        data["branch"] = {
            "id": booking.branch.id,
            "name": booking.branch.name,
            "code": booking.branch.code,
            "city": booking.branch.city,
        }
    if booking.room is not None:
        data["room"] = {
            "id": booking.room.id,
            "room_number": booking.room.room_number,
            "floor": booking.room.floor,
            "status": booking.room.status,
            "is_ac": bool(booking.room.is_ac),
            "category_id": booking.room.category_id,
            "category_name": booking.room.category.name if booking.room.category else None,
        }
    if booking.customer is not None:
        data["customer"] = {
            "id": booking.customer.id,
            "full_name": guest_name or booking.customer.full_name,
            "email": guest_email or booking.customer.email,
            "phone": guest_phone or booking.customer.phone,
        }
    return data


def _generate_booking_reference() -> str:
    return f"HGR-{uuid.uuid4().hex[:12].upper()}"


def _validate_booking_status(value, allowed=BOOKING_STATUSES) -> tuple[str | None, tuple | None]:
    if not isinstance(value, str) or value.strip() not in allowed:
        return None, json_error(
            "validation_error",
            f"status must be one of: {', '.join(allowed)}.",
            400,
        )
    return value.strip(), None


def _can_access_booking(booking: Booking, user: User) -> bool:
    if user.role == "owner":
        return True
    if user.role == "branch_manager":
        return user.branch_id is not None and booking.branch_id == user.branch_id
    if user.role == "customer":
        return booking.user_id == user.id
    return False


def _load_authorized_booking(booking_id: int, user: User) -> tuple[Booking | None, tuple | None]:
    booking = db.session.execute(
        db.select(Booking)
        .options(
            selectinload(Booking.branch),
            selectinload(Booking.room).selectinload(Room.category),
            selectinload(Booking.customer),
            selectinload(Booking.cancelled_by_user),
            selectinload(Booking.no_show_marked_by_user),
            selectinload(Booking.payments),
        )
        .where(Booking.id == booking_id)
    ).scalar_one_or_none()
    if booking is None:
        return None, json_error("not_found", "Booking was not found.", 404)

    if not _can_access_booking(booking, user):
        return None, json_error("forbidden", "You do not have access to this booking.", 403)

    return booking, None


def _lock_current_room_and_booking(
    booking_id: int,
    initial_room_id: int,
) -> tuple[Room | None, Booking | None, tuple | None]:
    """Lock Room then Booking in canonical order, retrying once if room_id changed before lock."""
    room, booking = lock_room_and_booking(booking_id, initial_room_id)
    if booking is None:
        db.session.rollback()
        return None, None, json_error("not_found", "Booking was not found.", 404)

    if room is None or booking.room_id != room.id:
        db.session.rollback()
        room, booking = lock_room_and_booking(booking_id, booking.room_id)
        if booking is None:
            db.session.rollback()
            return None, None, json_error("not_found", "Booking was not found.", 404)
        if room is None or booking.room_id != room.id:
            db.session.rollback()
            return None, None, json_error(
                "booking_conflict",
                "Booking room assignment changed concurrently. Please retry.",
                409,
            )

    return room, booking, None


OFFLINE_BOOKING_PAYMENT_METHODS = ("cash", "upi", "card", "bank_transfer", "wallet")


@bookings_bp.route("", methods=["POST"])
@authenticated_required
def create_booking():
    """Create a pending or staff-confirmed hourly/full-day booking with optional offline payment."""
    current_user = get_current_user()
    idempotency_key = None
    if "Idempotency-Key" in request.headers:
        idempotency_key, idem_err = validate_idempotency_key_header(
            request.headers.get("Idempotency-Key")
        )
        if idem_err is not None:
            return idem_err

    payload, err = get_json_body()
    if err is not None:
        return err

    inline_guest_contact: tuple[str, str, str] | None = None
    target_customer_id: int | None = None

    if current_user.role == "customer":
        supplied_user_id = payload.get("user_id")
        if supplied_user_id is not None:
            parsed_uid, uid_err = parse_int(supplied_user_id, "user_id", required=True, minimum=1)
            if uid_err is not None:
                return uid_err
            if parsed_uid != current_user.id:
                return json_error(
                    "forbidden",
                    "Customers can only create bookings for themselves.",
                    403,
                )
        target_customer_id = current_user.id
    elif current_user.role in ("owner", "branch_manager"):
        if payload.get("user_id") is not None:
            target_user_id, uid_err = parse_int(
                payload.get("user_id"),
                "user_id",
                required=True,
                minimum=1,
            )
            if uid_err is not None:
                return uid_err
            target_customer = db.session.get(User, target_user_id)
            if target_customer is None:
                return json_error("user_not_found", "Target customer was not found.", 404)
            if target_customer.role != "customer":
                return json_error(
                    "validation_error",
                    "Bookings can only be created for customer accounts.",
                    400,
                )
            if not target_customer.is_active:
                return json_error(
                    "user_inactive",
                    "Target customer account is inactive.",
                    400,
                )
            target_customer_id = target_customer.id
        elif isinstance(payload.get("guest"), dict):
            parsed_guest, g_err = validate_guest_contact(payload["guest"])
            if g_err is not None:
                return g_err
            inline_guest_contact = parsed_guest
        else:
            return json_error(
                "validation_error",
                "user_id is required when creating a booking.",
                400,
            )
    else:
        return json_error("forbidden", "You do not have permission to create bookings.", 403)

    room_id: int | None = None
    category_id: int | None = None
    is_ac_filter: bool | None = None

    if payload.get("room_id") is not None:
        room_id, room_err = parse_int(payload.get("room_id"), "room_id", required=True, minimum=1)
        if room_err is not None:
            return room_err
    elif current_user.role in ("owner", "branch_manager") and payload.get("category_id") is not None:
        category_id, cat_err = parse_int(
            payload.get("category_id"),
            "category_id",
            required=True,
            minimum=1,
        )
        if cat_err is not None:
            return cat_err
        if "is_ac" in payload and payload.get("is_ac") is not None:
            is_ac_filter, ac_err = parse_bool(payload.get("is_ac"), "is_ac", allow_null=False)
            if ac_err is not None:
                return ac_err
    else:
        return json_error("validation_error", "room_id is required.", 400)

    supplied_branch_id = None
    if payload.get("branch_id") is not None:
        supplied_branch_id, b_err = parse_int(
            payload.get("branch_id"),
            "branch_id",
            required=True,
            minimum=1,
        )
        if b_err is not None:
            return b_err
        if current_user.role == "branch_manager" and supplied_branch_id != current_user.branch_id:
            return json_error("forbidden", "You do not have access to this branch.", 403)
    elif category_id is not None:
        if current_user.role == "branch_manager":
            supplied_branch_id = current_user.branch_id
        else:
            return json_error(
                "validation_error",
                "branch_id is required when booking by category_id.",
                400,
            )

    booking_type, type_err = validate_booking_type(payload.get("booking_type"))
    if type_err is not None:
        return type_err

    if "booking_source" in payload and payload.get("booking_source") is not None:
        booking_source, src_err = validate_booking_source(payload.get("booking_source"))
        if src_err is not None:
            return src_err
    else:
        booking_source = "online"

    if current_user.role == "customer" and booking_source != "online":
        return json_error(
            "forbidden",
            "Customers can only create online bookings.",
            403,
        )

    confirm_immediately = False
    if "confirm" in payload and payload.get("confirm") is not None:
        if current_user.role not in ("owner", "branch_manager"):
            return json_error(
                "forbidden",
                "Only authorized staff can confirm bookings on creation.",
                403,
            )
        confirm_immediately, conf_err = parse_bool(payload.get("confirm"), "confirm", allow_null=False)
        if conf_err is not None:
            return conf_err

    initial_payment_spec: dict | None = None
    if "initial_payment" in payload and payload.get("initial_payment") is not None:
        if current_user.role not in ("owner", "branch_manager"):
            return json_error(
                "forbidden",
                "Only authorized staff can record initial offline payments.",
                403,
            )
        if booking_source not in ("offline", "walk_in"):
            return json_error(
                "validation_error",
                "initial_payment is only allowed for offline or walk_in bookings.",
                400,
            )
        raw_ip = payload.get("initial_payment")
        if not isinstance(raw_ip, dict):
            return json_error("validation_error", "initial_payment must be a JSON object.", 400)
        raw_amt = raw_ip.get("amount_paid", 0)
        try:
            parsed_amt = to_money_decimal(raw_amt)
        except Exception:
            return json_error("validation_error", "amount_paid must be a valid non-negative amount.", 400)
        if parsed_amt < ZERO_MONEY:
            return json_error("validation_error", "amount_paid cannot be negative.", 400)
        if parsed_amt > ZERO_MONEY:
            raw_method = raw_ip.get("payment_method")
            cleaned_method = (
                raw_method.strip().lower() if isinstance(raw_method, str) else ""
            )
            if cleaned_method not in OFFLINE_BOOKING_PAYMENT_METHODS:
                return json_error(
                    "validation_error",
                    f"payment_method must be one of: {', '.join(OFFLINE_BOOKING_PAYMENT_METHODS)}.",
                    400,
                )
            tx_ref = None
            if raw_ip.get("transaction_reference") is not None:
                if not isinstance(raw_ip.get("transaction_reference"), str):
                    return json_error("validation_error", "transaction_reference must be a string.", 400)
                tx_ref = raw_ip["transaction_reference"].strip() or None
                if tx_ref and len(tx_ref) > 100:
                    return json_error("validation_error", "transaction_reference max 100 characters.", 400)
            notes = None
            if raw_ip.get("notes") is not None:
                if not isinstance(raw_ip.get("notes"), str):
                    return json_error("validation_error", "initial_payment notes must be a string.", 400)
                notes = raw_ip["notes"].strip()[:500] or None
            initial_payment_spec = {
                "amount": parsed_amt,
                "payment_method": cleaned_method,
                "transaction_reference": tx_ref,
                "notes": notes,
            }
            confirm_immediately = True

    check_in_at, ci_err = parse_utc_datetime(payload.get("check_in_at"), "check_in_at")
    if ci_err is not None:
        return ci_err

    check_out_at, co_err = parse_utc_datetime(payload.get("check_out_at"), "check_out_at")
    if co_err is not None:
        return co_err

    if "guest_count" in payload:
        guest_count, gc_err = parse_int(
            payload.get("guest_count"),
            "guest_count",
            required=True,
            minimum=1,
        )
        if gc_err is not None:
            return gc_err
    else:
        guest_count = 1

    special_requests, sr_err = _validate_special_requests(payload.get("special_requests"))
    if sr_err is not None:
        return sr_err

    target_status = "confirmed" if confirm_immediately else "pending"

    def _resolve_customer():
        if target_customer_id is not None:
            return target_customer_id, None
        guest_u, resolve_err = resolve_or_create_guest_customer(
            inline_guest_contact[0],
            inline_guest_contact[1],
            inline_guest_contact[2],
            branch_id=supplied_branch_id,
            room_id=room_id,
            allow_password_protected=True,
        )
        if resolve_err is not None:
            return None, resolve_err
        return guest_u.id, None

    created_payment_holder: dict[str, Payment | None] = {"payment": None}

    def _attach_initial_payment(booking: Booking, room: Room):
        if initial_payment_spec is None:
            return None
        amt = initial_payment_spec["amount"]
        total_dec = to_money_decimal(booking.total_amount)
        if amt > total_dec:
            return json_error(
                "overpayment",
                f"Initial payment {amt} exceeds booking total amount {total_dec}.",
                409,
            )
        tx_ref = initial_payment_spec["transaction_reference"]
        if tx_ref is not None:
            existing_tx = db.session.execute(
                db.select(Payment.id).where(Payment.transaction_reference == tx_ref)
            ).scalar_one_or_none()
            if existing_tx is not None:
                return json_error(
                    "duplicate_transaction_reference",
                    "A payment with this transaction_reference already exists.",
                    409,
                )
        staff_tag = f"Collected by staff #{current_user.id}"
        raw_notes = initial_payment_spec["notes"]
        combined_notes = (
            f"{raw_notes} · {staff_tag}"[:500]
            if raw_notes
            else staff_tag
        )
        pay = Payment(
            booking_id=booking.id,
            branch_id=booking.branch_id,
            user_id=booking.user_id,
            amount=amt,
            currency=SUPPORTED_CURRENCY,
            payment_method=initial_payment_spec["payment_method"],
            status="completed",
            transaction_reference=tx_ref,
            paid_at=utcnow(),
            notes=combined_notes,
            refunded_amount=ZERO_MONEY,
        )
        db.session.add(pay)
        db.session.flush()
        notify_payment_succeeded(booking, pay)
        created_payment_holder["payment"] = pay
        return None

    request_hash = None
    idempotency_meta: dict = {}
    if idempotency_key is not None:
        hash_contact = (
            inline_guest_contact
            if inline_guest_contact is not None
            else ("staff-booking", f"user-{target_customer_id}@internal.local", f"+91{target_customer_id:010d}")
        )
        if category_id is not None:
            request_hash = compute_public_category_booking_request_hash(
                branch_id=supplied_branch_id,
                category_id=category_id,
                is_ac=is_ac_filter,
                booking_type=booking_type,
                booking_source=booking_source,
                check_in_at=check_in_at,
                check_out_at=check_out_at,
                guest_count=guest_count,
                special_requests=special_requests,
                full_name=hash_contact[0],
                email=hash_contact[1],
                phone=hash_contact[2],
            )
        else:
            idempotency_branch_id = supplied_branch_id
            if idempotency_branch_id is None and room_id is not None:
                idempotency_branch_id = (
                    db.session.execute(
                        db.select(Room.branch_id).where(Room.id == room_id)
                    ).scalar_one_or_none()
                    or 0
                )
            request_hash = compute_public_booking_request_hash(
                room_id=room_id,
                branch_id=idempotency_branch_id,
                booking_type=booking_type,
                booking_source=booking_source,
                check_in_at=check_in_at,
                check_out_at=check_out_at,
                guest_count=guest_count,
                special_requests=special_requests,
                full_name=hash_contact[0],
                email=hash_contact[1],
                phone=hash_contact[2],
            )
        if confirm_immediately or initial_payment_spec is not None:
            payment_fingerprint = json.dumps(
                {
                    "base_hash": request_hash,
                    "confirm": bool(confirm_immediately),
                    "initial_payment": (
                        {
                            "amount": str(initial_payment_spec["amount"]),
                            "payment_method": initial_payment_spec["payment_method"],
                            "transaction_reference": initial_payment_spec["transaction_reference"],
                        }
                        if initial_payment_spec is not None
                        else None
                    ),
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            request_hash = hashlib.sha256(payment_fingerprint.encode("utf-8")).hexdigest()

    if category_id is not None:
        created_booking, create_err = execute_locked_category_booking_creation(
            branch_id=supplied_branch_id,
            category_id=category_id,
            is_ac=is_ac_filter,
            booking_type=booking_type,
            booking_source=booking_source,
            check_in_at=check_in_at,
            check_out_at=check_out_at,
            guest_count=guest_count,
            special_requests=special_requests,
            status=target_status,
            resolve_customer_fn=_resolve_customer,
            guest_snapshot=inline_guest_contact,
            create_notification=True,
            lock_room_fn=lock_room_for_update,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            idempotency_meta=idempotency_meta,
            post_flush_fn=_attach_initial_payment if initial_payment_spec else None,
        )
    else:
        created_booking, create_err = execute_locked_booking_creation(
            room_id=room_id,
            supplied_branch_id=supplied_branch_id,
            require_branch_match=False,
            booking_type=booking_type,
            booking_source=booking_source,
            check_in_at=check_in_at,
            check_out_at=check_out_at,
            guest_count=guest_count,
            special_requests=special_requests,
            status=target_status,
            resolve_customer_fn=_resolve_customer,
            guest_snapshot=inline_guest_contact,
            create_notification=True,
            caller_branch_manager_branch_id=(
                current_user.branch_id if current_user.role == "branch_manager" else None
            ),
            lock_room_fn=lock_room_for_update,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            idempotency_meta=idempotency_meta,
            post_flush_fn=_attach_initial_payment if initial_payment_spec else None,
        )
    if create_err is not None:
        return create_err

    is_replay = bool(idempotency_meta.get("idempotent_replay", False))
    created_payment = created_payment_holder.get("payment")
    if created_payment is None and created_booking.payments:
        completed_payments = [p for p in created_booking.payments if p.status == "completed"]
        if completed_payments:
            created_payment = completed_payments[-1]

    response_payload = {
        "message": "Booking created successfully.",
        "booking": serialize_booking(created_booking),
        "idempotent_replay": is_replay,
    }
    if created_payment is not None:
        from app.routes.payments import serialize_payment

        response_payload["payment"] = serialize_payment(created_payment)

    return (
        jsonify(response_payload),
        200 if is_replay else 201,
    )


MAX_BOOKING_SEARCH_LENGTH = 120


def _apply_date_range_filter(
    stmt,
    column,
    raw_from: str | None,
    raw_to: str | None,
    from_field: str,
    to_field: str,
):
    """Apply validated UTC date/datetime lower and upper bounds to a query column."""
    start_dt, end_dt, end_exclusive, range_err = parse_date_range(
        raw_from,
        raw_to,
        from_field,
        to_field,
    )
    if range_err is not None:
        return None, range_err
    if start_dt is not None:
        stmt = stmt.where(column >= start_dt)
    if end_dt is not None:
        stmt = stmt.where(column < end_dt if end_exclusive else column <= end_dt)
    return stmt, None


def _query_bookings_for_user(
    current_user: User,
    *,
    allowed_statuses: tuple[str, ...] = BOOKING_STATUSES,
    enforce_statuses: tuple[str, ...] | None = None,
):
    """Shared list/history query builder enforcing role, branch isolation, filters, and pagination."""
    stmt = (
        db.select(Booking)
        .options(
            joinedload(Booking.branch),
            joinedload(Booking.room).joinedload(Room.category),
            joinedload(Booking.customer),
            joinedload(Booking.cancelled_by_user),
            joinedload(Booking.no_show_marked_by_user),
            selectinload(Booking.payments),
        )
        .order_by(Booking.check_in_at.desc(), Booking.id.desc())
    )

    if enforce_statuses is not None:
        stmt = stmt.where(Booking.status.in_(enforce_statuses))

    raw_branch_id = request.args.get("branch_id")
    if current_user.role == "owner":
        branch, b_err = resolve_authorized_branch(
            raw_branch_id,
            current_user,
            required_for_owner=False,
            allow_inactive_for_owner=True,
        )
        if b_err is not None:
            return None, None, b_err
        if branch is not None:
            stmt = stmt.where(Booking.branch_id == branch.id)
    elif current_user.role == "branch_manager":
        branch, b_err = resolve_authorized_branch(
            raw_branch_id,
            current_user,
            required_for_owner=False,
            allow_inactive_for_owner=False,
        )
        if b_err is not None:
            return None, None, b_err
        stmt = stmt.where(Booking.branch_id == branch.id)
    elif current_user.role == "customer":
        stmt = stmt.where(Booking.user_id == current_user.id)
        if raw_branch_id is not None and raw_branch_id != "":
            branch_id, b_err = parse_int(raw_branch_id, "branch_id", required=True, minimum=1)
            if b_err is not None:
                return None, None, b_err
            stmt = stmt.where(Booking.branch_id == branch_id)
    else:
        return None, None, json_error("forbidden", "You do not have permission to view bookings.", 403)

    room_id, room_err = parse_int(request.args.get("room_id"), "room_id", required=False, minimum=1)
    if room_err is not None:
        return None, None, room_err
    if room_id is not None:
        stmt = stmt.where(Booking.room_id == room_id)

    raw_user_id = request.args.get("user_id")
    if raw_user_id is not None and raw_user_id != "":
        filter_user_id, uid_err = parse_int(raw_user_id, "user_id", required=True, minimum=1)
        if uid_err is not None:
            return None, None, uid_err
        if current_user.role == "customer" and filter_user_id != current_user.id:
            return (
                None,
                None,
                json_error("forbidden", "Customers can only view their own bookings.", 403),
            )
        stmt = stmt.where(Booking.user_id == filter_user_id)

    booking_id, bkid_err = parse_int(
        request.args.get("booking_id"),
        "booking_id",
        required=False,
        minimum=1,
    )
    if bkid_err is not None:
        return None, None, bkid_err
    if booking_id is not None:
        stmt = stmt.where(Booking.id == booking_id)

    raw_ref = request.args.get("booking_reference")
    if raw_ref is not None and raw_ref.strip() != "":
        cleaned_ref = raw_ref.strip()
        if len(cleaned_ref) > 32:
            return (
                None,
                None,
                json_error(
                    "validation_error",
                    "booking_reference must not exceed 32 characters.",
                    400,
                ),
            )
        stmt = stmt.where(
            Booking.booking_reference.ilike(
                f"%{escape_like_pattern(cleaned_ref)}%", escape="\\"
            )
        )

    raw_status = request.args.get("status")
    if raw_status is not None and raw_status != "":
        status_filter, status_err = _validate_booking_status(raw_status, allowed=allowed_statuses)
        if status_err is not None:
            return None, None, status_err
        stmt = stmt.where(Booking.status == status_filter)

    raw_initiator = request.args.get("cancellation_initiator")
    if raw_initiator is not None and raw_initiator.strip() != "":
        cleaned_initiator = raw_initiator.strip().lower()
        if cleaned_initiator not in CANCELLATION_INITIATORS:
            return (
                None,
                None,
                json_error(
                    "validation_error",
                    f"cancellation_initiator must be one of: {', '.join(CANCELLATION_INITIATORS)}.",
                    400,
                ),
            )
        stmt = stmt.where(Booking.cancellation_initiator == cleaned_initiator)

    raw_type = request.args.get("booking_type")
    if raw_type is not None and raw_type != "":
        type_filter, type_err = validate_booking_type(raw_type)
        if type_err is not None:
            return None, None, type_err
        stmt = stmt.where(Booking.booking_type == type_filter)

    raw_source = request.args.get("booking_source")
    if raw_source is not None and raw_source != "":
        source_filter, src_err = validate_booking_source(raw_source)
        if src_err is not None:
            return None, None, src_err
        stmt = stmt.where(Booking.booking_source == source_filter)

    raw_q = request.args.get("q")
    if raw_q is not None and raw_q.strip() != "":
        search_term = raw_q.strip()
        if len(search_term) > MAX_BOOKING_SEARCH_LENGTH:
            return (
                None,
                None,
                json_error(
                    "validation_error",
                    f"q must not exceed {MAX_BOOKING_SEARCH_LENGTH} characters.",
                    400,
                ),
            )
        pattern = f"%{escape_like_pattern(search_term)}%"
        stmt = stmt.join(User, Booking.user_id == User.id)
        search_clauses = [
            Booking.booking_reference.ilike(pattern, escape="\\"),
            User.full_name.ilike(pattern, escape="\\"),
            User.email.ilike(pattern, escape="\\"),
            *build_user_phone_search_clauses(User, search_term, pattern),
        ]
        if search_term.isdigit():
            numeric_id = int(search_term)
            if 1 <= numeric_id <= INT32_MAX:
                search_clauses.append(Booking.id == numeric_id)
        stmt = stmt.where(or_(*search_clauses))

    stmt, ci_range_err = _apply_date_range_filter(
        stmt,
        Booking.check_in_at,
        request.args.get("check_in_from"),
        request.args.get("check_in_to"),
        "check_in_from",
        "check_in_to",
    )
    if ci_range_err is not None:
        return None, None, ci_range_err

    stmt, co_range_err = _apply_date_range_filter(
        stmt,
        Booking.check_out_at,
        request.args.get("check_out_from"),
        request.args.get("check_out_to"),
        "check_out_from",
        "check_out_to",
    )
    if co_range_err is not None:
        return None, None, co_range_err

    stmt, cancelled_range_err = _apply_date_range_filter(
        stmt,
        Booking.cancelled_at,
        request.args.get("cancelled_from"),
        request.args.get("cancelled_to"),
        "cancelled_from",
        "cancelled_to",
    )
    if cancelled_range_err is not None:
        return None, None, cancelled_range_err

    page, limit, page_err = parse_pagination_params(default_limit=50, max_limit=100)
    if page_err is not None:
        return None, None, page_err

    bookings, pagination = paginate_select(stmt, page, limit)
    return bookings, pagination, None


@bookings_bp.route("", methods=["GET"])
@authenticated_required
def list_bookings():
    """List bookings scoped by caller role and optional filters."""
    current_user = get_current_user()
    bookings, pagination, err = _query_bookings_for_user(current_user)
    if err is not None:
        return err
    return (
        jsonify(
            {
                "bookings": [serialize_booking(b) for b in bookings],
                "pagination": pagination,
            }
        ),
        200,
    )


def _resolve_ist_day_boundaries(raw_date: str | None) -> tuple[str | None, datetime | None, datetime | None, tuple | None]:
    """Return (date_key, day_start_utc, day_end_utc, error) in Asia/Kolkata property timezone."""
    ist_tz = timezone(timedelta(hours=5, minutes=30))
    if raw_date is not None and raw_date.strip() != "":
        date_key = raw_date.strip()
        try:
            parsed = datetime.strptime(date_key, "%Y-%m-%d").date()
        except ValueError:
            return None, None, None, json_error(
                "validation_error",
                "date must be a valid YYYY-MM-DD calendar date.",
                400,
            )
    else:
        parsed = utcnow().astimezone(ist_tz).date()
        date_key = parsed.isoformat()

    day_start_ist = datetime(parsed.year, parsed.month, parsed.day, 0, 0, 0, tzinfo=ist_tz)
    day_end_ist = day_start_ist + timedelta(days=1)
    return date_key, day_start_ist.astimezone(timezone.utc), day_end_ist.astimezone(timezone.utc), None


def _build_zero_branch_payment_summary(branch_id: int, date_key: str) -> dict:
    return {
        "currency": SUPPORTED_CURRENCY,
        "branch_id": branch_id,
        "filters": {"start_date": date_key, "end_date": date_key},
        "total_payments": 0,
        "gross_collected_amount": 0.0,
        "total_refunded_amount": 0.0,
        "net_collected_amount": 0.0,
        "late_payment_review_count": 0,
        "late_payment_unapplied_amount": 0.0,
        "counts_by_status": {s: 0 for s in PAYMENT_STATUSES},
        "counts_by_method": {m: 0 for m in PAYMENT_METHODS},
    }


@bookings_bp.route("/operations-summary", methods=["GET"])
@roles_required("owner", "branch_manager")
def get_operations_summary():
    """Return consolidated KPIs, filtered operational queues, and optional branch metrics.

    Eliminates N+1 per-branch HTTP fan-out, limit=1 booking count probes, and unfiltered
    limit=100 queue scans while strictly enforcing owner/branch_manager isolation.
    """
    current_user = get_current_user()
    limit_err = enforce_operations_read_rate_limit("operations_summary", user_id=current_user.id)
    if limit_err is not None:
        return limit_err

    raw_branch_id = request.args.get("branch_id")
    branch, b_err = resolve_authorized_branch(
        raw_branch_id,
        current_user,
        required_for_owner=False,
        allow_inactive_for_owner=True,
    )
    if b_err is not None:
        return b_err

    date_key, day_start_utc, day_end_utc, date_err = _resolve_ist_day_boundaries(
        request.args.get("date")
    )
    if date_err is not None:
        return date_err

    queue_limit, ql_err = parse_int(
        request.args.get("queue_limit"),
        "queue_limit",
        required=False,
        minimum=1,
        maximum=100,
    )
    if ql_err is not None:
        return ql_err
    queue_limit = queue_limit if queue_limit is not None else 50

    raw_include_bm = request.args.get("include_branch_metrics")
    if raw_include_bm is None or raw_include_bm.strip() == "":
        include_branch_metrics = current_user.role == "owner" and branch is None
    else:
        parsed_ibm, ibm_err = parse_bool(raw_include_bm, "include_branch_metrics")
        if ibm_err is not None:
            return ibm_err
        include_branch_metrics = bool(parsed_ibm) and current_user.role == "owner"

    scoped_branch_id = branch.id if branch is not None else None
    now_utc = utcnow()

    # 1. Single conditional-aggregate query for KPI cards and queue badge counts
    kpi_stmt = db.select(
        func.count(case((Booking.status == "checked_in", 1))).label("checked_in"),
        func.count(
            case(
                (
                    (Booking.status == "pending")
                    & (Booking.check_in_at >= day_start_utc)
                    & (Booking.check_in_at < day_end_utc),
                    1,
                )
            )
        ).label("pending_today"),
        func.count(
            case(
                (
                    (Booking.status == "confirmed")
                    & (Booking.check_in_at >= day_start_utc)
                    & (Booking.check_in_at < day_end_utc),
                    1,
                )
            )
        ).label("confirmed_today"),
        func.count(
            case(
                (
                    Booking.status.in_(("confirmed", "pending"))
                    & (Booking.check_in_at >= day_start_utc)
                    & (Booking.check_in_at < day_end_utc),
                    1,
                )
            )
        ).label("arrivals_today"),
        func.count(
            case(
                (
                    Booking.status.in_(("confirmed", "pending"))
                    & (Booking.check_in_at >= day_start_utc),
                    1,
                )
            )
        ).label("arrivals_total"),
        func.count(
            case(
                (
                    (Booking.status == "checked_in")
                    & (Booking.check_out_at < day_end_utc),
                    1,
                )
            )
        ).label("departures_total"),
        func.count(case((Booking.status == "pending", 1))).label("pending_total"),
        func.count(
            case(
                (
                    (Booking.status == "no_show")
                    | ((Booking.status == "confirmed") & (Booking.check_in_at < now_utc)),
                    1,
                )
            )
        ).label("no_show_total"),
    )
    if scoped_branch_id is not None:
        kpi_stmt = kpi_stmt.where(Booking.branch_id == scoped_branch_id)
    kpi_row = db.session.execute(kpi_stmt).one()

    kpis = {
        "checked_in": int(kpi_row.checked_in or 0),
        "pending_today": int(kpi_row.pending_today or 0),
        "confirmed_today": int(kpi_row.confirmed_today or 0),
        "arrivals_today": int(kpi_row.arrivals_today or 0),
        "departures_today": int(kpi_row.departures_total or 0),
    }
    queue_counts = {
        "arrivals": int(kpi_row.arrivals_total or 0),
        "departures": int(kpi_row.departures_total or 0),
        "pending": int(kpi_row.pending_total or 0),
        "no_show": int(kpi_row.no_show_total or 0),
    }

    # 2. Targeted bounded ID lookups per queue (accurate even when >100 bookings exist)
    def _apply_scope(stmt):
        return stmt.where(Booking.branch_id == scoped_branch_id) if scoped_branch_id is not None else stmt

    arrival_ids = list(
        db.session.execute(
            _apply_scope(
                db.select(Booking.id).where(
                    Booking.status.in_(("confirmed", "pending")),
                    Booking.check_in_at >= day_start_utc,
                )
            )
            .order_by(Booking.check_in_at.asc(), Booking.id.asc())
            .limit(queue_limit)
        )
        .scalars()
        .all()
    )
    departure_ids = list(
        db.session.execute(
            _apply_scope(
                db.select(Booking.id).where(
                    Booking.status == "checked_in",
                    Booking.check_out_at < day_end_utc,
                )
            )
            .order_by(Booking.check_out_at.asc(), Booking.id.asc())
            .limit(queue_limit)
        )
        .scalars()
        .all()
    )
    pending_ids = list(
        db.session.execute(
            _apply_scope(db.select(Booking.id).where(Booking.status == "pending"))
            .order_by(Booking.check_in_at.asc(), Booking.id.asc())
            .limit(queue_limit)
        )
        .scalars()
        .all()
    )
    no_show_ids = list(
        db.session.execute(
            _apply_scope(
                db.select(Booking.id).where(
                    or_(
                        Booking.status == "no_show",
                        (Booking.status == "confirmed") & (Booking.check_in_at < now_utc),
                    )
                )
            )
            .order_by(
                case((Booking.status == "confirmed", 0), else_=1).asc(),
                Booking.check_in_at.desc(),
                Booking.id.desc(),
            )
            .limit(queue_limit)
        )
        .scalars()
        .all()
    )

    unique_ids = list(dict.fromkeys([*arrival_ids, *departure_ids, *pending_ids, *no_show_ids]))
    serialized_by_id: dict[int, dict] = {}
    meta_by_id: dict[int, tuple[datetime | None, datetime | None, str]] = {}
    if unique_ids:
        queue_bookings = (
            db.session.execute(
                db.select(Booking)
                .options(
                    joinedload(Booking.branch),
                    joinedload(Booking.room).joinedload(Room.category),
                    joinedload(Booking.customer),
                    selectinload(Booking.payments),
                )
                .where(Booking.id.in_(unique_ids))
            )
            .scalars()
            .all()
        )
        for b in queue_bookings:
            serialized_by_id[b.id] = serialize_booking(b)
            meta_by_id[b.id] = (
                ensure_utc(b.check_in_at) if b.check_in_at is not None else None,
                ensure_utc(b.check_out_at) if b.check_out_at is not None else None,
                b.status,
            )

    def _build_queue_items(ids: list[int], kind: str) -> list[dict]:
        items: list[dict] = []
        for bid in ids:
            payload = serialized_by_id.get(bid)
            if payload is None:
                continue
            ci_utc, co_utc, b_status = meta_by_id[bid]
            is_today_arrival = (
                kind in ("arrivals", "pending")
                and ci_utc is not None
                and day_start_utc <= ci_utc < day_end_utc
            )
            is_overdue_departure = (
                kind == "departures"
                and b_status == "checked_in"
                and co_utc is not None
                and co_utc < now_utc
            )
            is_eligible_no_show = (
                kind == "no_show"
                and b_status == "confirmed"
                and ci_utc is not None
                and ci_utc < now_utc
            )
            items.append(
                {
                    "booking": payload,
                    "is_today_arrival": is_today_arrival,
                    "is_overdue_departure": is_overdue_departure,
                    "is_eligible_no_show": is_eligible_no_show,
                }
            )
        return items

    queues = {
        "arrivals": _build_queue_items(arrival_ids, "arrivals"),
        "departures": _build_queue_items(departure_ids, "departures"),
        "pending": _build_queue_items(pending_ids, "pending"),
        "no_show": _build_queue_items(no_show_ids, "no_show"),
    }

    # 3. Constant-query grouped owner branch metrics (zero per-branch HTTP loops)
    branch_metrics: dict[str, dict] = {}
    if include_branch_metrics:
        branch_ids_stmt = db.select(Branch.id).where(Branch.is_active.is_(True))
        if scoped_branch_id is not None:
            branch_ids_stmt = db.select(Branch.id).where(Branch.id == scoped_branch_id)
        target_branch_ids = list(db.session.execute(branch_ids_stmt).scalars().all())

        booking_counts_by_branch: dict[int, int] = {bid: 0 for bid in target_branch_ids}
        payment_summaries_by_branch: dict[int, dict] = {
            bid: _build_zero_branch_payment_summary(bid, date_key) for bid in target_branch_ids
        }

        if target_branch_ids:
            bk_rows = db.session.execute(
                db.select(Booking.branch_id, func.count(Booking.id).label("total_bookings"))
                .where(Booking.branch_id.in_(target_branch_ids))
                .group_by(Booking.branch_id)
            ).all()
            for row in bk_rows:
                booking_counts_by_branch[int(row.branch_id)] = int(row.total_bookings or 0)

            pay_rows = db.session.execute(
                db.select(
                    Payment.branch_id,
                    Payment.status,
                    Payment.payment_method,
                    Payment.post_cancellation,
                    Payment.requires_investigation,
                    Payment.investigation_status,
                    func.count(Payment.id).label("cnt"),
                    func.coalesce(func.sum(Payment.amount), 0).label("sum_amount"),
                    func.coalesce(func.sum(Payment.refunded_amount), 0).label("sum_refunded"),
                )
                .where(
                    Payment.branch_id.in_(target_branch_ids),
                    Payment.created_at >= day_start_utc,
                    Payment.created_at < day_end_utc,
                )
                .group_by(
                    Payment.branch_id,
                    Payment.status,
                    Payment.payment_method,
                    Payment.post_cancellation,
                    Payment.requires_investigation,
                    Payment.investigation_status,
                )
            ).all()

            for row in pay_rows:
                bid = int(row.branch_id)
                summary = payment_summaries_by_branch.get(bid)
                if summary is None:
                    continue
                cnt = int(row.cnt or 0)
                sum_amt = to_money_decimal(row.sum_amount or 0)
                sum_ref = to_money_decimal(row.sum_refunded or 0)
                if bool(row.post_cancellation):
                    if (
                        bool(row.requires_investigation)
                        and row.investigation_status == "late_payment_review"
                    ):
                        summary["late_payment_review_count"] += cnt
                        unapplied = sum_amt - sum_ref
                        if unapplied > ZERO_MONEY:
                            summary["late_payment_unapplied_amount"] = float(
                                to_money_decimal(summary["late_payment_unapplied_amount"]) + unapplied
                            )
                    continue
                if row.status in summary["counts_by_status"]:
                    summary["counts_by_status"][row.status] += cnt
                if row.payment_method in summary["counts_by_method"]:
                    summary["counts_by_method"][row.payment_method] += cnt
                if row.status in SUCCESSFUL_PAYMENT_STATUSES:
                    summary["gross_collected_amount"] = float(
                        to_money_decimal(summary["gross_collected_amount"]) + sum_amt
                    )
                    summary["total_refunded_amount"] = float(
                        to_money_decimal(summary["total_refunded_amount"]) + sum_ref
                    )

            for bid, summary in payment_summaries_by_branch.items():
                summary["total_payments"] = sum(summary["counts_by_status"].values())
                gross = to_money_decimal(summary["gross_collected_amount"])
                refunded = to_money_decimal(summary["total_refunded_amount"])
                summary["net_collected_amount"] = float(gross - refunded)
                branch_metrics[str(bid)] = {
                    "branch_id": bid,
                    "total_bookings": booking_counts_by_branch.get(bid, 0),
                    "payment_summary": summary,
                }

    resp = jsonify(
        {
            "date": date_key,
            "timezone": "Asia/Kolkata",
            "branch_id": scoped_branch_id,
            "queue_limit": queue_limit,
            "kpis": kpis,
            "queue_counts": queue_counts,
            "queues": queues,
            "branch_metrics": branch_metrics,
        }
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp, 200


@bookings_bp.route("/history", methods=["GET"])
@authenticated_required
def list_booking_history():
    """List terminal booking history (checked_out, cancelled, no_show) scoped by role."""
    current_user = get_current_user()
    limit_err = enforce_operations_read_rate_limit("booking_history", user_id=current_user.id)
    if limit_err is not None:
        return limit_err
    bookings, pagination, err = _query_bookings_for_user(
        current_user,
        allowed_statuses=HISTORY_BOOKING_STATUSES,
        enforce_statuses=HISTORY_BOOKING_STATUSES,
    )
    if err is not None:
        return err
    return (
        jsonify(
            {
                "bookings": [serialize_booking(b) for b in bookings],
                "pagination": pagination,
            }
        ),
        200,
    )


@bookings_bp.route("/<int:booking_id>", methods=["GET"])
@authenticated_required
def get_booking(booking_id: int):
    """Fetch a single booking if authorized."""
    current_user = get_current_user()
    booking, err = _load_authorized_booking(booking_id, current_user)
    if err is not None:
        return err
    return jsonify({"booking": serialize_booking(booking)}), 200


@bookings_bp.route("/<int:booking_id>", methods=["PUT"])
@authenticated_required
def update_booking(booking_id: int):
    """Update permitted booking details for pending or confirmed bookings."""
    current_user = get_current_user()
    initial_booking, err = _load_authorized_booking(booking_id, current_user)
    if err is not None:
        return err

    payload, body_err = get_json_body()
    if body_err is not None:
        db.session.rollback()
        return body_err

    target_room_id = initial_booking.room_id
    try:
        db.session.rollback()
        room, booking = lock_room_and_booking(booking_id, target_room_id)
        if booking is None:
            db.session.rollback()
            return json_error("not_found", "Booking was not found.", 404)

        if not _can_access_booking(booking, current_user):
            db.session.rollback()
            return json_error("forbidden", "You do not have access to this booking.", 403)

        if booking.status not in EDITABLE_BOOKING_STATUSES:
            db.session.rollback()
            return json_error(
                "invalid_transition",
                f"Bookings in status {booking.status!r} cannot be edited.",
                409,
            )

        if "branch_id" in payload and payload.get("branch_id") is not None:
            supplied_branch_id, b_err = parse_int(
                payload.get("branch_id"), "branch_id", required=True, minimum=1
            )
            if b_err is not None:
                db.session.rollback()
                return b_err
            if supplied_branch_id != booking.branch_id:
                db.session.rollback()
                if current_user.role == "branch_manager":
                    return json_error("forbidden", "You do not have access to this branch.", 403)
                return json_error(
                    "invalid_update",
                    "Cannot change branch_id on an existing booking.",
                    400,
                )

        if "room_id" in payload and payload.get("room_id") is not None:
            supplied_room_id, r_err = parse_int(
                payload.get("room_id"), "room_id", required=True, minimum=1
            )
            if r_err is not None:
                db.session.rollback()
                return r_err
            if supplied_room_id != booking.room_id:
                db.session.rollback()
                return json_error(
                    "invalid_update",
                    "Cannot change room_id on an existing booking.",
                    400,
                )

        if "user_id" in payload and payload.get("user_id") is not None:
            supplied_uid, u_err = parse_int(
                payload.get("user_id"), "user_id", required=True, minimum=1
            )
            if u_err is not None:
                db.session.rollback()
                return u_err
            if supplied_uid != booking.user_id:
                db.session.rollback()
                return json_error(
                    "invalid_update",
                    "Cannot reassign an existing booking to another user.",
                    400,
                )

        if "status" in payload and payload.get("status") != booking.status:
            db.session.rollback()
            return json_error(
                "invalid_update",
                "Use the dedicated lifecycle endpoints to change booking status.",
                400,
            )

        if "booking_source" in payload and payload.get("booking_source") != booking.booking_source:
            db.session.rollback()
            return json_error(
                "invalid_update",
                "Cannot change booking_source on an existing booking.",
                400,
            )

        prohibited_fields = [f for f in PROHIBITED_BOOKING_UPDATE_FIELDS if f in payload]
        if prohibited_fields:
            db.session.rollback()
            return json_error(
                "operation_not_supported",
                "Changing booking stay option, check-in/check-out times, or stay duration is not supported. Staff must handle stay modifications offline at the branch.",
                400,
            )

        current_check_in = booking.check_in_at
        if current_check_in.tzinfo is None:
            current_check_in = current_check_in.replace(tzinfo=timezone.utc)
        current_check_out = booking.check_out_at
        if current_check_out.tzinfo is None:
            current_check_out = current_check_out.replace(tzinfo=timezone.utc)

        if room is None or room.category is None:
            db.session.rollback()
            return json_error("room_not_found", "Associated room or category was not found.", 404)

        guest_count_changed = False
        target_guest_count = booking.guest_count
        if "guest_count" in payload:
            guest_count, gc_err = parse_int(
                payload.get("guest_count"),
                "guest_count",
                required=True,
                minimum=1,
            )
            if gc_err is not None:
                db.session.rollback()
                return gc_err
            target_guest_count = guest_count
            guest_count_changed = target_guest_count != booking.guest_count

        if "special_requests" in payload:
            special_requests, sr_err = _validate_special_requests(payload.get("special_requests"))
            if sr_err is not None:
                db.session.rollback()
                return sr_err
            booking.special_requests = special_requests

        if guest_count_changed:
            pricing_result, pricing_err = resolve_room_booking_pricing(
                booking.booking_type,
                current_check_in,
                current_check_out,
                room,
                guest_count=target_guest_count,
            )
            if pricing_err is not None:
                db.session.rollback()
                return pricing_err

            existing_payments = lock_booking_payments_for_update(booking.id)
            _, collected_amount, _, _ = compute_booking_balance(booking, existing_payments)
            if pricing_result.total_amount < collected_amount:
                db.session.rollback()
                return json_error(
                    "total_below_paid_amount",
                    (
                        f"Revised booking total ({pricing_result.total_amount:.2f}) cannot be less than "
                        f"net collected payments ({collected_amount:.2f})."
                    ),
                    409,
                )

            booking.guest_count = target_guest_count
            booking.duration_units = pricing_result.duration_units
            booking.unit_rate = pricing_result.unit_rate
            booking.total_amount = pricing_result.total_amount
            booking.pricing_rule_id = pricing_result.pricing_rule_id
            booking.pricing_mode = pricing_result.pricing_mode
            booking.base_package_price = pricing_result.base_package_price
            booking.extra_person_count = pricing_result.extra_person_count
            booking.extra_person_fee_total = pricing_result.extra_person_fee_total
            booking.pricing_snapshot = pricing_result.pricing_snapshot
        elif "guest_count" in payload:
            effective_max_occ = room.effective_max_occupancy
            if effective_max_occ is not None and target_guest_count > effective_max_occ:
                db.session.rollback()
                return json_error(
                    "validation_error",
                    f"guest_count cannot exceed room max_occupancy ({effective_max_occ}).",
                    400,
                )

        db.session.commit()
    except ValueError:
        db.session.rollback()
        current_app.logger.warning("Validation error updating booking %s", booking_id)
        return json_error("validation_error", "Provided booking details are invalid.", 400)
    except IntegrityError:
        db.session.rollback()
        return json_error("conflict", "Could not update booking due to a conflict.", 409)
    except SQLAlchemyError:
        return _database_error_response("update_booking")

    return (
        jsonify(
            {
                "message": "Booking updated successfully.",
                "booking": serialize_booking(booking),
            }
        ),
        200,
    )


@bookings_bp.route("/<int:booking_id>/confirm", methods=["PATCH"])
@roles_required("owner", "branch_manager")
def confirm_booking(booking_id: int):
    """Confirm a pending booking after locking Room -> Booking and rechecking availability."""
    current_user = get_current_user()
    initial_booking = db.session.get(Booking, booking_id)
    if initial_booking is None:
        return json_error("not_found", "Booking was not found.", 404)

    if not authorize_branch_access(initial_booking.branch_id, current_user):
        return json_error("forbidden", "You do not have access to this branch.", 403)

    target_room_id = initial_booking.room_id
    try:
        db.session.rollback()
        room, booking, lock_err = _lock_current_room_and_booking(booking_id, target_room_id)
        if lock_err is not None:
            return lock_err

        if not authorize_branch_access(booking.branch_id, current_user):
            db.session.rollback()
            return json_error("forbidden", "You do not have access to this branch.", 403)

        if booking.status != "pending":
            db.session.rollback()
            return json_error(
                "invalid_transition",
                f"Cannot confirm booking in status {booking.status!r}.",
                409,
            )

        if booking.booking_source == "online" and booking.guest_name is not None:
            payments = lock_booking_payments_for_update(booking.id)
            booking_total, paid_amount, _, outstanding_balance = compute_booking_balance(
                booking, payments
            )
            if (
                booking_total <= ZERO_MONEY
                or paid_amount <= ZERO_MONEY
                or outstanding_balance > ZERO_MONEY
            ):
                db.session.rollback()
                return json_error(
                    "payment_required_before_confirmation",
                    "Online bookings require verified full online payment before confirmation.",
                    409,
                )

        available, avail_err = is_room_available(
            room,
            booking.check_in_at,
            booking.check_out_at,
            exclude_booking_id=booking.id,
            lock_rows=False,
        )
        if not available:
            db.session.rollback()
            return avail_err

        booking.status = "confirmed"
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return json_error("booking_conflict", "Could not confirm booking due to a conflict.", 409)
    except SQLAlchemyError:
        return _database_error_response("confirm_booking")

    refreshed, _ = _load_authorized_booking(booking.id, current_user)
    return (
        jsonify(
            {
                "message": "Booking confirmed successfully.",
                "booking": serialize_booking(refreshed),
            }
        ),
        200,
    )


@bookings_bp.route("/<int:booking_id>/check-in", methods=["PATCH"])
@roles_required("owner", "branch_manager")
def check_in_booking(booking_id: int):
    """Check in a confirmed booking and synchronize room status to occupied."""
    current_user = get_current_user()
    initial_booking = db.session.get(Booking, booking_id)
    if initial_booking is None:
        return json_error("not_found", "Booking was not found.", 404)

    if not authorize_branch_access(initial_booking.branch_id, current_user):
        return json_error("forbidden", "You do not have access to this branch.", 403)

    target_room_id = initial_booking.room_id
    try:
        db.session.rollback()
        room, booking, lock_err = _lock_current_room_and_booking(booking_id, target_room_id)
        if lock_err is not None:
            return lock_err

        if not authorize_branch_access(booking.branch_id, current_user):
            db.session.rollback()
            return json_error("forbidden", "You do not have access to this branch.", 403)

        if booking.status != "confirmed":
            db.session.rollback()
            return json_error(
                "invalid_transition",
                f"Cannot check in booking in status {booking.status!r}.",
                409,
            )

        bookable_err = validate_room_and_category_bookable(room)
        if bookable_err is not None:
            db.session.rollback()
            return bookable_err

        if room.status != "available":
            db.session.rollback()
            return json_error(
                "room_unavailable",
                f"Room cannot be checked in while status is {room.status!r}.",
                409,
            )

        buf = get_branch_cleaning_buffer_delta(branch_id=room.branch_id, branch=room.branch)
        if buf > timedelta(0):
            turnaround_until = get_room_active_turnaround_until(room.id, buffer_delta=buf)
            if turnaround_until is not None:
                db.session.rollback()
                buf_mins = int(buf.total_seconds() // 60)
                return json_error(
                    "turnaround_active",
                    (
                        f"Room cannot be checked in while the {buf_mins}-minute cleaning turnaround "
                        f"is active until {_format_ist_timestamp_label(turnaround_until)}."
                    ),
                    409,
                )

        other_checked_in = (
            db.session.execute(
                db.select(Booking.id)
                .where(
                    Booking.room_id == room.id,
                    Booking.status == "checked_in",
                    Booking.id != booking.id,
                )
                .limit(1)
            ).scalar_one_or_none()
            is not None
        )
        if other_checked_in:
            db.session.rollback()
            return json_error(
                "booking_conflict",
                "Room already has an active checked-in booking.",
                409,
            )

        booking.status = "checked_in"
        booking.actual_check_in_at = utcnow()
        room.status = "occupied"
        notify_booking_checked_in(booking, room)

        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return json_error("booking_conflict", "Could not check in booking due to a conflict.", 409)
    except SQLAlchemyError:
        return _database_error_response("check_in_booking")

    refreshed, _ = _load_authorized_booking(booking.id, current_user)
    return (
        jsonify(
            {
                "message": "Guest checked in successfully.",
                "booking": serialize_booking(refreshed),
            }
        ),
        200,
    )


@bookings_bp.route("/<int:booking_id>/check-out", methods=["PATCH"])
@roles_required("owner", "branch_manager")
def check_out_booking(booking_id: int):
    """Check out a checked_in booking and transition its room status to cleaning."""
    current_user = get_current_user()
    initial_booking = db.session.get(Booking, booking_id)
    if initial_booking is None:
        return json_error("not_found", "Booking was not found.", 404)

    if not authorize_branch_access(initial_booking.branch_id, current_user):
        return json_error("forbidden", "You do not have access to this branch.", 403)

    target_room_id = initial_booking.room_id
    try:
        db.session.rollback()
        room, booking, lock_err = _lock_current_room_and_booking(booking_id, target_room_id)
        if lock_err is not None:
            return lock_err

        if not authorize_branch_access(booking.branch_id, current_user):
            db.session.rollback()
            return json_error("forbidden", "You do not have access to this branch.", 403)

        if booking.status != "checked_in":
            db.session.rollback()
            return json_error(
                "invalid_transition",
                f"Cannot check out booking in status {booking.status!r}.",
                409,
            )

        booking.status = "checked_out"
        booking.actual_check_out_at = utcnow()
        if room is not None:
            room.status = "cleaning"
        notify_booking_checked_out(booking, room)

        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return json_error("booking_conflict", "Could not check out booking due to a conflict.", 409)
    except SQLAlchemyError:
        return _database_error_response("check_out_booking")

    refreshed, _ = _load_authorized_booking(booking.id, current_user)
    return (
        jsonify(
            {
                "message": "Guest checked out successfully.",
                "booking": serialize_booking(refreshed),
            }
        ),
        200,
    )


@bookings_bp.route("/<int:booking_id>/extend", methods=["PATCH"])
@roles_required("owner", "branch_manager")
def extend_booking(booking_id: int):
    """Extend a confirmed or checked-in booking on the same physical room with conflict & turnaround checks."""
    current_user = get_current_user()
    initial_booking = db.session.get(Booking, booking_id)
    if initial_booking is None:
        return json_error("not_found", "Booking was not found.", 404)

    if not authorize_branch_access(initial_booking.branch_id, current_user):
        return json_error("forbidden", "You do not have access to this branch.", 403)

    payload, body_err = get_json_body()
    if body_err is not None:
        db.session.rollback()
        return body_err

    has_extend_hours = "extend_hours" in payload and payload.get("extend_hours") is not None
    has_extend_days = "extend_days" in payload and payload.get("extend_days") is not None
    has_new_co = (
        ("new_check_out_at" in payload and payload.get("new_check_out_at") is not None)
        or ("check_out_at" in payload and payload.get("check_out_at") is not None)
    )
    if sum((has_extend_hours, has_extend_days, has_new_co)) != 1:
        db.session.rollback()
        return json_error(
            "validation_error",
            "Provide exactly one of extend_hours, extend_days, or new_check_out_at.",
            400,
        )

    parsed_reason: str | None = None
    if "reason" in payload and payload.get("reason") is not None:
        raw_reason = payload.get("reason")
        if not isinstance(raw_reason, str):
            db.session.rollback()
            return json_error("validation_error", "reason must be a string.", 400)
        cleaned_reason = raw_reason.strip()
        if len(cleaned_reason) > 500:
            db.session.rollback()
            return json_error("validation_error", "reason cannot exceed 500 characters.", 400)
        parsed_reason = cleaned_reason or None

    parsed_extend_hours: int | None = None
    if has_extend_hours:
        parsed_extend_hours, h_err = parse_int(
            payload.get("extend_hours"),
            "extend_hours",
            required=True,
            minimum=1,
        )
        if h_err is not None:
            db.session.rollback()
            return h_err

    parsed_extend_days: int | None = None
    if has_extend_days:
        parsed_extend_days, d_err = parse_int(
            payload.get("extend_days"),
            "extend_days",
            required=True,
            minimum=1,
        )
        if d_err is not None:
            db.session.rollback()
            return d_err

    parsed_new_co: datetime | None = None
    if has_new_co:
        raw_co = (
            payload.get("new_check_out_at")
            if "new_check_out_at" in payload and payload.get("new_check_out_at") is not None
            else payload.get("check_out_at")
        )
        parsed_new_co, co_err = parse_utc_datetime(raw_co, "new_check_out_at")
        if co_err is not None:
            db.session.rollback()
            return co_err

    target_room_id = initial_booking.room_id
    try:
        db.session.rollback()
        room, booking, lock_err = _lock_current_room_and_booking(booking_id, target_room_id)
        if lock_err is not None:
            return lock_err

        if not authorize_branch_access(booking.branch_id, current_user):
            db.session.rollback()
            return json_error("forbidden", "You do not have access to this branch.", 403)

        if booking.status not in ("confirmed", "checked_in"):
            db.session.rollback()
            return json_error(
                "invalid_transition",
                f"Only confirmed or checked-in bookings can be extended (current status: {booking.status!r}).",
                409,
            )

        if room is None or room.category is None:
            db.session.rollback()
            return json_error("room_not_found", "Associated room or category was not found.", 404)

        bookable_err = validate_room_and_category_bookable(room)
        if bookable_err is not None:
            db.session.rollback()
            return bookable_err

        current_check_in = ensure_utc(booking.check_in_at)
        current_check_out = ensure_utc(booking.check_out_at)

        if parsed_extend_days is not None:
            target_check_out = current_check_out + timedelta(days=parsed_extend_days)
        elif parsed_extend_hours is not None:
            if booking.booking_type == "full_day" and parsed_extend_hours % 24 != 0:
                db.session.rollback()
                return json_error(
                    "validation_error",
                    "Full-day bookings must be extended in whole 24-hour day increments.",
                    400,
                )
            target_check_out = current_check_out + timedelta(hours=parsed_extend_hours)
        else:
            target_check_out = parsed_new_co

        if target_check_out <= current_check_out:
            db.session.rollback()
            return json_error(
                "validation_error",
                "Extended check-out time must be strictly after the current check-out time.",
                400,
            )

        ext_delta = target_check_out - current_check_out
        if booking.booking_type == "full_day" and ext_delta % timedelta(days=1) != timedelta(0):
            db.session.rollback()
            return json_error(
                "validation_error",
                "Full-day bookings must be extended in whole 24-hour day increments.",
                400,
            )
        if booking.booking_type == "hourly" and ext_delta % timedelta(hours=1) != timedelta(0):
            db.session.rollback()
            return json_error(
                "validation_error",
                "Hourly bookings must be extended in whole-hour increments.",
                400,
            )

        if has_overlapping_blocking_booking(
            room.id,
            current_check_in,
            target_check_out,
            exclude_booking_id=booking.id,
            branch=room.branch,
        ):
            db.session.rollback()
            buf = get_branch_cleaning_buffer_delta(branch_id=room.branch_id, branch=room.branch)
            buf_mins = int(buf.total_seconds() // 60)
            if buf > timedelta(0) and not has_overlapping_blocking_booking(
                room.id,
                current_check_in,
                target_check_out,
                exclude_booking_id=booking.id,
                buffer_minutes=0,
            ):
                return json_error(
                    "booking_conflict",
                    (
                        f"Cannot extend stay on Room {room.room_number}: extension leaves less than "
                        f"the required {buf_mins}-minute cleaning turnaround buffer before the next reservation."
                    ),
                    409,
                )
            return json_error(
                "booking_conflict",
                f"Cannot extend stay on Room {room.room_number}: another reservation overlaps the extended dates/times.",
                409,
            )

        pricing_result, pricing_err = resolve_booking_extension_pricing(
            booking,
            room,
            target_check_out,
        )
        if pricing_err is not None or pricing_result is None:
            db.session.rollback()
            return pricing_err

        existing_payments = lock_booking_payments_for_update(booking.id)
        previous_total = to_money_decimal(booking.total_amount)
        _, collected_amount, _, _ = compute_booking_balance(booking, existing_payments)
        if pricing_result.total_amount < collected_amount:
            db.session.rollback()
            return json_error(
                "total_below_paid_amount",
                (
                    f"Extended booking total ({pricing_result.total_amount:.2f}) cannot be less than "
                    f"net collected payments ({collected_amount:.2f})."
                ),
                409,
            )

        previous_duration_units = booking.duration_units
        previous_check_out_iso = _format_dt(current_check_out)

        booking.check_out_at = target_check_out
        booking.duration_units = pricing_result.duration_units
        booking.unit_rate = pricing_result.unit_rate
        booking.total_amount = pricing_result.total_amount
        booking.pricing_rule_id = pricing_result.pricing_rule_id
        booking.pricing_mode = pricing_result.pricing_mode
        booking.base_package_price = pricing_result.base_package_price
        booking.extra_person_count = pricing_result.extra_person_count
        booking.extra_person_fee_total = pricing_result.extra_person_fee_total
        booking.pricing_snapshot = pricing_result.pricing_snapshot

        record_admin_audit(
            actor_user_id=current_user.id,
            action_type="booking_extended",
            target_type="booking",
            target_id=booking.id,
            branch_id=booking.branch_id,
            reason=parsed_reason or "Staff same-room stay extension",
            summary=(
                f"Extended booking {booking.booking_reference} on Room {room.room_number}: "
                f"{previous_duration_units} -> {booking.duration_units} "
                f"({'day' if booking.booking_type == 'full_day' else 'hr'}(s))"
            ),
            details={
                "branch_id": booking.branch_id,
                "category_id": room.category_id,
                "room_id": room.id,
                "room_number": room.room_number,
                "booking_reference": booking.booking_reference,
                "previous_value": previous_check_out_iso,
                "new_value": _format_dt(target_check_out),
                "previous_check_out_at": previous_check_out_iso,
                "new_check_out_at": _format_dt(target_check_out),
                "previous_duration_units": previous_duration_units,
                "new_duration_units": booking.duration_units,
                "previous_total_amount": float(previous_total),
                "new_total_amount": float(booking.total_amount),
                "preserved_paid_amount": float(collected_amount),
            },
        )

        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return json_error("booking_conflict", "Could not extend booking due to a conflict.", 409)
    except ValueError:
        db.session.rollback()
        current_app.logger.warning("Validation error extending booking %s", booking_id)
        return json_error("validation_error", "Provided extension details are invalid.", 400)
    except SQLAlchemyError:
        return _database_error_response("extend_booking")

    refreshed, _ = _load_authorized_booking(booking.id, current_user)
    return (
        jsonify(
            {
                "message": "Stay extended successfully on the same room.",
                "booking": serialize_booking(refreshed),
            }
        ),
        200,
    )


@bookings_bp.route("/<int:booking_id>/cancel", methods=["PATCH"])
@authenticated_required
def cancel_booking(booking_id: int):
    """Cancel a pending or confirmed booking with an optional cancellation_reason."""
    current_user = get_current_user()
    initial_booking, err = _load_authorized_booking(booking_id, current_user)
    if err is not None:
        return err

    reason = None
    if request.data and request.data.strip():
        payload, body_err = get_json_body()
        if body_err is not None:
            db.session.rollback()
            return body_err
        raw_reason = payload.get("cancellation_reason")
        if raw_reason is not None and not isinstance(raw_reason, str):
            db.session.rollback()
            return json_error("validation_error", "cancellation_reason must be a string.", 400)
        reason = raw_reason.strip() if isinstance(raw_reason, str) and raw_reason.strip() else None

    actor_initiator = (
        "owner"
        if current_user.role == "owner"
        else "manager"
        if current_user.role == "branch_manager"
        else "customer"
    )
    actor_source = (
        "owner_dashboard"
        if current_user.role == "owner"
        else "manager_dashboard"
        if current_user.role == "branch_manager"
        else "customer_portal"
    )

    booking, cancel_err = execute_locked_booking_cancellation(
        booking_id=booking_id,
        room_id=initial_booking.room_id,
        cancellation_reason=reason,
        cancelled_by_user_id=current_user.id,
        cancellation_initiator=actor_initiator,
        cancellation_source=actor_source,
        authorize_fn=lambda b: _can_access_booking(b, current_user),
        block_if_paid=False,
    )
    if cancel_err is not None:
        return cancel_err

    refreshed_booking, _ = _load_authorized_booking(booking.id, current_user)
    return (
        jsonify(
            {
                "message": "Booking cancelled successfully.",
                "booking": serialize_booking(refreshed_booking or booking),
            }
        ),
        200,
    )


@bookings_bp.route("/<int:booking_id>/no-show", methods=["PATCH"])
@roles_required("owner", "branch_manager")
def mark_booking_no_show(booking_id: int):
    """Mark a confirmed booking as no_show, enforce cutoff when requested, and record audit trail."""
    current_user = get_current_user()
    initial_booking = db.session.get(Booking, booking_id)
    if initial_booking is None:
        return json_error("not_found", "Booking was not found.", 404)

    if not authorize_branch_access(initial_booking.branch_id, current_user):
        return json_error("forbidden", "You do not have access to this branch.", 403)

    reason_text: str | None = None
    enforce_cutoff_flag: bool | None = None
    if request.data and request.data.strip():
        payload, body_err = get_json_body()
        if body_err is not None:
            db.session.rollback()
            return body_err
        raw_reason = payload.get("no_show_reason") if "no_show_reason" in payload else payload.get("reason")
        if raw_reason is not None:
            if not isinstance(raw_reason, str) or not raw_reason.strip():
                db.session.rollback()
                return json_error(
                    "validation_error",
                    "no_show_reason must be a non-empty string when provided.",
                    400,
                )
            if len(raw_reason.strip()) > 500:
                db.session.rollback()
                return json_error(
                    "validation_error",
                    "no_show_reason cannot exceed 500 characters.",
                    400,
                )
            reason_text = raw_reason.strip()
        if "enforce_cutoff" in payload:
            raw_enforce = payload.get("enforce_cutoff")
            if not isinstance(raw_enforce, bool):
                db.session.rollback()
                return json_error("validation_error", "enforce_cutoff must be a boolean.", 400)
            enforce_cutoff_flag = raw_enforce

    should_enforce_cutoff = (
        enforce_cutoff_flag
        if enforce_cutoff_flag is not None
        else not bool(current_app.config.get("TESTING", False))
    )

    actor_initiator = "owner" if current_user.role == "owner" else "manager"
    actor_source = "owner_dashboard" if current_user.role == "owner" else "manager_dashboard"

    target_room_id = initial_booking.room_id
    try:
        db.session.rollback()
        room, booking, lock_err = _lock_current_room_and_booking(booking_id, target_room_id)
        if lock_err is not None:
            return lock_err

        if not authorize_branch_access(booking.branch_id, current_user):
            db.session.rollback()
            return json_error("forbidden", "You do not have access to this branch.", 403)

        if booking.status != "confirmed":
            db.session.rollback()
            return json_error(
                "invalid_transition",
                f"Cannot mark booking as no_show from status {booking.status!r}.",
                409,
            )

        now_utc = utcnow()
        check_in_utc = booking.check_in_at
        if check_in_utc is not None:
            if check_in_utc.tzinfo is None:
                check_in_utc = check_in_utc.replace(tzinfo=timezone.utc)
            if should_enforce_cutoff and now_utc < check_in_utc:
                db.session.rollback()
                return json_error(
                    "no_show_cutoff_not_reached",
                    "Cannot mark a booking as no-show before its scheduled check-in time has passed.",
                    409,
                )

        effective_reason = reason_text or "Guest did not arrive for scheduled check-in."
        booking.status = "no_show"
        booking.no_show_reason = effective_reason
        booking.no_show_marked_by = current_user.id
        booking.no_show_marked_at = now_utc
        booking.no_show_initiator = actor_initiator
        booking.no_show_source = actor_source

        payments_list = lock_booking_payments_for_update(booking.id)
        _, paid_amount, _, _ = compute_booking_balance(booking, payments_list)
        if paid_amount > ZERO_MONEY:
            notify_partially_paid_no_show_review(booking, paid_amount=paid_amount)

        record_admin_audit(
            actor_user_id=current_user.id,
            action_type="booking_marked_no_show",
            target_type="booking",
            target_id=booking.booking_reference,
            branch_id=booking.branch_id,
            reason=effective_reason,
            summary=f"Marked booking {booking.booking_reference} as no-show.",
            details={
                "booking_id": booking.id,
                "booking_reference": booking.booking_reference,
                "paid_amount": float(paid_amount),
                "source": actor_source,
            },
        )
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return json_error("conflict", "Could not update booking due to a conflict.", 409)
    except SQLAlchemyError:
        return _database_error_response("mark_booking_no_show")

    refreshed, _ = _load_authorized_booking(booking.id, current_user)
    return (
        jsonify(
            {
                "message": "Booking marked as no_show.",
                "booking": serialize_booking(refreshed),
            }
        ),
        200,
    )
