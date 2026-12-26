import sys
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode

from sqlalchemy import event
from sqlalchemy.engine import Engine

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.extensions import db
from app.models import Booking, Branch, BranchPricingRule, Room, RoomCategory, User


@event.listens_for(Engine, "connect")
def _enable_sqlite_fk(dbapi_connection, connection_record):
    if dbapi_connection.__class__.__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


class TestWalkInBookingWorkflow(unittest.TestCase):
    """Focused regression suite for walk-in/offline availability, package pricing,
    Pending-first creation, explicit confirmation recheck, and separate payment capture.
    """

    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "SECRET_KEY": "test-flask-secret-key-at-least-32-bytes-long",
                "JWT_SECRET_KEY": "test-jwt-secret-key-at-least-32-bytes-long",
                "RATELIMIT_ENABLED": False,
            }
        )
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.branch_1 = Branch(
            name="Hastinapuram",
            code="HGR-HST-01",
            address="Hastinapuram Main Road",
            city="Hyderabad",
            state="Telangana",
            country="India",
            phone="+91-8328441629",
            is_active=True,
        )
        self.branch_2 = Branch(
            name="Panjagutta",
            code="HGR-PJG-02",
            address="Panjagutta X Roads",
            city="Hyderabad",
            state="Telangana",
            country="India",
            phone="+91-8328441629",
            is_active=True,
        )
        db.session.add_all([self.branch_1, self.branch_2])
        db.session.flush()

        # Mirror production schema: category base rates are NULL because branch_pricing_rules
        # holds the authoritative hourly package + extra-person rates.
        self.cat_1 = RoomCategory(
            branch_id=self.branch_1.id,
            name="Standard",
            description="Standard category",
            base_hourly_rate=None,
            base_full_day_rate=None,
            max_occupancy=4,
            min_booking_hours=1,
            is_active=True,
        )
        self.cat_2 = RoomCategory(
            branch_id=self.branch_2.id,
            name="Standard",
            description="Standard category",
            base_hourly_rate=None,
            base_full_day_rate=None,
            max_occupancy=4,
            min_booking_hours=1,
            is_active=True,
        )
        db.session.add_all([self.cat_1, self.cat_2])
        db.session.flush()

        self.room_b1_avail = Room(
            branch_id=self.branch_1.id,
            category_id=self.cat_1.id,
            room_number="101",
            floor="1",
            is_ac=False,
            status="available",
            is_active=True,
        )
        self.room_b1_maint = Room(
            branch_id=self.branch_1.id,
            category_id=self.cat_1.id,
            room_number="102",
            floor="1",
            is_ac=False,
            status="maintenance",
            is_active=True,
        )
        self.room_b1_clean = Room(
            branch_id=self.branch_1.id,
            category_id=self.cat_1.id,
            room_number="103",
            floor="1",
            is_ac=False,
            status="cleaning",
            is_active=True,
        )
        self.room_b1_oos = Room(
            branch_id=self.branch_1.id,
            category_id=self.cat_1.id,
            room_number="104",
            floor="1",
            is_ac=False,
            status="out_of_service",
            is_active=True,
        )
        self.room_b2_avail = Room(
            branch_id=self.branch_2.id,
            category_id=self.cat_2.id,
            room_number="201",
            floor="2",
            is_ac=True,
            status="available",
            is_active=True,
        )
        db.session.add_all(
            [
                self.room_b1_avail,
                self.room_b1_maint,
                self.room_b1_clean,
                self.room_b1_oos,
                self.room_b2_avail,
            ]
        )
        db.session.flush()

        db.session.add_all(
            [
                BranchPricingRule(
                    branch_id=self.branch_1.id,
                    category_id=self.cat_1.id,
                    is_ac=False,
                    duration_hours=2,
                    weekday=None,
                    package_price=Decimal("599.00"),
                    included_occupancy=2,
                    extra_person_fee=Decimal("300.00"),
                    max_occupancy=4,
                    is_active=True,
                ),
                BranchPricingRule(
                    branch_id=self.branch_1.id,
                    category_id=self.cat_1.id,
                    is_ac=False,
                    duration_hours=24,
                    weekday=None,
                    package_price=Decimal("1299.00"),
                    included_occupancy=2,
                    extra_person_fee=Decimal("300.00"),
                    max_occupancy=4,
                    is_active=True,
                ),
                BranchPricingRule(
                    branch_id=self.branch_2.id,
                    category_id=self.cat_2.id,
                    is_ac=True,
                    duration_hours=2,
                    weekday=None,
                    package_price=Decimal("699.00"),
                    included_occupancy=2,
                    extra_person_fee=Decimal("300.00"),
                    max_occupancy=4,
                    is_active=True,
                ),
            ]
        )

        self.owner = self._create_user(
            full_name="Srikanth Owner",
            email="owner.walkin@hotelhgrand.in",
            role="owner",
            password="OwnerPassword!123",
        )
        self.manager_b1 = self._create_user(
            full_name="Manager Hastinapuram",
            email="mgr.hst.walkin@hotelhgrand.in",
            role="branch_manager",
            password="ManagerPassword!123",
            branch_id=self.branch_1.id,
        )
        self.customer = self._create_user(
            full_name="Existing Walkin Guest",
            email="guest.existing@example.com",
            role="customer",
            password="CustomerPassword!123",
            phone="+919876500111",
        )
        db.session.commit()

        # Future clean hourly window in UTC (rounded to whole hour, shifted away from weekday-special ambiguity)
        self.check_in = (datetime.now(timezone.utc) + timedelta(days=3)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        self.check_out_2h = self.check_in + timedelta(hours=2)
        self.check_out_3h = self.check_in + timedelta(hours=3)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def _create_user(
        self,
        *,
        full_name: str,
        email: str,
        role: str,
        password: str,
        branch_id=None,
        phone=None,
    ) -> User:
        user = User(
            full_name=full_name,
            email=email,
            phone=phone,
            phone_e164=phone,
            role=role,
            branch_id=branch_id,
            is_active=True,
        )
        user.set_password(password)
        db.session.add(user)
        db.session.flush()
        return user

    def _auth_headers(self, email: str, password: str) -> dict[str, str]:
        resp = self.client.post(
            "/api/auth/login",
            json={"email": email, "password": password},
        )
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        token = resp.get_json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    def test_availability_returns_package_pricing_when_category_base_rates_are_null(self):
        headers = self._auth_headers("mgr.hst.walkin@hotelhgrand.in", "ManagerPassword!123")

        qs_2guests = urlencode(
            {
                "branch_id": self.branch_1.id,
                "booking_type": "hourly",
                "check_in_at": self.check_in.isoformat(),
                "check_out_at": self.check_out_2h.isoformat(),
                "guest_count": 2,
            }
        )
        resp = self.client.get(f"/api/rooms/availability?{qs_2guests}", headers=headers)
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        body = resp.get_json()
        self.assertEqual(body["available_count"], 1)
        room_data = body["available_rooms"][0]
        self.assertEqual(room_data["id"], self.room_b1_avail.id)
        self.assertIsNone(room_data["effective_hourly_rate"])
        self.assertEqual(room_data["pricing_mode"], "package")
        self.assertEqual(room_data["duration_units"], 2)
        self.assertAlmostEqual(room_data["unit_rate"], 599.0)
        self.assertAlmostEqual(room_data["estimated_total"], 599.0)
        self.assertEqual(room_data["extra_person_count"], 0)
        self.assertIsNone(room_data["pricing_error"])

        # With 3 guests, extra-person fee (Rs 300) is included in estimated_total
        qs_3guests = urlencode(
            {
                "branch_id": self.branch_1.id,
                "booking_type": "hourly",
                "check_in_at": self.check_in.isoformat(),
                "check_out_at": self.check_out_2h.isoformat(),
                "guest_count": 3,
            }
        )
        resp_3 = self.client.get(f"/api/rooms/availability?{qs_3guests}", headers=headers)
        self.assertEqual(resp_3.status_code, 200)
        room_3 = resp_3.get_json()["available_rooms"][0]
        self.assertEqual(room_3["extra_person_count"], 1)
        self.assertAlmostEqual(room_3["extra_person_fee_total"], 300.0)
        self.assertAlmostEqual(room_3["estimated_total"], 899.0)

    def test_unconfigured_duration_exposes_pricing_error_and_rejects_booking(self):
        headers = self._auth_headers("mgr.hst.walkin@hotelhgrand.in", "ManagerPassword!123")
        qs = urlencode(
            {
                "branch_id": self.branch_1.id,
                "booking_type": "hourly",
                "check_in_at": self.check_in.isoformat(),
                "check_out_at": self.check_out_3h.isoformat(),
                "guest_count": 2,
            }
        )
        resp = self.client.get(f"/api/rooms/availability?{qs}", headers=headers)
        self.assertEqual(resp.status_code, 200)
        room_data = resp.get_json()["available_rooms"][0]
        self.assertNotIn("unit_rate", room_data)
        self.assertNotIn("estimated_total", room_data)
        self.assertTrue(room_data["pricing_error"])
        self.assertIn(room_data["pricing_error_code"], ("pricing_not_configured", "validation_error"))

        create_resp = self.client.post(
            "/api/bookings",
            headers=headers,
            json={
                "user_id": self.customer.id,
                "branch_id": self.branch_1.id,
                "room_id": self.room_b1_avail.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": self.check_in.isoformat(),
                "check_out_at": self.check_out_3h.isoformat(),
                "guest_count": 2,
            },
        )
        self.assertEqual(create_resp.status_code, 400)
        self.assertEqual(create_resp.get_json()["error"], "pricing_not_configured")
        self.assertEqual(room_data["pricing_error"], create_resp.get_json()["message"])

    def test_cleaning_maintenance_oos_and_booked_rooms_blocked(self):
        headers = self._auth_headers("owner.walkin@hotelhgrand.in", "OwnerPassword!123")
        qs = urlencode(
            {
                "branch_id": self.branch_1.id,
                "booking_type": "hourly",
                "check_in_at": self.check_in.isoformat(),
                "check_out_at": self.check_out_2h.isoformat(),
                "guest_count": 2,
            }
        )
        avail_resp = self.client.get(f"/api/rooms/availability?{qs}", headers=headers)
        self.assertEqual(avail_resp.status_code, 200)
        returned_ids = [r["id"] for r in avail_resp.get_json()["available_rooms"]]
        self.assertEqual(returned_ids, [self.room_b1_avail.id])
        self.assertNotIn(self.room_b1_maint.id, returned_ids)
        self.assertNotIn(self.room_b1_clean.id, returned_ids)
        self.assertNotIn(self.room_b1_oos.id, returned_ids)

        for blocked_room in (self.room_b1_maint, self.room_b1_clean, self.room_b1_oos):
            resp = self.client.post(
                "/api/bookings",
                headers=headers,
                json={
                    "user_id": self.customer.id,
                    "branch_id": self.branch_1.id,
                    "room_id": blocked_room.id,
                    "booking_type": "hourly",
                    "booking_source": "offline",
                    "check_in_at": self.check_in.isoformat(),
                    "check_out_at": self.check_out_2h.isoformat(),
                    "guest_count": 1,
                },
            )
            self.assertEqual(resp.status_code, 409, resp.get_data(as_text=True))

        # Confirmed booking blocks subsequent availability & booking creation
        confirmed_booking = Booking(
            booking_reference="HGR-CONF-LOCK1",
            user_id=self.customer.id,
            branch_id=self.branch_1.id,
            room_id=self.room_b1_avail.id,
            booking_type="hourly",
            booking_source="walk_in",
            status="confirmed",
            check_in_at=self.check_in,
            check_out_at=self.check_out_2h,
            duration_units=2,
            guest_count=1,
            unit_rate=Decimal("599.00"),
            total_amount=Decimal("599.00"),
        )
        db.session.add(confirmed_booking)
        db.session.commit()

        avail_after = self.client.get(f"/api/rooms/availability?{qs}", headers=headers)
        self.assertEqual(avail_after.get_json()["available_count"], 0)

        overlap_resp = self.client.post(
            "/api/bookings",
            headers=headers,
            json={
                "user_id": self.customer.id,
                "branch_id": self.branch_1.id,
                "room_id": self.room_b1_avail.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": self.check_in.isoformat(),
                "check_out_at": self.check_out_2h.isoformat(),
                "guest_count": 1,
            },
        )
        self.assertEqual(overlap_resp.status_code, 409)

        # Checked-in booking also blocks availability
        confirmed_booking.status = "checked_in"
        confirmed_booking.actual_check_in_at = self.check_in
        db.session.commit()
        avail_checked_in = self.client.get(f"/api/rooms/availability?{qs}", headers=headers)
        self.assertEqual(avail_checked_in.get_json()["available_count"], 0)

    def test_pending_walkin_non_blocking_confirm_recheck_and_separate_payment(self):
        headers = self._auth_headers("mgr.hst.walkin@hotelhgrand.in", "ManagerPassword!123")

        # Step 1: Create passwordless walk-in customer
        cust_resp = self.client.post(
            "/api/customers",
            headers=headers,
            json={
                "full_name": "Walkin Guest One",
                "email": "walkin.one@example.com",
                "phone": "9876543299",
                "phone_country": "IN",
            },
        )
        self.assertEqual(cust_resp.status_code, 201, cust_resp.get_data(as_text=True))
        walkin_cust_id = cust_resp.get_json()["customer"]["id"]

        # Step 2-4: Create first booking in pending status (no payment collected)
        create_1 = self.client.post(
            "/api/bookings",
            headers=headers,
            json={
                "user_id": walkin_cust_id,
                "branch_id": self.branch_1.id,
                "room_id": self.room_b1_avail.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": self.check_in.isoformat(),
                "check_out_at": self.check_out_2h.isoformat(),
                "guest_count": 2,
            },
        )
        self.assertEqual(create_1.status_code, 201, create_1.get_data(as_text=True))
        b1 = create_1.get_json()["booking"]
        self.assertEqual(b1["status"], "pending")
        self.assertAlmostEqual(float(b1["total_amount"]), 599.0)
        self.assertAlmostEqual(float(b1["paid_amount"]), 0.0)

        # Step 5: Pending booking does NOT block availability or creating a competing pending hold
        qs = urlencode(
            {
                "branch_id": self.branch_1.id,
                "booking_type": "hourly",
                "check_in_at": self.check_in.isoformat(),
                "check_out_at": self.check_out_2h.isoformat(),
                "guest_count": 2,
            }
        )
        avail_while_pending = self.client.get(f"/api/rooms/availability?{qs}", headers=headers)
        self.assertEqual(avail_while_pending.status_code, 200)
        self.assertEqual(avail_while_pending.get_json()["available_count"], 1)

        create_2 = self.client.post(
            "/api/bookings",
            headers=headers,
            json={
                "user_id": self.customer.id,
                "branch_id": self.branch_1.id,
                "room_id": self.room_b1_avail.id,
                "booking_type": "hourly",
                "booking_source": "offline",
                "check_in_at": self.check_in.isoformat(),
                "check_out_at": self.check_out_2h.isoformat(),
                "guest_count": 1,
            },
        )
        self.assertEqual(create_2.status_code, 201)
        b2 = create_2.get_json()["booking"]
        self.assertEqual(b2["status"], "pending")

        # Step 7-9: Explicitly confirm booking 1 -> succeeds and blocks slot; confirming booking 2 fails (recheck)
        confirm_1 = self.client.patch(f"/api/bookings/{b1['id']}/confirm", headers=headers)
        self.assertEqual(confirm_1.status_code, 200, confirm_1.get_data(as_text=True))
        self.assertEqual(confirm_1.get_json()["booking"]["status"], "confirmed")

        avail_after_confirm = self.client.get(f"/api/rooms/availability?{qs}", headers=headers)
        self.assertEqual(avail_after_confirm.get_json()["available_count"], 0)

        confirm_2 = self.client.patch(f"/api/bookings/{b2['id']}/confirm", headers=headers)
        self.assertEqual(confirm_2.status_code, 409)

        # Step 10: Collect payment separately in Payments panel
        pay_resp = self.client.post(
            "/api/payments",
            headers=headers,
            json={
                "booking_id": b1["id"],
                "payment_method": "upi",
                "amount": 599.00,
                "status": "completed",
                "transaction_reference": "UPI-WALKIN-001",
            },
        )
        self.assertEqual(pay_resp.status_code, 201, pay_resp.get_data(as_text=True))
        self.assertEqual(pay_resp.get_json()["payment"]["status"], "completed")

    def test_branch_manager_isolation_and_owner_multibranch(self):
        mgr_headers = self._auth_headers("mgr.hst.walkin@hotelhgrand.in", "ManagerPassword!123")
        owner_headers = self._auth_headers("owner.walkin@hotelhgrand.in", "OwnerPassword!123")

        # Manager blocked from other branch availability & booking creation
        qs_b2 = urlencode(
            {
                "branch_id": self.branch_2.id,
                "booking_type": "hourly",
                "check_in_at": self.check_in.isoformat(),
                "check_out_at": self.check_out_2h.isoformat(),
                "guest_count": 2,
            }
        )
        mgr_avail_b2 = self.client.get(f"/api/rooms/availability?{qs_b2}", headers=mgr_headers)
        self.assertEqual(mgr_avail_b2.status_code, 403)

        mgr_create_b2 = self.client.post(
            "/api/bookings",
            headers=mgr_headers,
            json={
                "user_id": self.customer.id,
                "branch_id": self.branch_2.id,
                "room_id": self.room_b2_avail.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": self.check_in.isoformat(),
                "check_out_at": self.check_out_2h.isoformat(),
                "guest_count": 2,
            },
        )
        self.assertEqual(mgr_create_b2.status_code, 403)

        # Owner succeeds across both Branch 1 and Branch 2
        owner_avail_b2 = self.client.get(f"/api/rooms/availability?{qs_b2}", headers=owner_headers)
        self.assertEqual(owner_avail_b2.status_code, 200)
        b2_room = owner_avail_b2.get_json()["available_rooms"][0]
        self.assertAlmostEqual(b2_room["estimated_total"], 699.0)

        owner_create_b2 = self.client.post(
            "/api/bookings",
            headers=owner_headers,
            json={
                "user_id": self.customer.id,
                "branch_id": self.branch_2.id,
                "room_id": self.room_b2_avail.id,
                "booking_type": "hourly",
                "booking_source": "offline",
                "check_in_at": self.check_in.isoformat(),
                "check_out_at": self.check_out_2h.isoformat(),
                "guest_count": 2,
            },
        )
        self.assertEqual(owner_create_b2.status_code, 201)
        b2_booking_id = owner_create_b2.get_json()["booking"]["id"]

        # Branch 1 manager cannot confirm Branch 2 booking
        mgr_confirm_b2 = self.client.patch(
            f"/api/bookings/{b2_booking_id}/confirm",
            headers=mgr_headers,
        )
        self.assertEqual(mgr_confirm_b2.status_code, 403)


if __name__ == "__main__":
    unittest.main()
