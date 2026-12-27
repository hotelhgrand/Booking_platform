from datetime import date, datetime, timedelta, timezone

import sqlalchemy as sa
from sqlalchemy import CheckConstraint, Index

from app.extensions import db
from app.models.base import (
    TimestampMixin,
    ensure_utc,
    resolve_related_instance,
    utcnow,
)

PROPERTY_TIMEZONE = timezone(timedelta(hours=5, minutes=30))
WEEKDAY_NAMES = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
WEEKDAY_SHORT_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def normalize_offer_weekdays(raw_weekdays) -> list[int] | None:
    """Validate and normalize optional weekday list (0=Monday .. 6=Sunday) into sorted unique ints."""
    if raw_weekdays is None:
        return None
    if not isinstance(raw_weekdays, (list, tuple)):
        raise ValueError("PromotionalOffer 'weekdays' must be a list of weekday integers (0-6).")

    seen: set[int] = set()
    for item in raw_weekdays:
        if isinstance(item, bool) or not isinstance(item, int):
            raise ValueError("Each weekday entry must be an integer between 0 (Monday) and 6 (Sunday).")
        if item < 0 or item > 6:
            raise ValueError("Each weekday entry must be between 0 (Monday) and 6 (Sunday).")
        seen.add(item)

    if not seen:
        return None
    return sorted(seen)


def format_offer_schedule_label(
    *,
    start_date: date | None,
    end_date: date | None,
    weekdays: list[int] | None,
) -> str:
    """Build a concise human-readable IST schedule summary for staff and home marquee."""
    parts: list[str] = []
    if weekdays:
        day_labels = [WEEKDAY_SHORT_NAMES[d] for d in sorted(weekdays) if 0 <= d <= 6]
        if len(day_labels) == 1:
            parts.append(f"Every {WEEKDAY_NAMES[weekdays[0]]}")
        elif day_labels:
            parts.append("Every " + " & ".join(day_labels))

    if start_date is not None and end_date is not None:
        if start_date == end_date:
            parts.append(start_date.strftime("%d %b %Y"))
        else:
            parts.append(f"{start_date.strftime('%d %b %Y')} - {end_date.strftime('%d %b %Y')}")
    elif start_date is not None:
        parts.append(f"From {start_date.strftime('%d %b %Y')}")
    elif end_date is not None:
        parts.append(f"Until {end_date.strftime('%d %b %Y')}")

    return " · ".join(parts) if parts else "Always active"


class PromotionalOffer(TimestampMixin, db.Model):
    """Admin/Manager-posted promotional marquee offer with IST date-range and recurring weekday schedules."""

    __tablename__ = "promotional_offers"
    __table_args__ = (
        CheckConstraint(
            "end_date IS NULL OR start_date IS NULL OR end_date >= start_date",
            name="ck_promotional_offers_date_window",
        ),
        Index(
            "ix_promotional_offers_branch_active",
            "branch_id",
            "is_active",
        ),
        Index(
            "ix_promotional_offers_dates",
            "start_date",
            "end_date",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    branch_id = db.Column(
        db.Integer,
        db.ForeignKey("branches.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    title = db.Column(db.String(140), nullable=False)
    marquee_text = db.Column(db.String(300), nullable=False)
    badge_text = db.Column(db.String(40), nullable=True)
    start_date = db.Column(db.Date, nullable=True)
    end_date = db.Column(db.Date, nullable=True)
    weekdays = db.Column(db.JSON, nullable=True)
    is_active = db.Column(
        db.Boolean,
        nullable=False,
        default=True,
        server_default=sa.true(),
    )
    created_by_user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_by_user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    branch = db.relationship("Branch", foreign_keys=[branch_id], lazy="select")
    created_by = db.relationship("User", foreign_keys=[created_by_user_id], lazy="select")
    updated_by = db.relationship("User", foreign_keys=[updated_by_user_id], lazy="select")

    def is_displayable_at(self, reference_time: datetime | None = None) -> bool:
        """Return True when the offer is active and within its IST date period.

        Recurring weekday offers (e.g., Every Wednesday & Friday) are displayed
        daily in the home marquee while within any configured start/end dates.
        """
        if not self.is_active:
            return False
        ref_utc = ensure_utc(reference_time or utcnow())
        ist_date = ref_utc.astimezone(PROPERTY_TIMEZONE).date()

        if self.start_date is not None and ist_date < self.start_date:
            return False
        if self.end_date is not None and ist_date > self.end_date:
            return False
        return True

    def is_offering_day_at(self, reference_time: datetime | None = None) -> bool:
        """Return True only on selected offering days within the active IST period.

        Selected weekdays are offering days; unselected weekdays are non-offer days.
        When no specific weekdays are selected, every day in the date period is an offering day.
        """
        if not self.is_displayable_at(reference_time):
            return False
        if not self.weekdays:
            return True
        ref_utc = ensure_utc(reference_time or utcnow())
        ist_weekday = ref_utc.astimezone(PROPERTY_TIMEZONE).weekday()
        return ist_weekday in self.weekdays

    def compute_display_status(self, reference_time: datetime | None = None) -> str:
        """Return 'active_now' | 'paused' | 'scheduled' | 'expired'."""
        if not self.is_active:
            return "paused"
        ref_utc = ensure_utc(reference_time or utcnow())
        ist_date = ref_utc.astimezone(PROPERTY_TIMEZONE).date()

        if self.end_date is not None and ist_date > self.end_date:
            return "expired"
        if self.start_date is not None and ist_date < self.start_date:
            return "scheduled"
        return "active_now"

    def validate(self, session=None) -> None:
        from app.models.branch import Branch

        if not isinstance(self.title, str) or not self.title.strip():
            raise ValueError("PromotionalOffer 'title' is required.")
        cleaned_title = self.title.strip()
        if len(cleaned_title) > 140:
            raise ValueError("PromotionalOffer 'title' must not exceed 140 characters.")
        self.title = cleaned_title

        if not isinstance(self.marquee_text, str) or not self.marquee_text.strip():
            raise ValueError("PromotionalOffer 'marquee_text' is required.")
        cleaned_text = self.marquee_text.strip()
        if len(cleaned_text) > 300:
            raise ValueError("PromotionalOffer 'marquee_text' must not exceed 300 characters.")
        self.marquee_text = cleaned_text

        if self.badge_text is not None:
            if not isinstance(self.badge_text, str):
                raise ValueError("PromotionalOffer 'badge_text' must be a string.")
            cleaned_badge = self.badge_text.strip()
            if len(cleaned_badge) > 40:
                raise ValueError("PromotionalOffer 'badge_text' must not exceed 40 characters.")
            self.badge_text = cleaned_badge or None

        self.weekdays = normalize_offer_weekdays(self.weekdays)

        if self.start_date is not None and self.end_date is not None:
            if self.end_date < self.start_date:
                raise ValueError("PromotionalOffer 'end_date' must be on or after 'start_date'.")

        if self.start_date is None and self.end_date is None and not self.weekdays:
            raise ValueError(
                "PromotionalOffer must specify a date period (start/end date) or at least one recurring weekday."
            )

        if self.branch_id is not None:
            branch_obj = resolve_related_instance(
                self, "branch", "branch_id", Branch, session=session
            )
            if branch_obj is None:
                raise ValueError("PromotionalOffer must reference an existing Branch when branch_id is set.")

    def __repr__(self) -> str:
        return (
            f"<PromotionalOffer id={self.id} branch_id={self.branch_id} "
            f"title={self.title!r} active={self.is_active}>"
        )
