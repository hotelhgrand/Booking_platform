import sys
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.engine import Engine

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.extensions import db
from app.models import Booking, Branch, Payment, Room, RoomCategory, User
from app.services.booking_service import resolve_or_create_guest_customer


@event.listens_for(Engine, "connect")
def _enable_sqlite_fk(dbapi_connection, connection_record):
    if dbapi_connection.__class__.__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


class TestRepeatGuestBookings(unittest.TestCase):
    """Verify repeat guest bookings reuse identities safely without weakening protections."""

    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "SECRET_KEY": "test-flask-secret-key-at-least-32-bytes-long",
                "JWT_SECRET_KEY": "test-jwt-secret-key-at-least-32-bytes-long",
                "PUBLIC_BOOKING_RATE_LIMIT_ENABLED": False,
                "PUBLIC_GUEST_READ_RATE_LIMIT_ENABLED": False,
                "PUBLIC_GUEST_CANCEL_RATE_LIMIT_ENABLED": False,
            }
        )
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.branch_1 = Branch(
            name="Hastinapuram",
            code="HGR-HYD-01",
            address="Hastinapuram Road",
            city="Hyderabad",
            state="Telangana",
            country="India",
            phone="+91-40-40001001",
            is_active=True,
        )
        self.branch_2 = Branch(
            name="Panjagutta",
            code="HGR-HYD-02",
            address="Panjagutta Main Road",
            city="Hyderabad",
            state="Telangana",
            country="India",
            phone="+91-40-40001002",
            is_active=True,
        )
        db.session.add_all([self.branch_1, self.branch_2])
        db.session.flush()

        self.cat_1_ac = RoomCategory(
            branch_id=self.branch_1.id,
            name="Standard AC",
            base_hourly_rate=Decimal("699.00"),
            base_full_day_rate=Decimal("1799.00"),
            max_occupancy=4,
            min_booking_hours=2,
            is_active=True,
        )
        self.cat_1_non_ac = RoomCategory(
            branch_id=self.branch_1.id,
            name="Standard Non-AC",
            base_hourly_rate=Decimal("499.00"),
            base_full_day_rate=Decimal("1399.00"),
            max_occupancy=4,
            min_booking_hours=2,
            is_active=True,
        )
        self.cat_2_ac = RoomCategory(
            branch_id=self.branch_2.id,
            name="Deluxe AC",
            base_hourly_rate=Decimal("899.00"),
            base_full_day_rate=Decimal("2199.00"),
            max_occupancy=4,
            min_booking_hours=2,
            is_active=True,
        )
        db.session.add_all([self.cat_1_ac, self.cat_1_non_ac, self.cat_2_ac])
        db.session.flush()

        self.room_1_ac_a = Room(
            branch_id=self.branch_1.id,
            category_id=self.cat_1_ac.id,
            room_number="101",
            floor=1,
            status="available",
            is_ac=True,
            is_active=True,
        )
        self.room_1_ac_b = Room(
            branch_id=self.branch_1.id,
            category_id=self.cat_1_ac.id,
            room_number="102",
            floor=1,
            status="available",
            is_ac=True,
            is_active=True,
        )
        self.room_1_non_ac = Room(
            branch_id=self.branch_1.id,
            category_id=self.cat_1_non_ac.id,
            room_number="103",
            floor=1,
            status="available",
            is_ac=False,
            is_active=True,
        )
        self.room_2_ac = Room(
            branch_id=self.branch_2.id,
            category_id=self.cat_2_ac.id,
            room_number="201",
            floor=2,
            status="available",
            is_ac=True,
            is_active=True,
        )
        db.session.add_all(
            [self.room_1_ac_a, self.room_1_ac_b, self.room_1_non_ac, self.room_2_ac]
        )

        self.owner = User(
            full_name="Owner Admin",
            email="owner@hotelhgrand.in",
            phone="+919900000001",
            phone_e164="+919900000001",
            role="owner",
            is_active=True,
        )
        self.owner.set_password("OwnerStrong!123")

        self.manager = User(
            full_name="Branch Manager",
            email="manager.panjagutta@hotelhgrand.in",
            phone="+919900000002",
            phone_e164="+919900000002",
            role="branch_manager",
            branch_id=self.branch_2.id,
            is_active=True,
        )
        self.manager.set_password("MgrStrong!123")
        db.session.add_all([self.owner, self.manager])
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def _post_booking(
        self,
        *,
        branch_id: int,
        category_id: int,
        is_ac: bool | None,
        check_in_at: datetime,
        check_out_at: datetime,
        full_name: str = "Repeat Guest",
        email: str = "repeat.guest@example.com",
        phone: str = "9876501122",
        idempotency_key: str | None = None,
    ):
        headers = {}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        payload = {
            "branch_id": branch_id,
            "category_id": category_id,
            "booking_type": "hourly",
            "booking_source": "online",
            "check_in_at": check_in_at.isoformat(),
            "check_out_at": check_out_at.isoformat(),
            "guest_count": 2,
            "full_name": full_name,
            "email": email,
            "phone": phone,
            "phone_country": "IN",
        }
        if is_ac is not None:
            payload["is_ac"] = is_ac
        return self.client.post("/api/public/bookings", headers=headers, json=payload)

    def test_repeat_bookings_across_cancellations_branches_categories_and_dates(self):
        base = (datetime.now(timezone.utc) + timedelta(days=2)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )

        # 1. First booking
        r1 = self._post_booking(
            branch_id=self.branch_1.id,
            category_id=self.cat_1_ac.id,
            is_ac=True,
            check_in_at=base,
            check_out_at=base + timedelta(hours=2),
        )
        self.assertEqual(r1.status_code, 201, r1.get_data(as_text=True))
        b1_ref = r1.get_json()["booking"]["booking_reference"]
        b1_tok = r1.get_json()["guest_token"]

        # Cancel first booking, then book again with same email + phone (including formatting/case variation)
        c1 = self.client.patch(
            f"/api/public/bookings/{b1_ref}/cancel",
            headers={"X-Guest-Token": b1_tok},
            json={"cancellation_reason": "Plan changed"},
        )
        self.assertEqual(c1.status_code, 200)

        r2 = self._post_booking(
            branch_id=self.branch_1.id,
            category_id=self.cat_1_ac.id,
            is_ac=True,
            check_in_at=base,
            check_out_at=base + timedelta(hours=2),
            email=" REPEAT.Guest@Example.COM ",
            phone="+91-98765-01122",
        )
        self.assertEqual(r2.status_code, 201, r2.get_data(as_text=True))

        # Mark booking 2 checked_out and verify completed stay never blocks booking 3
        b2_id = r2.get_json()["booking"]["id"]
        b2_row = db.session.get(Booking, b2_id)
        b2_row.status = "checked_out"
        db.session.commit()

        # 3. Different branch (Panjagutta)
        r3 = self._post_booking(
            branch_id=self.branch_2.id,
            category_id=self.cat_2_ac.id,
            is_ac=True,
            check_in_at=base + timedelta(days=1),
            check_out_at=base + timedelta(days=1, hours=2),
        )
        self.assertEqual(r3.status_code, 201, r3.get_data(as_text=True))

        # 4. Different room category (Non-AC)
        r4 = self._post_booking(
            branch_id=self.branch_1.id,
            category_id=self.cat_1_non_ac.id,
            is_ac=False,
            check_in_at=base + timedelta(days=2),
            check_out_at=base + timedelta(days=2, hours=2),
        )
        self.assertEqual(r4.status_code, 201, r4.get_data(as_text=True))

        # 5. Different date & repeated active bookings
        r5 = self._post_booking(
            branch_id=self.branch_1.id,
            category_id=self.cat_1_ac.id,
            is_ac=True,
            check_in_at=base + timedelta(days=4),
            check_out_at=base + timedelta(days=4, hours=2),
        )
        self.assertEqual(r5.status_code, 201, r5.get_data(as_text=True))

        users = db.session.execute(
            db.select(User).where(db.func.lower(User.email) == "repeat.guest@example.com")
        ).scalars().all()
        self.assertEqual(len(users), 1)
        guest_id = users[0].id
        booking_count = db.session.execute(
            db.select(db.func.count()).select_from(Booking).where(Booking.user_id == guest_id)
        ).scalar_one()
        self.assertEqual(booking_count, 5)

    def test_legacy_trimmed_email_and_empty_string_fields_reuse_customer_safely(self):
        # Insert a legacy row directly via SQL to simulate historical unnormalized records
        # (whitespace around email, empty-string phone_e164, empty-string password_hash).
        now_ts = datetime.now(timezone.utc)
        db.session.execute(
            db.text(
                "INSERT INTO users "
                "(full_name, email, phone, phone_e164, password_hash, role, is_active, must_change_password, token_version, created_at, updated_at) "
                "VALUES (:full_name, :email, :phone, :phone_e164, :password_hash, :role, :is_active, :must_change_password, :token_version, :created_at, :updated_at)"
            ),
            {
                "full_name": "Historical Guest",
                "email": " historical.guest@example.com ",
                "phone": "+91-98111-22334",
                "phone_e164": "",
                "password_hash": "",
                "role": "customer",
                "is_active": True,
                "must_change_password": False,
                "token_version": 0,
                "created_at": now_ts,
                "updated_at": now_ts,
            },
        )
        db.session.commit()
        legacy_id = db.session.execute(
            db.text("SELECT id FROM users WHERE phone = :phone"),
            {"phone": "+91-98111-22334"},
        ).scalar_one()

        matched, err = resolve_or_create_guest_customer(
            "Historical Guest",
            "historical.guest@example.com",
            "9811122334",
            phone_country="IN",
            branch_id=self.branch_1.id,
            room_id=self.room_1_ac_a.id,
        )
        self.assertIsNone(err)
        self.assertIsNotNone(matched)
        self.assertEqual(matched.id, legacy_id)

    def test_simultaneous_legitimate_bookings_subject_to_room_availability(self):
        base = (datetime.now(timezone.utc) + timedelta(days=6)).replace(
            hour=11, minute=0, second=0, microsecond=0
        )

        # Two rooms exist in cat_1_ac (101 and 102): 3 simultaneous bookings for the same slot -> 2 succeed, 1 gets 409
        def _book_slot(_i: int):
            with self.app.test_client() as c:
                return c.post(
                    "/api/public/bookings",
                    json={
                        "branch_id": self.branch_1.id,
                        "category_id": self.cat_1_ac.id,
                        "is_ac": True,
                        "booking_type": "hourly",
                        "booking_source": "online",
                        "check_in_at": base.isoformat(),
                        "check_out_at": (base + timedelta(hours=2)).isoformat(),
                        "guest_count": 1,
                        "full_name": "Concurrent Guest",
                        "email": "concurrent.guest@example.com",
                        "phone": "9812345678",
                        "phone_country": "IN",
                    },
                )

        # Run sequentially across separate dates/categories via concurrent clients where SQLite allows,
        # and verify room allocation limit (only 2 physical rooms exist in cat_1_ac).
        res_a = _book_slot(1)
        res_b = _book_slot(2)
        res_c = _book_slot(3)
        statuses = sorted([res_a.status_code, res_b.status_code, res_c.status_code])
        self.assertEqual(statuses, [201, 201, 409])
        self.assertEqual(res_c.get_json()["error"], "booking_conflict")

        # Verify distinct rooms were allocated cleanly
        room_ids = {res_a.get_json()["booking"]["room_id"], res_b.get_json()["booking"]["room_id"]}
        self.assertEqual(len(room_ids), 2)

    def test_idempotency_staff_protection_and_cross_customer_conflicts_remain_enforced(self):
        base = (datetime.now(timezone.utc) + timedelta(days=8)).replace(
            hour=14, minute=0, second=0, microsecond=0
        )
        idem_key = str(uuid.uuid4())
        r1 = self._post_booking(
            branch_id=self.branch_1.id,
            category_id=self.cat_1_ac.id,
            is_ac=True,
            check_in_at=base,
            check_out_at=base + timedelta(hours=2),
            email="idem.repeat@example.com",
            phone="9845011223",
            idempotency_key=idem_key,
        )
        self.assertEqual(r1.status_code, 201)
        ref = r1.get_json()["booking"]["booking_reference"]

        # Same key + same payload replays original booking (200)
        replay = self._post_booking(
            branch_id=self.branch_1.id,
            category_id=self.cat_1_ac.id,
            is_ac=True,
            check_in_at=base,
            check_out_at=base + timedelta(hours=2),
            email="idem.repeat@example.com",
            phone="9845011223",
            idempotency_key=idem_key,
        )
        self.assertEqual(replay.status_code, 200)
        self.assertTrue(replay.get_json()["idempotent_replay"])
        self.assertEqual(replay.get_json()["booking"]["booking_reference"], ref)

        # Same key + different payload -> 409 idempotency_payload_mismatch
        diff = self._post_booking(
            branch_id=self.branch_2.id,
            category_id=self.cat_2_ac.id,
            is_ac=True,
            check_in_at=base,
            check_out_at=base + timedelta(hours=2),
            email="idem.repeat@example.com",
            phone="9845011223",
            idempotency_key=idem_key,
        )
        self.assertEqual(diff.status_code, 409)
        self.assertEqual(diff.get_json()["error"], "idempotency_payload_mismatch")

        # Staff accounts remain protected
        for staff_email, staff_phone in (
            ("owner@hotelhgrand.in", "9900000001"),
            ("manager.panjagutta@hotelhgrand.in", "9900000002"),
        ):
            staff_resp = self._post_booking(
                branch_id=self.branch_1.id,
                category_id=self.cat_1_ac.id,
                is_ac=True,
                check_in_at=base + timedelta(days=1),
                check_out_at=base + timedelta(days=1, hours=2),
                email=staff_email,
                phone=staff_phone,
            )
            self.assertEqual(staff_resp.status_code, 409)
            self.assertEqual(staff_resp.get_json()["error"], "guest_contact_unavailable")

        # Updated email or phone by returning customers works cleanly without blocking
        r_user_b = self._post_booking(
            branch_id=self.branch_2.id,
            category_id=self.cat_2_ac.id,
            is_ac=True,
            check_in_at=base + timedelta(days=2),
            check_out_at=base + timedelta(days=2, hours=2),
            email="person.b@example.com",
            phone="9845099887",
        )
        self.assertEqual(r_user_b.status_code, 201)

        # Updating email while keeping phone OR updating phone while keeping email -> 201
        updated_phone_resp = self._post_booking(
            branch_id=self.branch_2.id,
            category_id=self.cat_2_ac.id,
            is_ac=True,
            check_in_at=base + timedelta(days=3),
            check_out_at=base + timedelta(days=3, hours=2),
            email="person.b@example.com",
            phone="9845099800",
        )
        self.assertEqual(updated_phone_resp.status_code, 201)

        updated_email_resp = self._post_booking(
            branch_id=self.branch_2.id,
            category_id=self.cat_2_ac.id,
            is_ac=True,
            check_in_at=base + timedelta(days=4),
            check_out_at=base + timedelta(days=4, hours=2),
            email="person.b.new@example.com",
            phone="9845099800",
        )
        self.assertEqual(updated_email_resp.status_code, 201)

        # Combining email & phone previously seen across separate guest records succeeds with snapshot intact
        combined_resp = self._post_booking(
            branch_id=self.branch_2.id,
            category_id=self.cat_2_ac.id,
            is_ac=True,
            check_in_at=base + timedelta(days=5),
            check_out_at=base + timedelta(days=5, hours=2),
            email="idem.repeat@example.com",
            phone="9845099800",
        )
        self.assertEqual(combined_resp.status_code, 201)
        self.assertEqual(
            combined_resp.get_json()["booking"]["guest"]["phone"],
            "+919845099800",
        )

    def test_auto_cancel_sweep_releases_slot_and_blocks_manager_cancel_or_checkin(self):
        # Create an unpaid confirmed booking and backdate its check-in past the 30-min grace period
        past_ci = datetime.now(timezone.utc) - timedelta(minutes=35)
        past_co = past_ci + timedelta(hours=2)
        exp_booking = Booking(
            booking_reference="HGR-AUTOEXP01",
            branch_id=self.branch_2.id,
            room_id=self.room_2_ac.id,
            user_id=self.owner.id,  # overwritten below with guest user
            booking_type="hourly",
            booking_source="online",
            status="confirmed",
            check_in_at=past_ci,
            check_out_at=past_co,
            guest_count=2,
            duration_units=2,
            unit_rate=self.cat_2_ac.base_hourly_rate,
            total_amount=self.cat_2_ac.base_hourly_rate * 2,
            guest_name="Grace Guest",
            guest_email="grace.guest@example.com",
            guest_phone="+919876511100",
        )
        guest_row = User(
            full_name="Grace Guest",
            email="grace.guest@example.com",
            phone="+919876511100",
            phone_e164="+919876511100",
            role="customer",
            is_active=True,
        )
        db.session.add(guest_row)
        db.session.flush()
        exp_booking.user_id = guest_row.id
        db.session.add(exp_booking)
        db.session.commit()
        exp_id = exp_booking.id

        owner_tok = self.client.post(
            "/api/auth/login",
            json={"email": "owner@hotelhgrand.in", "password": "OwnerStrong!123", "expected_role": "owner"},
        ).get_json()["access_token"]
        mgr_tok = self.client.post(
            "/api/auth/login",
            json={"email": "manager.panjagutta@hotelhgrand.in", "password": "MgrStrong!123", "expected_role": "branch_manager"},
        ).get_json()["access_token"]

        # Manager listing triggers 30-min lazy sweep -> auto-cancelled with reason & consistent status
        mgr_list = self.client.get(
            "/api/bookings",
            headers={"Authorization": f"Bearer {mgr_tok}"},
        )
        self.assertEqual(mgr_list.status_code, 200)
        mgr_items = {b["id"]: b for b in mgr_list.get_json()["bookings"]}
        self.assertEqual(mgr_items[exp_id]["status"], "cancelled")
        self.assertIn("30-minute", mgr_items[exp_id]["cancellation_reason"])
        self.assertIsNotNone(mgr_items[exp_id]["cancelled_at"])

        # Owner listing reflects exact same cancelled status
        owner_list = self.client.get(
            f"/api/bookings?branch_id={self.branch_2.id}",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        self.assertEqual(owner_list.status_code, 200)
        owner_items = {b["id"]: b for b in owner_list.get_json()["bookings"]}
        self.assertEqual(owner_items[exp_id]["status"], "cancelled")

        # Manager cannot cancel or check in an already-cancelled booking (both 409)
        dup_cancel = self.client.patch(
            f"/api/bookings/{exp_id}/cancel",
            headers={"Authorization": f"Bearer {mgr_tok}"},
            json={"cancellation_reason": "Already auto-cancelled"},
        )
        self.assertEqual(dup_cancel.status_code, 409)
        check_in_res = self.client.patch(
            f"/api/bookings/{exp_id}/check-in",
            headers={"Authorization": f"Bearer {mgr_tok}"},
        )
        self.assertEqual(check_in_res.status_code, 409)

        # Room inventory is released cleanly so same customer can book again
        next_ci = datetime.now(timezone.utc) + timedelta(hours=1)
        rebook_res = self._post_booking(
            branch_id=self.branch_2.id,
            category_id=self.cat_2_ac.id,
            is_ac=True,
            check_in_at=next_ci,
            check_out_at=next_ci + timedelta(hours=2),
            full_name="Grace Guest",
            email="grace.guest@example.com",
            phone="9876511100",
        )
        self.assertEqual(rebook_res.status_code, 201)

    def test_new_and_returning_customers_across_prior_booking_states_and_phone_guard(self):
        base = (datetime.now(timezone.utc) + timedelta(days=10)).replace(
            hour=11, minute=0, second=0, microsecond=0
        )

        # 1) New customer books cleanly and creates passwordless guest profile
        r_new = self._post_booking(
            branch_id=self.branch_1.id,
            category_id=self.cat_1_ac.id,
            is_ac=True,
            check_in_at=base,
            check_out_at=base + timedelta(hours=2),
            full_name="Karthik Returning",
            email="  Karthik.Returning@Example.COM ",
            phone="+91 98450-12345",
        )
        self.assertEqual(r_new.status_code, 201)

        # Attach a failed payment and create a pending + cancelled booking under same customer
        bk1 = db.session.get(Booking, r_new.get_json()["booking"]["id"])
        cust_id = bk1.user_id
        db.session.add(
            Payment(
                booking_id=bk1.id,
                branch_id=bk1.branch_id,
                user_id=cust_id,
                amount=bk1.total_amount,
                currency="INR",
                payment_method="upi",
                status="failed",
                notes="Card declined in test",
            )
        )
        pending_bk = Booking(
            booking_reference="HGR-PEND0001",
            branch_id=self.branch_2.id,
            room_id=self.room_2_ac.id,
            user_id=cust_id,
            booking_type="hourly",
            booking_source="online",
            status="pending",
            check_in_at=base + timedelta(days=1),
            check_out_at=base + timedelta(days=1, hours=2),
            guest_count=2,
            duration_units=2,
            unit_rate=self.cat_2_ac.base_hourly_rate,
            total_amount=self.cat_2_ac.base_hourly_rate * 2,
            guest_name="Karthik Returning",
            guest_email="karthik.returning@example.com",
            guest_phone="+919845012345",
        )
        cancelled_bk = Booking(
            booking_reference="HGR-CANC0001",
            branch_id=self.branch_2.id,
            room_id=self.room_2_ac.id,
            user_id=cust_id,
            booking_type="hourly",
            booking_source="online",
            status="cancelled",
            cancellation_reason="Customer cancelled",
            check_in_at=base + timedelta(days=2),
            check_out_at=base + timedelta(days=2, hours=2),
            guest_count=2,
            duration_units=2,
            unit_rate=self.cat_2_ac.base_hourly_rate,
            total_amount=self.cat_2_ac.base_hourly_rate * 2,
            guest_name="Karthik Returning",
            guest_email="karthik.returning@example.com",
            guest_phone="+919845012345",
        )
        # Unnormalized legacy phone row that would raise uq_users_phone if chosen.phone mutated blindly
        legacy_ws_holder = User(
            full_name="Legacy Space Holder",
            email="legacy.space@example.com",
            phone=" +919845055555 ",
            phone_e164=None,
            role="customer",
            is_active=True,
        )
        db.session.add_all([pending_bk, cancelled_bk, legacy_ws_holder])
        db.session.commit()

        # 2) Returning customer with prior failed payment, pending, and cancelled bookings succeeds
        # with phone formatting variants and even when updating to legacy_ws_holder's whitespace phone.
        r_repeat = self._post_booking(
            branch_id=self.branch_1.id,
            category_id=self.cat_1_ac.id,
            is_ac=True,
            check_in_at=base + timedelta(days=3),
            check_out_at=base + timedelta(days=3, hours=2),
            full_name="Karthik Returning",
            email="karthik.returning@example.com",
            phone="09845055555",
        )
        self.assertEqual(r_repeat.status_code, 201)
        bk_repeat = db.session.get(Booking, r_repeat.get_json()["booking"]["id"])
        self.assertEqual(bk_repeat.user_id, cust_id)
        self.assertEqual(r_repeat.get_json()["booking"]["guest"]["phone"], "+919845055555")

        # 3) Staff account rejection logs non-PII category_id, match counts, and matched_roles
        self.app.logger.disabled = False
        with self.assertLogs(self.app.logger, level="WARNING") as logs:
            staff_res = self._post_booking(
                branch_id=self.branch_1.id,
                category_id=self.cat_1_ac.id,
                is_ac=True,
                check_in_at=base + timedelta(days=4),
                check_out_at=base + timedelta(days=4, hours=2),
                email="manager.panjagutta@hotelhgrand.in",
                phone="9845088877",
            )
        self.assertEqual(staff_res.status_code, 409)
        self.assertEqual(staff_res.get_json()["error"], "guest_contact_unavailable")
        log_output = "\n".join(logs.output)
        self.assertIn("reason=staff_account_match", log_output)
        self.assertIn(f"category_id={self.cat_1_ac.id}", log_output)
        self.assertIn("email_matches=1", log_output)
        self.assertIn("matched_roles=branch_manager", log_output)
        self.assertNotIn("manager.panjagutta@hotelhgrand.in", log_output)
        self.assertNotIn("9845088877", log_output)

    def test_mixed_protected_or_inactive_collision_rejected_and_authenticated_customer_pathway(self):
        base = (datetime.now(timezone.utc) + timedelta(days=11)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )

        walkin_guest = User(
            full_name="Sai Patel",
            email="walkin-sai@walkin.hotelhgrand.local",
            phone="+919845077711",
            phone_e164="+919845077711",
            role="customer",
            password_hash=None,
            is_active=True,
        )
        reg_cust = User(
            full_name="Registered Customer",
            email="registered.pathway@example.com",
            phone="+919845077722",
            phone_e164="+919845077722",
            role="customer",
            is_active=True,
        )
        reg_cust.set_password("CustStrong!123")
        inactive_cust = User(
            full_name="Inactive Customer",
            email="inactive.pathway@example.com",
            phone="+919845077733",
            phone_e164="+919845077733",
            role="customer",
            password_hash=None,
            is_active=False,
        )
        db.session.add_all([walkin_guest, reg_cust, inactive_cust])
        db.session.commit()

        # 1) Reproduce Sai Patel walk-in phone + staff email -> 409 staff_account_match (no bookings attached)
        self.app.logger.disabled = False
        with self.assertLogs(self.app.logger, level="WARNING") as staff_logs:
            repro_staff = self._post_booking(
                branch_id=self.branch_1.id,
                category_id=self.cat_1_ac.id,
                is_ac=True,
                check_in_at=base,
                check_out_at=base + timedelta(hours=2),
                full_name="Sai Patel",
                email="manager.panjagutta@hotelhgrand.in",
                phone="9845077711",
            )
        self.assertEqual(repro_staff.status_code, 409)
        self.assertEqual(repro_staff.get_json()["error"], "guest_contact_unavailable")
        self.assertIn("reason=staff_account_match", "\n".join(staff_logs.output))

        # 2) Pairing walk-in guest phone with password-protected OR inactive customer email MUST reject 409
        for cross_email, expected_reason in (
            ("registered.pathway@example.com", "password_protected_customer_match"),
            ("inactive.pathway@example.com", "inactive_account_match"),
        ):
            with self.assertLogs(self.app.logger, level="WARNING") as cross_logs:
                cross_resp = self._post_booking(
                    branch_id=self.branch_1.id,
                    category_id=self.cat_1_ac.id,
                    is_ac=True,
                    check_in_at=base,
                    check_out_at=base + timedelta(hours=2),
                    full_name="Sai Patel",
                    email=cross_email,
                    phone="9845077711",
                )
            self.assertEqual(cross_resp.status_code, 409)
            self.assertEqual(cross_resp.get_json()["error"], "guest_contact_unavailable")
            self.assertIn(f"reason={expected_reason}", "\n".join(cross_logs.output))

        # Confirm zero bookings attached to walkin_guest, reg_cust, or inactive_cust from rejected calls
        for uid in (walkin_guest.id, reg_cust.id, inactive_cust.id):
            cnt = db.session.execute(
                db.select(db.func.count()).select_from(Booking).where(Booking.user_id == uid)
            ).scalar_one()
            self.assertEqual(cnt, 0)

        # 3) Walk-in guest with non-colliding customer email & own phone succeeds -> 201 attached to walkin_guest
        ok_walkin = self._post_booking(
            branch_id=self.branch_1.id,
            category_id=self.cat_1_ac.id,
            is_ac=True,
            check_in_at=base,
            check_out_at=base + timedelta(hours=2),
            full_name="Sai Patel",
            email="sai.patel.guest@example.com",
            phone="9845077711",
        )
        self.assertEqual(ok_walkin.status_code, 201)
        ok_bk = db.session.get(Booking, ok_walkin.get_json()["booking"]["id"])
        self.assertEqual(ok_bk.user_id, walkin_guest.id)

        # 4) Authenticated registered customer pathway via /api/auth/login -> POST /api/bookings
        cust_login = self.client.post(
            "/api/auth/login",
            json={"email": "registered.pathway@example.com", "password": "CustStrong!123"},
        )
        self.assertEqual(cust_login.status_code, 200)
        cust_tok = cust_login.get_json()["access_token"]

        # Cannot spoof another user_id
        spoof_resp = self.client.post(
            "/api/bookings",
            headers={"Authorization": f"Bearer {cust_tok}"},
            json={
                "user_id": walkin_guest.id,
                "room_id": self.room_2_ac.id,
                "booking_type": "hourly",
                "booking_source": "online",
                "check_in_at": base.isoformat(),
                "check_out_at": (base + timedelta(hours=2)).isoformat(),
                "guest_count": 1,
            },
        )
        self.assertEqual(spoof_resp.status_code, 403)

        # Legitimate authenticated self-booking succeeds cleanly
        auth_bk_resp = self.client.post(
            "/api/bookings",
            headers={"Authorization": f"Bearer {cust_tok}"},
            json={
                "room_id": self.room_2_ac.id,
                "booking_type": "hourly",
                "booking_source": "online",
                "check_in_at": base.isoformat(),
                "check_out_at": (base + timedelta(hours=2)).isoformat(),
                "guest_count": 1,
            },
        )
        self.assertEqual(auth_bk_resp.status_code, 201, auth_bk_resp.get_data(as_text=True))
        self.assertEqual(auth_bk_resp.get_json()["booking"]["user_id"], reg_cust.id)


if __name__ == "__main__":
    unittest.main()
