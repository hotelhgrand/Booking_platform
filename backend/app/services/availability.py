from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import contains_eager, joinedload, load_only, selectinload

from app.auth.decorators import _error_response as json_error
from app.extensions import db
from app.models import (
    BOOKING_SOURCES,
    BOOKING_TYPES,
    Booking,
    Branch,
    Payment,
    Room,
    RoomCategory,
)
from app.models.base import ensure_utc, utcnow
from app.services.pricing_service import (
    ResolvedBookingPricing,
    compute_package_quote,
    find_matching_pricing_rule,
    has_active_package_rules_for_option,
    list_public_pricing_packages_for_option,
    list_public_weekday_offers_for_option,
    prefetch_branch_pricing_rules,
)

MAX_CURRENCY_AMOUNT = Decimal("99999999.99")
ZERO_MONEY = Decimal("0.00")
CENT = Decimal("0.01")
SUPPORTED_CURRENCY = "INR"
SUCCESSFUL_PAYMENT_STATUSES = ("completed", "partially_refunded", "refunded")
BLOCKING_BOOKING_STATUSES = ("confirmed", "checked_in")
UNBOOKABLE_ROOM_STATUSES = ("cleaning", "maintenance", "out_of_service")
MAX_CLEANING_BUFFER_MINUTES = 1440
PROPERTY_TIMEZONE = timezone(timedelta(hours=5, minutes=30))


def sanitize_public_category_description(raw_description: str | None) -> str | None:
    """Strip stale development placeholder text from public category descriptions."""
    if not isinstance(raw_description, str):
        return None
    cleaned = raw_description.strip()
    if not cleaned:
        return None
    lowered = cleaned.lower()
    if (
        lowered.startswith("temporary development room category")
        or "pricing not configured" in lowered
    ):
        return None
    return cleaned


def parse_utc_datetime(value, field_name: str) -> tuple[datetime | None, tuple | None]:
    """Parse an ISO-8601 timestamp requiring explicit timezone info and normalize to UTC."""
    if not isinstance(value, str) or not value.strip():
        return None, json_error("validation_error", f"{field_name} is required.", 400)

    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None, json_error(
            "validation_error",
            f"{field_name} must be a valid ISO-8601 datetime with timezone.",
            400,
        )

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None, json_error(
            "validation_error",
            f"{field_name} must include a timezone offset (e.g. 'Z' or '+05:30').",
            400,
        )

    return parsed.astimezone(timezone.utc), None


def validate_booking_type(value) -> tuple[str | None, tuple | None]:
    """Validate booking_type against allowed values ('hourly', 'full_day')."""
    if not isinstance(value, str) or value.strip() not in BOOKING_TYPES:
        return None, json_error(
            "validation_error",
            f"booking_type must be one of: {', '.join(BOOKING_TYPES)}.",
            400,
        )
    return value.strip(), None


def validate_booking_source(value) -> tuple[str | None, tuple | None]:
    """Validate booking_source against allowed values ('online', 'offline', 'walk_in')."""
    if not isinstance(value, str) or value.strip() not in BOOKING_SOURCES:
        return None, json_error(
            "validation_error",
            f"booking_source must be one of: {', '.join(BOOKING_SOURCES)}.",
            400,
        )
    return value.strip(), None


def to_money_decimal(value) -> Decimal:
    """Convert a numeric column or scalar to a 2-decimal-place Decimal."""
    if value is None:
        return ZERO_MONEY
    if isinstance(value, Decimal):
        return value.quantize(CENT)
    return Decimal(str(value)).quantize(CENT)


def lock_booking_payments_for_update(booking_id: int) -> list[Payment]:
    """Lock all Payment rows for a booking after locking the Booking row."""
    return (
        db.session.execute(
            db.select(Payment)
            .where(Payment.booking_id == booking_id)
            .order_by(Payment.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        .scalars()
        .all()
    )


def compute_booking_balance(
    booking: Booking, payments: list[Payment]
) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """Return (booking_total, paid_amount, refunded_amount, outstanding_balance) in Decimal.

    Only completed, partially_refunded, and refunded payments count as successful.
    Net paid amount per successful payment is (amount - refunded_amount).
    Pending and failed payments do not reduce the outstanding balance.
    """
    booking_total = to_money_decimal(booking.total_amount)
    paid_amount = ZERO_MONEY
    refunded_amount = ZERO_MONEY

    for payment in payments:
        if getattr(payment, "post_cancellation", False):
            continue
        if payment.status in SUCCESSFUL_PAYMENT_STATUSES:
            p_amount = to_money_decimal(payment.amount)
            p_refunded = to_money_decimal(payment.refunded_amount)
            paid_amount = (paid_amount + (p_amount - p_refunded)).quantize(CENT)
            refunded_amount = (refunded_amount + p_refunded).quantize(CENT)

    outstanding_balance = (booking_total - paid_amount).quantize(CENT)
    if outstanding_balance < ZERO_MONEY:
        outstanding_balance = ZERO_MONEY
    return booking_total, paid_amount, refunded_amount, outstanding_balance


def compute_duration_and_pricing(
    booking_type: str,
    check_in_at: datetime,
    check_out_at: datetime,
    room: Room,
    *,
    unit_rate_override: Decimal | None = None,
) -> tuple[int | None, Decimal | None, Decimal | None, tuple | None]:
    """Validate check-in/out window, duration increments, and compute Decimal pricing."""
    if check_out_at <= check_in_at:
        return (
            None,
            None,
            None,
            json_error(
                "validation_error",
                "check_out_at must be strictly after check_in_at.",
                400,
            ),
        )

    delta = check_out_at - check_in_at
    min_hours = room.effective_min_booking_hours or 1

    if booking_type == "hourly":
        if delta % timedelta(hours=1) != timedelta(0):
            return (
                None,
                None,
                None,
                json_error(
                    "validation_error",
                    "Hourly bookings must have whole-hour durations.",
                    400,
                ),
            )
        duration_units = delta // timedelta(hours=1)
        if duration_units < 1 or duration_units < min_hours:
            return (
                None,
                None,
                None,
                json_error(
                    "validation_error",
                    f"Hourly booking duration must be at least {min_hours} hour(s).",
                    400,
                ),
            )
        unit_rate = room.effective_hourly_rate
    else:
        if delta % timedelta(days=1) != timedelta(0):
            return (
                None,
                None,
                None,
                json_error(
                    "validation_error",
                    "Full-day bookings must have durations in whole 24-hour days.",
                    400,
                ),
            )
        duration_units = delta // timedelta(days=1)
        if duration_units < 1:
            return (
                None,
                None,
                None,
                json_error(
                    "validation_error",
                    "Full-day booking duration must be at least 1 day.",
                    400,
                ),
            )
        unit_rate = room.effective_full_day_rate

    if unit_rate_override is not None:
        unit_rate = to_money_decimal(unit_rate_override)

    if unit_rate is None:
        return (
            None,
            None,
            None,
            json_error(
                "pricing_not_configured",
                f"{booking_type.replace('_', '-').title()} pricing is not configured for this room or category.",
                400,
            ),
        )

    unit_rate = to_money_decimal(unit_rate)
    total_amount = (unit_rate * Decimal(duration_units)).quantize(CENT)
    if unit_rate <= ZERO_MONEY or total_amount <= ZERO_MONEY:
        return (
            None,
            None,
            None,
            json_error(
                "pricing_not_configured",
                f"{booking_type.replace('_', '-').title()} pricing is not configured for this room or category.",
                400,
            ),
        )
    if total_amount > MAX_CURRENCY_AMOUNT:
        return (
            None,
            None,
            None,
            json_error(
                "validation_error",
                f"total_amount must not exceed {MAX_CURRENCY_AMOUNT}.",
                400,
            ),
        )
    return duration_units, unit_rate, total_amount, None


def resolve_room_booking_pricing(
    booking_type: str,
    check_in_at: datetime,
    check_out_at: datetime,
    room: Room,
    *,
    guest_count: int = 1,
    computed_at: datetime | None = None,
    prefetched_pricing_rules=None,
) -> tuple[ResolvedBookingPricing | None, tuple | None]:
    """Resolve authoritative booking pricing from branch package rules or room fallback rates."""
    if check_out_at <= check_in_at:
        return None, json_error(
            "validation_error",
            "check_out_at must be strictly after check_in_at.",
            400,
        )

    delta = check_out_at - check_in_at
    if booking_type == "hourly":
        if delta % timedelta(hours=1) != timedelta(0):
            return None, json_error(
                "validation_error",
                "Hourly bookings must have whole-hour durations.",
                400,
            )
        duration_units = delta // timedelta(hours=1)
        if duration_units < 1:
            return None, json_error(
                "validation_error",
                "Hourly booking duration must be at least 1 hour.",
                400,
            )
        duration_hours = duration_units
    else:
        if delta % timedelta(days=1) != timedelta(0):
            return None, json_error(
                "validation_error",
                "Full-day bookings must have durations in whole 24-hour days.",
                400,
            )
        duration_units = delta // timedelta(days=1)
        if duration_units < 1:
            return None, json_error(
                "validation_error",
                "Full-day booking duration must be at least 1 day.",
                400,
            )
        duration_hours = duration_units * 24

    if has_active_package_rules_for_option(
        branch_id=room.branch_id,
        category_id=room.category_id,
        is_ac=bool(room.is_ac),
        prefetched_rules=prefetched_pricing_rules,
    ):
        matched_rule = find_matching_pricing_rule(
            branch_id=room.branch_id,
            category_id=room.category_id,
            is_ac=bool(room.is_ac),
            duration_hours=duration_hours,
            check_in_at=check_in_at,
            prefetched_rules=prefetched_pricing_rules,
        )
        if matched_rule is None:
            return None, json_error(
                "pricing_not_configured",
                f"No active pricing package is configured for a {duration_hours}-hour stay on this room option.",
                400,
            )
        standard_price = None
        if matched_rule.weekday is not None:
            std_pkgs = list_public_pricing_packages_for_option(
                branch_id=room.branch_id,
                category_id=room.category_id,
                is_ac=bool(room.is_ac),
                check_in_at=None,
                guest_count=1,
                prefetched_rules=prefetched_pricing_rules,
            )
            for item in std_pkgs:
                if item["duration_hours"] == duration_hours:
                    standard_price = to_money_decimal(item["standard_package_price"])
                    break
        return compute_package_quote(
            rule=matched_rule,
            duration_units=duration_units,
            guest_count=guest_count,
            room_or_category_max_occ=room.effective_max_occupancy,
            standard_package_price=standard_price,
            computed_at=computed_at,
        )

    duration_units, unit_rate, total_amount, pricing_err = compute_duration_and_pricing(
        booking_type,
        check_in_at,
        check_out_at,
        room,
    )
    if pricing_err is not None:
        return None, pricing_err

    if (
        unit_rate is None
        or total_amount is None
        or to_money_decimal(unit_rate) <= ZERO_MONEY
        or to_money_decimal(total_amount) <= ZERO_MONEY
    ):
        return None, json_error(
            "pricing_not_configured",
            f"{booking_type.replace('_', '-').title()} pricing is not configured for this room or category.",
            400,
        )

    effective_max_occ = room.effective_max_occupancy
    if effective_max_occ is not None and guest_count > effective_max_occ:
        return None, json_error(
            "validation_error",
            f"guest_count cannot exceed room max_occupancy ({effective_max_occ}).",
            400,
        )

    return (
        ResolvedBookingPricing(
            pricing_mode=booking_type,
            duration_units=duration_units,
            unit_rate=to_money_decimal(unit_rate),
            total_amount=to_money_decimal(total_amount),
            pricing_rule_id=None,
            base_package_price=None,
            extra_person_count=0,
            extra_person_fee_total=ZERO_MONEY,
            effective_max_occupancy=effective_max_occ,
            pricing_snapshot={
                "pricing_mode": booking_type,
                "duration_units": duration_units,
                "unit_rate": float(unit_rate),
                "total_amount": float(total_amount),
                "included_occupancy": effective_max_occ,
                "max_occupancy": effective_max_occ,
                "extra_person_count": 0,
                "extra_person_fee_total": 0.0,
            },
        ),
        None,
    )


def is_room_operationally_bookable(room_or_status: Room | str | None) -> bool:
    """Return True when the room's operational status permits public discovery and bookings."""
    status = room_or_status.status if hasattr(room_or_status, "status") else room_or_status
    if not isinstance(status, str) or not status:
        return False
    return status not in UNBOOKABLE_ROOM_STATUSES


def validate_room_and_category_bookable(room: Room | None) -> tuple | None:
    """Verify room, its branch, and its category exist, are active, and are bookable."""
    if room is None:
        return json_error("room_not_found", "Room was not found.", 404)

    branch = room.branch or db.session.get(Branch, room.branch_id)
    if branch is None:
        return json_error("branch_not_found", "Target branch was not found.", 404)
    if not branch.is_active:
        return json_error("branch_inactive", "Target branch is inactive.", 400)

    if not room.is_active:
        return json_error("room_inactive", "Target room is inactive.", 400)

    if not is_room_operationally_bookable(room):
        return json_error(
            "room_unavailable",
            f"Room is currently unavailable ({room.status}).",
            409,
        )

    category = room.category
    if category is None or category.branch_id != room.branch_id:
        return json_error(
            "category_not_found",
            "Valid branch-matched room category was not found.",
            400,
        )
    if not category.is_active:
        return json_error("category_inactive", "Target room category is inactive.", 400)

    return None


def lock_room_for_update(room_id: int) -> Room | None:
    """Acquire a FOR UPDATE row lock on Room using a single-query current read."""
    stmt = (
        db.select(Room)
        .options(joinedload(Room.category), joinedload(Room.branch))
        .where(Room.id == room_id)
        .execution_options(populate_existing=True)
    )
    if db.engine.dialect.name == "postgresql":
        stmt = stmt.with_for_update(of=Room)
    else:
        stmt = stmt.with_for_update()
    return db.session.execute(stmt).scalar_one_or_none()


def lock_room_and_booking(
    booking_id: int,
    room_id: int,
) -> tuple[Room | None, Booking | None]:
    """Acquire Room then Booking FOR UPDATE locks in strict Room -> Booking order."""
    room = lock_room_for_update(room_id)
    booking = (
        db.session.execute(
            db.select(Booking)
            .options(
                selectinload(Booking.branch),
                selectinload(Booking.room).selectinload(Room.category),
                selectinload(Booking.room).selectinload(Room.branch),
                selectinload(Booking.customer),
                selectinload(Booking.payments),
            )
            .where(Booking.id == booking_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        .scalar_one_or_none()
    )
    return room, booking


def get_branch_cleaning_buffer_minutes(
    branch_id: int | None = None,
    *,
    branch: Branch | None = None,
) -> int:
    """Resolve non-negative branch cleaning/turnaround buffer duration in minutes."""
    target_branch = branch
    if target_branch is None and branch_id is not None:
        target_branch = db.session.get(Branch, branch_id)
    if target_branch is None:
        return 0
    raw = getattr(target_branch, "cleaning_buffer_minutes", 0)
    try:
        minutes = int(raw or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, min(MAX_CLEANING_BUFFER_MINUTES, minutes))


def get_branch_cleaning_buffer_delta(
    branch_id: int | None = None,
    *,
    branch: Branch | None = None,
) -> timedelta:
    """Return branch cleaning/turnaround buffer as a non-negative timedelta."""
    return timedelta(minutes=get_branch_cleaning_buffer_minutes(branch_id, branch=branch))


def _format_ist_timestamp_label(dt_utc: datetime) -> str:
    ist = ensure_utc(dt_utc).astimezone(PROPERTY_TIMEZONE)
    return ist.strftime("%d %b %Y, %I:%M %p IST")


def booking_overlaps_with_buffer(
    booking: Booking,
    req_start: datetime,
    req_end: datetime,
    *,
    buffer_delta: timedelta,
    now_utc: datetime,
) -> bool:
    """Evaluate exact overlap against active bookings and post-checkout turnaround."""
    req_in = ensure_utc(req_start)
    req_out = ensure_utc(req_end)

    if booking.status == "checked_out":
        if buffer_delta <= timedelta(0) or booking.actual_check_out_at is None:
            return False
        actual_out = ensure_utc(booking.actual_check_out_at)
        turnaround_end = actual_out + buffer_delta
        return actual_out < req_out and turnaround_end > req_in

    b_start = ensure_utc(booking.check_in_at)
    b_end = ensure_utc(booking.check_out_at)
    if booking.status == "checked_in" and now_utc > b_end:
        b_end = now_utc

    return b_start < (req_out + buffer_delta) and (b_end + buffer_delta) > req_in


def get_room_active_turnaround_until(
    room_id: int,
    *,
    buffer_delta: timedelta,
    now_utc: datetime | None = None,
) -> datetime | None:
    """Return UTC end timestamp if a checked-out booking is still in active turnaround."""
    if buffer_delta <= timedelta(0):
        return None
    ref_now = ensure_utc(now_utc or utcnow())
    latest_checkout = (
        db.session.execute(
            db.select(Booking.actual_check_out_at)
            .where(
                Booking.room_id == room_id,
                Booking.status == "checked_out",
                Booking.actual_check_out_at.isnot(None),
            )
            .order_by(Booking.actual_check_out_at.desc(), Booking.id.desc())
            .limit(1)
        ).scalar_one_or_none()
    )
    if latest_checkout is None:
        return None
    turnaround_until = ensure_utc(latest_checkout) + buffer_delta
    if turnaround_until > ref_now:
        return turnaround_until
    return None


def resolve_booking_extension_pricing(
    booking: Booking,
    room: Room,
    new_check_out_at: datetime,
    *,
    prefetched_pricing_rules=None,
) -> tuple[ResolvedBookingPricing | None, tuple | None]:
    """Recalculate booking total for an extended stay using existing branch/room pricing rules."""
    current_check_in = ensure_utc(booking.check_in_at)
    current_check_out = ensure_utc(booking.check_out_at)
    target_check_out = ensure_utc(new_check_out_at)

    if target_check_out <= current_check_out:
        return None, json_error(
            "validation_error",
            "New check-out time must be strictly after the current check-out time.",
            400,
        )

    rules = (
        prefetched_pricing_rules
        if prefetched_pricing_rules is not None
        else prefetch_branch_pricing_rules([room.branch_id])
    )
    direct_result, direct_err = resolve_room_booking_pricing(
        booking.booking_type,
        current_check_in,
        target_check_out,
        room,
        guest_count=booking.guest_count,
        prefetched_pricing_rules=rules,
    )
    if direct_err is None and direct_result is not None:
        return direct_result, None

    if not has_active_package_rules_for_option(
        branch_id=room.branch_id,
        category_id=room.category_id,
        is_ac=bool(room.is_ac),
        prefetched_rules=rules,
    ):
        return None, direct_err

    # Package-priced properties configure fixed tiers (e.g. up to 24h). When extending
    # a full-day stay across multiple days (e.g. 24h -> 48h), price added days using
    # the active 24-hour rule (or matching extension increment rule) cleanly.
    total_delta = target_check_out - current_check_in
    added_delta = target_check_out - current_check_out
    if booking.booking_type == "full_day":
        if added_delta % timedelta(days=1) != timedelta(0):
            return None, direct_err
        total_days = total_delta // timedelta(days=1)
        added_days = added_delta // timedelta(days=1)
        day_rule = find_matching_pricing_rule(
            branch_id=room.branch_id,
            category_id=room.category_id,
            is_ac=bool(room.is_ac),
            duration_hours=24,
            check_in_at=current_check_out,
            prefetched_rules=rules,
        )
        if day_rule is None:
            return None, direct_err
        day_quote, day_err = compute_package_quote(
            rule=day_rule,
            duration_units=1,
            guest_count=booking.guest_count,
            room_or_category_max_occ=room.effective_max_occupancy,
        )
        if day_err is not None or day_quote is None:
            return None, day_err
        current_total = to_money_decimal(booking.total_amount)
        added_total = (day_quote.total_amount * Decimal(added_days)).quantize(CENT)
        combined_total = (current_total + added_total).quantize(CENT)
        if combined_total > MAX_CURRENCY_AMOUNT:
            return None, json_error(
                "validation_error",
                f"total_amount must not exceed {MAX_CURRENCY_AMOUNT}.",
                400,
            )
        current_base = (
            to_money_decimal(booking.base_package_price)
            if booking.base_package_price is not None
            else (current_total - to_money_decimal(booking.extra_person_fee_total)).quantize(CENT)
        )
        combined_base = (
            current_base + (day_quote.unit_rate * Decimal(added_days))
        ).quantize(CENT)
        combined_extra_fee = (
            to_money_decimal(booking.extra_person_fee_total)
            + (day_quote.extra_person_fee_total * Decimal(added_days))
        ).quantize(CENT)
        return (
            ResolvedBookingPricing(
                pricing_mode="package",
                duration_units=total_days,
                unit_rate=day_quote.unit_rate,
                total_amount=combined_total,
                pricing_rule_id=day_quote.pricing_rule_id,
                base_package_price=combined_base,
                extra_person_count=day_quote.extra_person_count,
                extra_person_fee_total=combined_extra_fee,
                effective_max_occupancy=day_quote.effective_max_occupancy,
                pricing_snapshot={
                    **(day_quote.pricing_snapshot or {}),
                    "extension_mode": "multi_day_package_increment",
                    "previous_total_amount": float(current_total),
                    "added_days": added_days,
                    "added_amount": float(added_total),
                    "total_duration_days": total_days,
                    "total_amount": float(combined_total),
                },
            ),
            None,
        )

    if added_delta % timedelta(hours=1) == timedelta(0):
        total_hours = total_delta // timedelta(hours=1)
        added_hours = added_delta // timedelta(hours=1)
        inc_rule = find_matching_pricing_rule(
            branch_id=room.branch_id,
            category_id=room.category_id,
            is_ac=bool(room.is_ac),
            duration_hours=added_hours,
            check_in_at=current_check_out,
            prefetched_rules=rules,
        )
        if inc_rule is not None:
            inc_quote, inc_err = compute_package_quote(
                rule=inc_rule,
                duration_units=added_hours,
                guest_count=booking.guest_count,
                room_or_category_max_occ=room.effective_max_occupancy,
            )
            if inc_err is not None or inc_quote is None:
                return None, inc_err
            current_total = to_money_decimal(booking.total_amount)
            combined_total = (current_total + inc_quote.total_amount).quantize(CENT)
            if combined_total > MAX_CURRENCY_AMOUNT:
                return None, json_error(
                    "validation_error",
                    f"total_amount must not exceed {MAX_CURRENCY_AMOUNT}.",
                    400,
                )
            current_base = (
                to_money_decimal(booking.base_package_price)
                if booking.base_package_price is not None
                else (current_total - to_money_decimal(booking.extra_person_fee_total)).quantize(CENT)
            )
            combined_base = (
                current_base + inc_quote.unit_rate
            ).quantize(CENT)
            combined_extra_fee = (
                to_money_decimal(booking.extra_person_fee_total) + inc_quote.extra_person_fee_total
            ).quantize(CENT)
            return (
                ResolvedBookingPricing(
                    pricing_mode="package",
                    duration_units=total_hours,
                    unit_rate=inc_quote.unit_rate,
                    total_amount=combined_total,
                    pricing_rule_id=inc_quote.pricing_rule_id,
                    base_package_price=combined_base,
                    extra_person_count=inc_quote.extra_person_count,
                    extra_person_fee_total=combined_extra_fee,
                    effective_max_occupancy=inc_quote.effective_max_occupancy,
                    pricing_snapshot={
                        **(inc_quote.pricing_snapshot or {}),
                        "extension_mode": "hourly_package_increment",
                        "previous_total_amount": float(current_total),
                        "added_hours": added_hours,
                        "added_amount": float(inc_quote.total_amount),
                        "total_duration_hours": total_hours,
                        "total_amount": float(combined_total),
                    },
                ),
                None,
            )

    return None, direct_err


def blocking_booking_clause():
    """Match slot-reserving bookings: confirmed, checked_in, or unpaid online guest checkout holds."""
    return db.or_(
        Booking.status.in_(BLOCKING_BOOKING_STATUSES),
        db.and_(
            Booking.status == "pending",
            Booking.booking_source == "online",
            Booking.guest_name.isnot(None),
        ),
    )


def has_overlapping_blocking_booking(
    room_id: int,
    check_in_at: datetime,
    check_out_at: datetime,
    *,
    exclude_booking_id: int | None = None,
    lock_rows: bool = False,
    branch: Branch | None = None,
    branch_id: int | None = None,
    buffer_minutes: int | None = None,
) -> bool:
    """Check if blocking bookings or post-checkout turnaround overlap [check_in_at, check_out_at).

    Writes serialize per room via ``lock_room_for_update(room_id)`` after ending any
    prior read transaction.
    """
    req_in = ensure_utc(check_in_at)
    req_out = ensure_utc(check_out_at)
    if buffer_minutes is not None:
        buf = timedelta(minutes=max(0, min(MAX_CLEANING_BUFFER_MINUTES, int(buffer_minutes))))
    elif branch is not None or branch_id is not None:
        buf = get_branch_cleaning_buffer_delta(branch_id=branch_id, branch=branch)
    else:
        resolved_branch_id = db.session.execute(
            db.select(Room.branch_id).where(Room.id == room_id)
        ).scalar_one_or_none()
        buf = get_branch_cleaning_buffer_delta(branch_id=resolved_branch_id)

    now_utc = utcnow()
    active_overlap = db.and_(
        blocking_booking_clause(),
        Booking.check_in_at < (req_out + buf),
        db.or_(
            Booking.check_out_at > (req_in - buf),
            Booking.status == "checked_in",
        ),
    )
    if buf > timedelta(0):
        turnaround_overlap = db.and_(
            Booking.status == "checked_out",
            Booking.actual_check_out_at.isnot(None),
            Booking.actual_check_out_at > (req_in - buf),
            Booking.actual_check_out_at < req_out,
        )
        candidate_clause = db.or_(active_overlap, turnaround_overlap)
    else:
        candidate_clause = active_overlap

    stmt = db.select(Booking).where(
        Booking.room_id == room_id,
        candidate_clause,
    )
    if exclude_booking_id is not None:
        stmt = stmt.where(Booking.id != exclude_booking_id)

    candidates = db.session.execute(stmt).scalars().all()
    return any(
        booking_overlaps_with_buffer(
            b,
            req_in,
            req_out,
            buffer_delta=buf,
            now_utc=now_utc,
        )
        for b in candidates
    )


def is_room_available(
    room: Room | None,
    check_in_at: datetime,
    check_out_at: datetime,
    *,
    exclude_booking_id: int | None = None,
    lock_rows: bool = False,
) -> tuple[bool, tuple | None]:
    """Check bookability, turnaround cleaning buffer, and overlap availability for a room."""
    bookable_err = validate_room_and_category_bookable(room)
    if bookable_err is not None:
        return False, bookable_err

    req_in = ensure_utc(check_in_at)
    now_utc = utcnow()
    if room.status == "occupied" and req_in <= now_utc:
        return False, json_error(
            "booking_conflict",
            "Room is currently occupied and cannot be booked for an immediate stay.",
            409,
        )

    buf = get_branch_cleaning_buffer_delta(branch_id=room.branch_id, branch=room.branch)
    buf_mins = int(buf.total_seconds() // 60)

    if buf > timedelta(0):
        turnaround_until = get_room_active_turnaround_until(
            room.id,
            buffer_delta=buf,
            now_utc=now_utc,
        )
        if turnaround_until is not None and req_in < turnaround_until:
            return False, json_error(
                "booking_conflict",
                (
                    f"Room is in a {buf_mins}-minute cleaning turnaround until "
                    f"{_format_ist_timestamp_label(turnaround_until)}."
                ),
                409,
            )

    if has_overlapping_blocking_booking(
        room.id,
        check_in_at,
        check_out_at,
        exclude_booking_id=exclude_booking_id,
        lock_rows=lock_rows,
        branch=room.branch,
    ):
        if buf > timedelta(0) and not has_overlapping_blocking_booking(
            room.id,
            check_in_at,
            check_out_at,
            exclude_booking_id=exclude_booking_id,
            lock_rows=False,
            buffer_minutes=0,
        ):
            return False, json_error(
                "booking_conflict",
                (
                    f"Room is unavailable because the branch requires a {buf_mins}-minute "
                    "cleaning turnaround buffer between bookings."
                ),
                409,
            )
        return False, json_error(
            "booking_conflict",
            "Room is not available for the requested time slot.",
            409,
        )
    return True, None


def validate_room_booking_consistency(
    room_id: int,
    target_status: str,
    target_is_active: bool,
    *,
    lock_rows: bool = False,
) -> tuple | None:
    """Ensure room status and active flag do not conflict with room bookings.

    Callers mutating Room must end prior read snapshots and lock the Room row first
    via ``lock_room_for_update(room_id)`` so these room-scoped consistency reads observe
    a post-lock snapshot without acquiring cross-room InnoDB range gap locks.
    """
    checked_in_stmt = db.select(Booking.id).where(
        Booking.room_id == room_id,
        Booking.status == "checked_in",
    )
    has_checked_in = db.session.execute(checked_in_stmt.limit(1)).scalar_one_or_none() is not None

    if has_checked_in and target_status != "occupied":
        return json_error(
            "booking_conflict",
            "Cannot change room status away from 'occupied' while a checked-in booking exists.",
            409,
        )

    if target_status == "occupied" and not has_checked_in:
        return json_error(
            "booking_conflict",
            "Room cannot be set to 'occupied' without an active checked-in booking.",
            409,
        )

    upcoming_stmt = db.select(Booking.id).where(
        Booking.room_id == room_id,
        db.or_(
            Booking.status == "confirmed",
            db.and_(
                Booking.status == "pending",
                Booking.booking_source == "online",
                Booking.guest_name.isnot(None),
            ),
        ),
        Booking.check_out_at > utcnow(),
    )
    has_upcoming_confirmed = (
        db.session.execute(upcoming_stmt.limit(1)).scalar_one_or_none() is not None
    )

    if not target_is_active and (has_checked_in or has_upcoming_confirmed):
        return json_error(
            "booking_conflict",
            "Cannot deactivate room while checked-in or upcoming confirmed bookings exist.",
            409,
        )

    if target_status in UNBOOKABLE_ROOM_STATUSES and (has_checked_in or has_upcoming_confirmed):
        return json_error(
            "booking_conflict",
            f"Cannot set room to {target_status!r} while checked-in or upcoming confirmed bookings exist.",
            409,
        )

    if target_status == "available":
        room_obj = db.session.get(Room, room_id)
        branch_id = room_obj.branch_id if room_obj is not None else None
        buf = get_branch_cleaning_buffer_delta(branch_id=branch_id)
        if buf > timedelta(0):
            turnaround_until = get_room_active_turnaround_until(room_id, buffer_delta=buf)
            if turnaround_until is not None:
                buf_mins = int(buf.total_seconds() // 60)
                return json_error(
                    "turnaround_active",
                    (
                        f"Cannot mark room available while the {buf_mins}-minute cleaning turnaround "
                        f"is active until {_format_ist_timestamp_label(turnaround_until)}."
                    ),
                    409,
                )

    return None


def find_available_rooms(
    check_in_at: datetime,
    check_out_at: datetime,
    *,
    branch_id: int | None = None,
    category_id: int | None = None,
    room_id: int | None = None,
    booking_type: str | None = None,
    duration_units: int | None = None,
    guest_count: int | None = None,
    is_ac: bool | None = None,
    exclude_booking_id: int | None = None,
) -> list[Room]:
    """Query all bookable rooms free of overlapping bookings and branch turnaround buffers."""
    req_in = ensure_utc(check_in_at)
    req_out = ensure_utc(check_out_at)
    now_utc = utcnow()

    stmt = (
        db.select(Room)
        .join(Branch, Room.branch_id == Branch.id)
        .join(RoomCategory, Room.category_id == RoomCategory.id)
        .options(contains_eager(Room.branch), contains_eager(Room.category))
        .where(
            Branch.is_active.is_(True),
            Room.is_active.is_(True),
            Room.status.notin_(UNBOOKABLE_ROOM_STATUSES),
            RoomCategory.is_active.is_(True),
            RoomCategory.branch_id == Room.branch_id,
        )
        .order_by(Room.branch_id.asc(), Room.room_number.asc(), Room.id.asc())
    )

    if branch_id is not None:
        stmt = stmt.where(Room.branch_id == branch_id)
    if req_in <= now_utc:
        stmt = stmt.where(Room.status != "occupied")
    if category_id is not None:
        stmt = stmt.where(Room.category_id == category_id)
    if room_id is not None:
        stmt = stmt.where(Room.id == room_id)
    if is_ac is not None:
        stmt = stmt.where(Room.is_ac == is_ac)
    if booking_type == "hourly" and duration_units is not None:
        effective_min_hours = func.coalesce(Room.min_booking_hours, RoomCategory.min_booking_hours)
        stmt = stmt.where(effective_min_hours <= duration_units)
    if guest_count is not None:
        effective_max_occ = func.coalesce(Room.max_occupancy, RoomCategory.max_occupancy)
        stmt = stmt.where(effective_max_occ >= guest_count)

    candidate_rooms = list(db.session.execute(stmt).scalars().all())
    if not candidate_rooms:
        return []

    room_ids = [r.id for r in candidate_rooms]
    branch_buffers = {
        r.branch_id: get_branch_cleaning_buffer_delta(branch=r.branch)
        for r in candidate_rooms
    }
    max_buf = max(branch_buffers.values(), default=timedelta(0))

    active_clause = db.and_(
        blocking_booking_clause(),
        Booking.check_in_at < (req_out + max_buf),
        db.or_(
            Booking.check_out_at > (req_in - max_buf),
            Booking.status == "checked_in",
        ),
    )
    if max_buf > timedelta(0):
        candidate_clause = db.or_(
            active_clause,
            db.and_(
                Booking.status == "checked_out",
                Booking.actual_check_out_at.isnot(None),
                Booking.actual_check_out_at > (req_in - max_buf),
                Booking.actual_check_out_at < req_out,
            ),
        )
    else:
        candidate_clause = active_clause

    booking_stmt = db.select(
        Booking.room_id,
        Booking.status,
        Booking.check_in_at,
        Booking.check_out_at,
        Booking.actual_check_out_at,
    ).where(
        Booking.room_id.in_(room_ids),
        candidate_clause,
    )
    if exclude_booking_id is not None:
        booking_stmt = booking_stmt.where(Booking.id != exclude_booking_id)

    blocked_room_ids: set[int] = set()
    bookings_by_room: dict[int, list] = {}
    for b in db.session.execute(booking_stmt).all():
        bookings_by_room.setdefault(b.room_id, []).append(b)

    for room in candidate_rooms:
        buf = branch_buffers.get(room.branch_id, timedelta(0))
        for b in bookings_by_room.get(room.id, []):
            if booking_overlaps_with_buffer(
                b,
                req_in,
                req_out,
                buffer_delta=buf,
                now_utc=now_utc,
            ):
                blocked_room_ids.add(room.id)
                break

    return [r for r in candidate_rooms if r.id not in blocked_room_ids]


def resolve_public_room_availability_pricing(
    room: Room,
    check_in_at: datetime,
    check_out_at: datetime,
    *,
    booking_type: str | None = None,
    guest_count: int | None = None,
    prefetched_pricing_rules=None,
) -> tuple[bool, ResolvedBookingPricing | None]:
    """Evaluate authoritative public bookability and pricing for an available room."""
    effective_guest_count = guest_count if guest_count is not None else 1

    if booking_type is not None:
        pricing_result, pricing_err = resolve_room_booking_pricing(
            booking_type,
            check_in_at,
            check_out_at,
            room,
            guest_count=effective_guest_count,
            prefetched_pricing_rules=prefetched_pricing_rules,
        )
        if pricing_err is not None or pricing_result is None:
            return False, None
        return True, pricing_result

    delta = check_out_at - check_in_at
    if delta >= timedelta(hours=1) and delta % timedelta(hours=1) == timedelta(0):
        _, hourly_err = resolve_room_booking_pricing(
            "hourly",
            check_in_at,
            check_out_at,
            room,
            guest_count=effective_guest_count,
            prefetched_pricing_rules=prefetched_pricing_rules,
        )
        if hourly_err is None:
            return True, None

    if delta >= timedelta(days=1) and delta % timedelta(days=1) == timedelta(0):
        _, full_day_err = resolve_room_booking_pricing(
            "full_day",
            check_in_at,
            check_out_at,
            room,
            guest_count=effective_guest_count,
            prefetched_pricing_rules=prefetched_pricing_rules,
        )
        if full_day_err is None:
            return True, None

    return False, None


def find_category_allocation_candidate_ids(
    branch_id: int,
    category_id: int,
    *,
    is_ac: bool | None = None,
) -> list[int]:
    """Return deterministically ordered active Room IDs for automatic category allocation."""
    stmt = (
        db.select(Room.id)
        .where(
            Room.branch_id == branch_id,
            Room.category_id == category_id,
            Room.is_active.is_(True),
        )
        .order_by(Room.id.asc())
    )
    if is_ac is not None:
        stmt = stmt.where(Room.is_ac == is_ac)
    return list(db.session.execute(stmt).scalars().all())


def find_free_category_candidate_ids(
    branch_id: int,
    category_id: int,
    check_in_at: datetime,
    check_out_at: datetime,
    *,
    is_ac: bool | None = None,
) -> list[int]:
    """Pre-filter active, status='available' rooms free of overlaps and turnaround buffer."""
    req_in = ensure_utc(check_in_at)
    req_out = ensure_utc(check_out_at)
    now_utc = utcnow()
    buf = get_branch_cleaning_buffer_delta(branch_id=branch_id)

    active_overlap_clause = db.and_(
        blocking_booking_clause(),
        Booking.check_in_at < (req_out + buf),
        db.or_(
            Booking.check_out_at > (req_in - buf),
            db.and_(Booking.status == "checked_in", now_utc + buf > req_in),
        ),
    )
    if buf > timedelta(0):
        overlap_where = db.or_(
            active_overlap_clause,
            db.and_(
                Booking.status == "checked_out",
                Booking.actual_check_out_at.isnot(None),
                Booking.actual_check_out_at > (req_in - buf),
                Booking.actual_check_out_at < req_out,
            ),
        )
    else:
        overlap_where = active_overlap_clause

    overlap_exists = db.exists(
        db.select(Booking.id).where(
            Booking.room_id == Room.id,
            overlap_where,
        )
    )
    stmt = (
        db.select(Room.id)
        .where(
            Room.branch_id == branch_id,
            Room.category_id == category_id,
            Room.is_active.is_(True),
            Room.status == "available",
            ~overlap_exists,
        )
        .order_by(Room.id.asc())
    )
    if is_ac is not None:
        stmt = stmt.where(Room.is_ac == is_ac)
    return list(db.session.execute(stmt).scalars().all())


def _select_positive_rate(values: list[Decimal | None]) -> Decimal | None:
    """Return the lowest strictly positive quantized Decimal rate, or None if unconfigured."""
    positives = [
        to_money_decimal(val)
        for val in values
        if val is not None and to_money_decimal(val) > ZERO_MONEY
    ]
    if not positives:
        return None
    return min(positives)


def find_public_category_options(
    *,
    branch_id: int | None = None,
    category_id: int | None = None,
    is_ac: bool | None = None,
    booking_type: str = "hourly",
    check_in_at: datetime | None = None,
    check_out_at: datetime | None = None,
    guest_count: int | None = None,
    prefetched_categories: list[RoomCategory] | None = None,
) -> tuple[list[dict], tuple | None]:
    """Aggregate public branch-and-category booking options without exposing physical room numbers."""
    if booking_type not in BOOKING_TYPES:
        return [], json_error(
            "validation_error",
            f"booking_type must be one of: {', '.join(BOOKING_TYPES)}.",
            400,
        )

    duration_units: int | None = None
    if check_in_at is not None or check_out_at is not None:
        if check_in_at is None or check_out_at is None:
            return [], json_error(
                "validation_error",
                "Both check_in_at and check_out_at must be provided together.",
                400,
            )
        if check_out_at <= check_in_at:
            return [], json_error(
                "validation_error",
                "check_out_at must be later than check_in_at.",
                400,
            )
        delta = check_out_at - check_in_at
        if booking_type == "hourly":
            if delta.total_seconds() % 3600 != 0:
                return [], json_error(
                    "validation_error",
                    "Hourly bookings must have whole-hour durations.",
                    400,
                )
            duration_units = delta // timedelta(hours=1)
        else:
            if delta.total_seconds() % 86400 != 0:
                return [], json_error(
                    "validation_error",
                    "Full-day bookings must have durations in whole 24-hour days.",
                    400,
                )
            duration_units = delta // timedelta(days=1)

    if prefetched_categories is not None:
        categories = list(prefetched_categories)
    else:
        cat_stmt = (
            db.select(RoomCategory)
            .join(Branch, RoomCategory.branch_id == Branch.id)
            .options(joinedload(RoomCategory.branch))
            .where(
                Branch.is_active.is_(True),
                RoomCategory.is_active.is_(True),
            )
            .order_by(Branch.id.asc(), RoomCategory.id.asc())
        )
        if branch_id is not None:
            cat_stmt = cat_stmt.where(RoomCategory.branch_id == branch_id)
        if category_id is not None:
            cat_stmt = cat_stmt.where(RoomCategory.id == category_id)

        categories = db.session.execute(cat_stmt).scalars().all()
    if not categories:
        return [], None

    cat_ids = [c.id for c in categories]
    rooms_stmt = (
        db.select(Room)
        .options(
            load_only(
                Room.id,
                Room.branch_id,
                Room.category_id,
                Room.is_active,
                Room.is_ac,
                Room.status,
                Room.amenities,
                Room.hourly_rate,
                Room.full_day_rate,
                Room.min_booking_hours,
                Room.max_occupancy,
            )
        )
        .where(
            Room.category_id.in_(cat_ids),
            Room.is_active.is_(True),
        )
        .order_by(Room.category_id.asc(), Room.id.asc())
    )
    if is_ac is not None:
        rooms_stmt = rooms_stmt.where(Room.is_ac == is_ac)
    rooms = db.session.execute(rooms_stmt).scalars().all()

    rooms_by_cat: dict[int, list[Room]] = {}
    for room in rooms:
        rooms_by_cat.setdefault(room.category_id, []).append(room)

    overlapping_room_ids: set[int] = set()
    turnaround_room_ids: set[int] = set()
    now_utc = utcnow()
    branch_buffers = {
        c.branch_id: get_branch_cleaning_buffer_delta(branch_id=c.branch_id, branch=c.branch)
        for c in categories
    }
    if check_in_at is not None and check_out_at is not None and rooms:
        req_in = ensure_utc(check_in_at)
        req_out = ensure_utc(check_out_at)
        room_ids = [r.id for r in rooms]
        room_branch_map = {r.id: r.branch_id for r in rooms}
        max_buf = max(branch_buffers.values(), default=timedelta(0))

        active_overlap = db.and_(
            blocking_booking_clause(),
            Booking.check_in_at < (req_out + max_buf),
            db.or_(
                Booking.check_out_at > (req_in - max_buf),
                Booking.status == "checked_in",
            ),
        )
        if max_buf > timedelta(0):
            overlap_clause = db.or_(
                active_overlap,
                db.and_(
                    Booking.status == "checked_out",
                    Booking.actual_check_out_at.isnot(None),
                    Booking.actual_check_out_at > (req_in - max_buf),
                    Booking.actual_check_out_at < req_out,
                ),
            )
        else:
            overlap_clause = active_overlap

        overlap_stmt = db.select(
            Booking.room_id,
            Booking.status,
            Booking.check_in_at,
            Booking.check_out_at,
            Booking.actual_check_out_at,
        ).where(
            Booking.room_id.in_(room_ids),
            overlap_clause,
        )
        for b in db.session.execute(overlap_stmt).all():
            b_buf = branch_buffers.get(room_branch_map.get(b.room_id, 0), timedelta(0))
            if booking_overlaps_with_buffer(
                b,
                req_in,
                req_out,
                buffer_delta=b_buf,
                now_utc=now_utc,
            ):
                overlapping_room_ids.add(b.room_id)
                if b_buf > timedelta(0) and not booking_overlaps_with_buffer(
                    b,
                    req_in,
                    req_out,
                    buffer_delta=timedelta(0),
                    now_utc=now_utc,
                ):
                    turnaround_room_ids.add(b.room_id)

    prefetched_pricing_rules = prefetch_branch_pricing_rules(
        (c.branch_id for c in categories),
        reference_time=now_utc,
    )

    options: list[dict] = []
    for category in categories:
        cat_rooms = rooms_by_cat.get(category.id, [])
        if not cat_rooms:
            if is_ac is not None:
                continue
            variants: list[tuple[bool | None, list[Room]]] = [(None, [])]
        else:
            ac_buckets: dict[bool, list[Room]] = {}
            for room in cat_rooms:
                ac_buckets.setdefault(bool(room.is_ac), []).append(room)
            variants = [
                (ac_flag, ac_buckets[ac_flag])
                for ac_flag in (True, False)
                if ac_flag in ac_buckets
            ]

        for ac_flag, variant_rooms in variants:
            # Filter operationally bookable rooms (never expose cleaning/maintenance/out_of_service as available).
            op_rooms = [r for r in variant_rooms if is_room_operationally_bookable(r)]

            has_pkg_mode = (
                ac_flag is not None
                and has_active_package_rules_for_option(
                    branch_id=category.branch_id,
                    category_id=category.id,
                    is_ac=bool(ac_flag),
                    reference_time=now_utc,
                    prefetched_rules=prefetched_pricing_rules,
                )
            )
            pricing_packages = (
                list_public_pricing_packages_for_option(
                    branch_id=category.branch_id,
                    category_id=category.id,
                    is_ac=bool(ac_flag),
                    check_in_at=check_in_at,
                    guest_count=guest_count or 1,
                    fallback_max_occupancy=category.max_occupancy,
                    reference_time=now_utc,
                    prefetched_rules=prefetched_pricing_rules,
                )
                if has_pkg_mode and ac_flag is not None
                else []
            )
            weekday_offers = (
                list_public_weekday_offers_for_option(
                    branch_id=category.branch_id,
                    category_id=category.id,
                    is_ac=bool(ac_flag),
                    guest_count=guest_count or 1,
                    fallback_max_occupancy=category.max_occupancy,
                    reference_time=now_utc,
                    prefetched_rules=prefetched_pricing_rules,
                )
                if has_pkg_mode and ac_flag is not None
                else []
            )
            matched_package = None
            if has_pkg_mode and duration_units is not None:
                target_pkg_hours = (
                    duration_units if booking_type == "hourly" else duration_units * 24
                )
                for pkg in pricing_packages:
                    if pkg["duration_hours"] == target_pkg_hours:
                        matched_package = pkg
                        break

            pkg_max_occupancy = None
            if matched_package is not None:
                pkg_max_occupancy = matched_package.get("max_occupancy")
            elif pricing_packages:
                pkg_maxes = [
                    p["max_occupancy"]
                    for p in pricing_packages
                    if p.get("max_occupancy") is not None
                ]
                if pkg_maxes:
                    pkg_max_occupancy = max(pkg_maxes)

            if guest_count is not None:
                if has_pkg_mode and matched_package is not None and matched_package.get("max_occupancy") is not None:
                    cap_rooms = (
                        op_rooms if matched_package["max_occupancy"] >= guest_count else []
                    )
                elif has_pkg_mode and pkg_max_occupancy is not None:
                    cap_rooms = op_rooms if pkg_max_occupancy >= guest_count else []
                else:
                    cap_rooms = [
                        r
                        for r in op_rooms
                        if (r.max_occupancy if r.max_occupancy is not None else category.max_occupancy) >= guest_count
                    ]
            else:
                cap_rooms = op_rooms

            slot_rooms = (
                [r for r in cap_rooms if r.id not in overlapping_room_ids]
                if check_in_at is not None and check_out_at is not None
                else cap_rooms
            )
            if has_pkg_mode:
                duration_eligible_rooms = (
                    slot_rooms
                    if (duration_units is None or matched_package is not None)
                    else []
                )
            elif duration_units is not None and booking_type == "hourly":
                duration_eligible_rooms = [
                    r
                    for r in slot_rooms
                    if (r.min_booking_hours if r.min_booking_hours is not None else category.min_booking_hours) <= duration_units
                ]
            else:
                duration_eligible_rooms = slot_rooms

            hourly_rate_dec = _select_positive_rate(
                [(r.hourly_rate if r.hourly_rate is not None else category.base_hourly_rate) for r in op_rooms]
                if op_rooms
                else (
                    [(r.hourly_rate if r.hourly_rate is not None else category.base_hourly_rate) for r in variant_rooms]
                    if variant_rooms
                    else [category.base_hourly_rate]
                )
            )
            full_day_rate_dec = _select_positive_rate(
                [(r.full_day_rate if r.full_day_rate is not None else category.base_full_day_rate) for r in op_rooms]
                if op_rooms
                else (
                    [(r.full_day_rate if r.full_day_rate is not None else category.base_full_day_rate) for r in variant_rooms]
                    if variant_rooms
                    else [category.base_full_day_rate]
                )
            )

            if has_pkg_mode and pricing_packages:
                min_booking_hours = min(p["duration_hours"] for p in pricing_packages)
            else:
                min_booking_hours = (
                    min(
                        (r.min_booking_hours if r.min_booking_hours is not None else category.min_booking_hours)
                        for r in (op_rooms or variant_rooms)
                    )
                    if (op_rooms or variant_rooms)
                    else category.min_booking_hours
                )

            room_max_occupancy = (
                max(
                    (r.max_occupancy if r.max_occupancy is not None else category.max_occupancy)
                    for r in (op_rooms or variant_rooms)
                )
                if (op_rooms or variant_rooms)
                else category.max_occupancy
            )
            max_occupancy = pkg_max_occupancy if (has_pkg_mode and pkg_max_occupancy is not None) else room_max_occupancy

            amenities: list[str] = []
            seen_amenities: set[str] = set()
            for r in variant_rooms:
                for item in r.amenities or []:
                    key = item.lower()
                    if key not in seen_amenities:
                        seen_amenities.add(key)
                        amenities.append(item)

            if has_pkg_mode:
                if duration_units is not None:
                    is_price_configured = matched_package is not None
                    unit_rate_float = (
                        float(matched_package["package_price"])
                        if matched_package is not None
                        else None
                    )
                    estimated_total_float = (
                        float(matched_package["calculated_total"])
                        if matched_package is not None
                        else None
                    )
                    meets_min_duration = matched_package is not None
                else:
                    is_price_configured = len(pricing_packages) > 0
                    unit_rate_float = (
                        min(float(p["package_price"]) for p in pricing_packages)
                        if pricing_packages
                        else None
                    )
                    estimated_total_float = None
                    meets_min_duration = True
                bookable_rooms = duration_eligible_rooms if is_price_configured else []
            else:
                target_rate_dec = hourly_rate_dec if booking_type == "hourly" else full_day_rate_dec
                is_price_configured = target_rate_dec is not None and target_rate_dec > ZERO_MONEY

                if booking_type == "hourly":
                    bookable_rooms = [
                        r
                        for r in duration_eligible_rooms
                        if (r.hourly_rate if r.hourly_rate is not None else category.base_hourly_rate) is not None
                        and to_money_decimal(r.hourly_rate if r.hourly_rate is not None else category.base_hourly_rate) > ZERO_MONEY
                    ]
                else:
                    bookable_rooms = [
                        r
                        for r in duration_eligible_rooms
                        if (r.full_day_rate if r.full_day_rate is not None else category.base_full_day_rate) is not None
                        and to_money_decimal(r.full_day_rate if r.full_day_rate is not None else category.base_full_day_rate) > ZERO_MONEY
                    ]

                estimated_total_float = None
                unit_rate_float = (
                    float(target_rate_dec) if target_rate_dec is not None else None
                )
                if is_price_configured and duration_units is not None and duration_units >= 1:
                    est_dec = (target_rate_dec * Decimal(duration_units)).quantize(CENT)
                    if est_dec <= MAX_CURRENCY_AMOUNT:
                        estimated_total_float = float(est_dec)

                meets_min_duration = (
                    duration_units is None
                    or booking_type != "hourly"
                    or duration_units >= min_booking_hours
                )

            # Count reflects rooms free for the slot & guest count (and if priced rooms exist, priced count).
            available_rooms_count = len(bookable_rooms) if is_price_configured else len(slot_rooms)
            meets_occupancy = guest_count is None or max_occupancy >= guest_count
            if has_pkg_mode and not meets_occupancy:
                estimated_total_float = None

            is_bookable = bool(
                is_price_configured
                and len(bookable_rooms) > 0
                and meets_occupancy
                and meets_min_duration
            )

            ac_key = "ac" if ac_flag is True else ("non_ac" if ac_flag is False else "all")
            ac_label = "AC" if ac_flag is True else ("Non-AC" if ac_flag is False else None)

            branch_obj = category.branch
            buf_minutes = get_branch_cleaning_buffer_minutes(
                category.branch_id,
                branch=branch_obj,
            )
            unavailability_reason: str | None = None
            unavailability_message: str | None = None
            if not is_bookable:
                if not is_price_configured:
                    unavailability_reason = "pricing_not_configured"
                    unavailability_message = "Pricing is not configured for this stay option."
                elif not meets_occupancy:
                    unavailability_reason = "occupancy_exceeded"
                    unavailability_message = (
                        f"Selected guest count exceeds maximum occupancy ({max_occupancy})."
                    )
                elif not meets_min_duration:
                    unavailability_reason = "min_duration_not_met"
                    unavailability_message = (
                        f"Minimum stay for this option is {min_booking_hours} hour(s)."
                    )
                elif check_in_at is not None and check_out_at is not None:
                    cap_turnaround = [r for r in cap_rooms if r.id in turnaround_room_ids]
                    cap_overlap = [r for r in cap_rooms if r.id in overlapping_room_ids]
                    if cap_turnaround and len(cap_turnaround) == len(cap_overlap):
                        unavailability_reason = "turnaround"
                        unavailability_message = (
                            f"Rooms in this option are within the {buf_minutes}-minute cleaning "
                            "turnaround window around the selected time."
                        )
                    elif cap_overlap:
                        unavailability_reason = "booking_conflict"
                        unavailability_message = (
                            "All rooms for this option are already reserved during the selected time slot."
                        )
                    elif any(r.status == "cleaning" for r in variant_rooms):
                        unavailability_reason = "cleaning"
                        unavailability_message = (
                            "Rooms in this option are currently undergoing housekeeping turnaround."
                        )
                    elif any(r.status in ("maintenance", "out_of_service") for r in variant_rooms):
                        unavailability_reason = "maintenance"
                        unavailability_message = (
                            "Rooms in this option are currently closed for maintenance or out of service."
                        )
                    else:
                        unavailability_reason = "unavailable"
                        unavailability_message = (
                            "No rooms in this option are available for the selected slot."
                        )
                else:
                    if not op_rooms and variant_rooms:
                        if any(r.status == "cleaning" for r in variant_rooms):
                            unavailability_reason = "cleaning"
                            unavailability_message = (
                                "Rooms in this option are currently undergoing housekeeping."
                            )
                        else:
                            unavailability_reason = "maintenance"
                            unavailability_message = (
                                "Rooms in this option are currently closed for maintenance or out of service."
                            )
                    else:
                        unavailability_reason = "unavailable"
                        unavailability_message = "No rooms are currently available in this option."

            options.append(
                {
                    "option_key": f"{category.id}:{ac_key}",
                    "category_id": category.id,
                    "branch_id": category.branch_id,
                    "name": category.name,
                    "description": sanitize_public_category_description(category.description),
                    "is_ac": ac_flag,
                    "ac_label": ac_label,
                    "pricing_mode": "package" if has_pkg_mode else booking_type,
                    "pricing_packages": pricing_packages,
                    "weekday_offers": weekday_offers,
                    "matched_package": matched_package,
                    "hourly_rate": float(hourly_rate_dec) if (not has_pkg_mode and hourly_rate_dec is not None) else None,
                    "full_day_rate": float(full_day_rate_dec) if (not has_pkg_mode and full_day_rate_dec is not None) else None,
                    "min_booking_hours": min_booking_hours,
                    "max_occupancy": max_occupancy,
                    "amenities": amenities,
                    "is_price_configured": is_price_configured,
                    "price_status": "configured" if is_price_configured else "not_configured",
                    "available_rooms_count": available_rooms_count,
                    "bookable_rooms_count": len(bookable_rooms),
                    "is_bookable": is_bookable,
                    "meets_occupancy": meets_occupancy,
                    "meets_min_duration": meets_min_duration,
                    "cleaning_buffer_minutes": buf_minutes,
                    "unavailability_reason": unavailability_reason,
                    "unavailability_message": unavailability_message,
                    "booking_type": booking_type if duration_units is not None else None,
                    "duration_units": duration_units,
                    "unit_rate": unit_rate_float,
                    "estimated_total": estimated_total_float,
                    "branch": (
                        {
                            "id": branch_obj.id,
                            "name": branch_obj.name,
                            "code": branch_obj.code,
                            "city": branch_obj.city,
                            "cleaning_buffer_minutes": buf_minutes,
                        }
                        if branch_obj is not None
                        else None
                    ),
                }
            )

    return options, None
