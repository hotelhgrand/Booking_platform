import sys
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import event
from sqlalchemy.engine import Engine

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.extensions import db
from app.models import Branch, BranchPricingRule, PromotionalOffer, User

IST = timezone(timedelta(hours=5, minutes=30))


@event.listens_for(Engine, "connect")
def _enable_sqlite_fk(dbapi_connection, connection_record):
    if dbapi_connection.__class__.__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


class TestPromotionalOffersAndMarquee(unittest.TestCase):
    """Verify Owner/Manager promotional offers, IST date-range & weekday schedules, and /api/public/offers."""

    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "SECRET_KEY": "test-secret-key-at-least-32-bytes-long",
                "JWT_SECRET_KEY": "test-jwt-secret-key-at-least-32-bytes-long",
                "PUBLIC_DISCOVERY_RATE_LIMIT_ENABLED": False,
                "OPERATIONS_RATE_LIMIT_ENABLED": False,
            }
        )
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.branch_hst = Branch(
            name="Hastinapuram",
            code="HGR-HYD-01",
            city="Hyderabad",
            country="India",
            phone="8328441629",
            is_active=True,
        )
        self.branch_pjg = Branch(
            name="Panjagutta",
            code="HGR-HYD-02",
            city="Hyderabad",
            country="India",
            phone="8712831554",
            is_active=True,
        )
        db.session.add_all([self.branch_hst, self.branch_pjg])
        db.session.flush()

        self.owner = self._create_user(
            full_name="Owner User",
            email="owner.offers@hotelhgrand.in",
            role="owner",
            branch_id=None,
        )
        self.manager_hst = self._create_user(
            full_name="Hastinapuram Manager",
            email="mgr.hst.offers@hotelhgrand.in",
            role="branch_manager",
            branch_id=self.branch_hst.id,
        )
        self.manager_pjg = self._create_user(
            full_name="Panjagutta Manager",
            email="mgr.pjg.offers@hotelhgrand.in",
            role="branch_manager",
            branch_id=self.branch_pjg.id,
        )
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def _create_user(self, *, full_name: str, email: str, role: str, branch_id: int | None) -> User:
        user = User(
            full_name=full_name,
            email=email,
            role=role,
            branch_id=branch_id,
            is_active=True,
        )
        user.set_password("StrongPass!123")
        db.session.add(user)
        db.session.flush()
        return user

    def _auth_headers(self, user: User) -> dict[str, str]:
        resp = self.client.post(
            "/api/auth/login",
            json={"email": user.email, "password": "StrongPass!123"},
        )
        self.assertEqual(resp.status_code, 200)
        return {"Authorization": f"Bearer {resp.get_json()['access_token']}"}

    def test_date_range_offer_displayed_only_within_ist_period(self):
        # Owner creates offer from 1 Jan 2026 to 2 Jan 2026
        create_res = self.client.post(
            "/api/offers",
            headers=self._auth_headers(self.owner),
            json={
                "branch_id": None,
                "title": "New Year Celebration",
                "marquee_text": "Flat 20% off AC stays for New Year!",
                "badge_text": "NEW YEAR",
                "start_date": "2026-01-01",
                "end_date": "2026-01-02",
            },
        )
        self.assertEqual(create_res.status_code, 201)
        offer_data = create_res.get_json()["offer"]
        self.assertEqual(offer_data["scope"], "company_wide")
        self.assertEqual(offer_data["start_date"], "2026-01-01")
        self.assertEqual(offer_data["end_date"], "2026-01-02")

        # 31 Dec 2025 23:55 IST -> NOT displayed yet
        with patch(
            "app.routes.public.utcnow",
            return_value=datetime(2025, 12, 31, 23, 55, tzinfo=IST).astimezone(timezone.utc),
        ):
            r_before = self.client.get("/api/public/offers")
            self.assertEqual(r_before.status_code, 200)
            self.assertEqual(r_before.get_json()["offers"], [])

        # 1 Jan 2026 00:05 IST -> Displayed
        with patch(
            "app.routes.public.utcnow",
            return_value=datetime(2026, 1, 1, 0, 5, tzinfo=IST).astimezone(timezone.utc),
        ):
            r_day1 = self.client.get("/api/public/offers")
            self.assertEqual(r_day1.status_code, 200)
            items = r_day1.get_json()["offers"]
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["title"], "New Year Celebration")
            self.assertEqual(items[0]["marquee_text"], "Flat 20% off AC stays for New Year!")

        # 2 Jan 2026 23:55 IST -> Still displayed through end of 2nd Jan 2026
        with patch(
            "app.routes.public.utcnow",
            return_value=datetime(2026, 1, 2, 23, 55, tzinfo=IST).astimezone(timezone.utc),
        ):
            r_day2 = self.client.get("/api/public/offers")
            self.assertEqual(r_day2.status_code, 200)
            self.assertEqual(len(r_day2.get_json()["offers"]), 1)

        # 3 Jan 2026 00:01 IST -> Automatically hidden after 2nd Jan 2026
        with patch(
            "app.routes.public.utcnow",
            return_value=datetime(2026, 1, 3, 0, 1, tzinfo=IST).astimezone(timezone.utc),
        ):
            r_after = self.client.get("/api/public/offers")
            self.assertEqual(r_after.status_code, 200)
            self.assertEqual(r_after.get_json()["offers"], [])

    def test_recurring_wednesday_and_friday_offer_and_branch_manager_rbac(self):
        # Manager cannot publish company-wide or cross-branch offers
        mgr_headers = self._auth_headers(self.manager_hst)
        forbidden_global = self.client.post(
            "/api/offers",
            headers=mgr_headers,
            json={
                "branch_id": None,
                "title": "Global Attempt",
                "marquee_text": "Should fail",
                "weekdays": [2, 4],
            },
        )
        self.assertEqual(forbidden_global.status_code, 403)

        forbidden_other = self.client.post(
            "/api/offers",
            headers=mgr_headers,
            json={
                "branch_id": self.branch_pjg.id,
                "title": "Other Branch Attempt",
                "marquee_text": "Should fail",
                "weekdays": [2, 4],
            },
        )
        self.assertEqual(forbidden_other.status_code, 403)

        # Manager posts an Every Wednesday & Friday offer for their assigned branch (omitting branch_id defaults to own branch)
        res_wed_fri = self.client.post(
            "/api/offers",
            headers=mgr_headers,
            json={
                "title": "Midweek & Friday Special",
                "marquee_text": "Complimentary refreshment on all hourly AC bookings!",
                "badge_text": "WED & FRI",
                "weekdays": [2, 4],
            },
        )
        self.assertEqual(res_wed_fri.status_code, 201)
        created = res_wed_fri.get_json()["offer"]
        self.assertEqual(created["branch_id"], self.branch_hst.id)
        self.assertEqual(created["weekdays"], [2, 4])
        self.assertIn("Wed", created["schedule_label"])
        self.assertIn("Fri", created["schedule_label"])

        # Wednesday 2026-01-07 (weekday=2) IST -> Visible and IS an offering day
        with patch(
            "app.routes.public.utcnow",
            return_value=datetime(2026, 1, 7, 12, 0, tzinfo=IST).astimezone(timezone.utc),
        ):
            r_wed = self.client.get("/api/public/offers")
            self.assertEqual(r_wed.status_code, 200)
            self.assertEqual(len(r_wed.get_json()["offers"]), 1)
            self.assertEqual(r_wed.get_json()["offers"][0]["branch_name"], "Hastinapuram")
            self.assertTrue(r_wed.get_json()["offers"][0]["is_offering_day_today"])

        # Thursday 2026-01-08 (weekday=3) IST -> Displayed daily in marquee, marked as non-offer day
        with patch(
            "app.routes.public.utcnow",
            return_value=datetime(2026, 1, 8, 12, 0, tzinfo=IST).astimezone(timezone.utc),
        ):
            r_thu = self.client.get("/api/public/offers")
            self.assertEqual(r_thu.status_code, 200)
            self.assertEqual(len(r_thu.get_json()["offers"]), 1)
            self.assertEqual(r_thu.get_json()["offers"][0]["weekdays"], [2, 4])
            self.assertFalse(r_thu.get_json()["offers"][0]["is_offering_day_today"])

        # Friday 2026-01-09 (weekday=4) IST -> Visible and IS an offering day
        with patch(
            "app.routes.public.utcnow",
            return_value=datetime(2026, 1, 9, 12, 0, tzinfo=IST).astimezone(timezone.utc),
        ):
            r_fri = self.client.get("/api/public/offers")
            self.assertEqual(r_fri.status_code, 200)
            self.assertEqual(len(r_fri.get_json()["offers"]), 1)
            self.assertTrue(r_fri.get_json()["offers"][0]["is_offering_day_today"])

        # Other branch manager cannot edit, pause, or delete Hastinapuram's offer
        pjg_headers = self._auth_headers(self.manager_pjg)
        offer_id = created["id"]
        self.assertEqual(
            self.client.patch(
                f"/api/offers/{offer_id}/status",
                headers=pjg_headers,
                json={"is_active": False},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(f"/api/offers/{offer_id}", headers=pjg_headers).status_code,
            403,
        )

        # Assigned manager pauses offer -> hidden even on Friday
        pause_res = self.client.patch(
            f"/api/offers/{offer_id}/status",
            headers=mgr_headers,
            json={"is_active": False},
        )
        self.assertEqual(pause_res.status_code, 200)
        with patch(
            "app.routes.public.utcnow",
            return_value=datetime(2026, 1, 9, 12, 0, tzinfo=IST).astimezone(timezone.utc),
        ):
            r_paused = self.client.get("/api/public/offers")
            self.assertEqual(r_paused.get_json()["offers"], [])

    def test_pricing_rules_do_not_appear_in_public_marquee_unless_posted_as_promotional_offer(self):
        rule = BranchPricingRule(
            branch_id=self.branch_hst.id,
            category_id=None,
            is_ac=False,
            duration_hours=1,
            package_price=Decimal("99.00"),
            included_occupancy=2,
            weekday=0,  # Monday
            special_name="Monday 1-Hour Non-AC Offer",
            is_active=True,
        )
        db.session.add(rule)
        db.session.commit()

        with patch(
            "app.routes.public.utcnow",
            return_value=datetime(2026, 1, 5, 9, 0, tzinfo=IST).astimezone(timezone.utc),
        ):
            res = self.client.get("/api/public/offers")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.get_json()["offers"], [])

    def test_offer_validation_rejects_missing_schedule_and_invalid_dates(self):
        owner_headers = self._auth_headers(self.owner)
        no_sched = self.client.post(
            "/api/offers",
            headers=owner_headers,
            json={
                "title": "Missing Schedule",
                "marquee_text": "No dates or weekdays selected",
            },
        )
        self.assertEqual(no_sched.status_code, 400)

        bad_dates = self.client.post(
            "/api/offers",
            headers=owner_headers,
            json={
                "title": "Reversed Dates",
                "marquee_text": "End date before start date",
                "start_date": "2026-01-05",
                "end_date": "2026-01-02",
            },
        )
        self.assertEqual(bad_dates.status_code, 400)
