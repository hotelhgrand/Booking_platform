import sys
import unittest
import uuid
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
from app.models import Branch, Room, RoomCategory, User


@event.listens_for(Engine, "connect")
def _enable_sqlite_fk(dbapi_connection, connection_record):
    if dbapi_connection.__class__.__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


class TestReceptionistPortalRBACAndWorkflow(unittest.TestCase):
    """Verify Receptionist (branch_manager) portal RBAC, walk-in/offline flows, and Owner preservation."""

    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "SECRET_KEY": "test-flask-secret-key-at-least-32-bytes-long",
                "JWT_SECRET_KEY": "test-jwt-secret-key-at-least-32-bytes-long",
                "AUTH_RATE_LIMIT_ENABLED": False,
                "OPERATIONS_RATE_LIMIT_ENABLED": False,
            }
        )
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.b1 = Branch(
            name="Hastinapuram",
            code="HGR-HYD-01",
            city="Hyderabad",
            country="India",
            phone="+91-9848000001",
            is_active=True,
        )
        self.b2 = Branch(
            name="Panjagutta",
            code="HGR-HYD-02",
            city="Hyderabad",
            country="India",
            phone="+91-9848000002",
            is_active=True,
        )
        db.session.add_all([self.b1, self.b2])
        db.session.flush()

        self.cat_b1 = RoomCategory(
            branch_id=self.b1.id,
            name="Standard",
            base_hourly_rate=Decimal("600.00"),
            base_full_day_rate=Decimal("1800.00"),
            max_occupancy=4,
            min_booking_hours=1,
            is_active=True,
        )
        self.cat_b2 = RoomCategory(
            branch_id=self.b2.id,
            name="Standard",
            base_hourly_rate=Decimal("650.00"),
            base_full_day_rate=Decimal("1900.00"),
            max_occupancy=4,
            min_booking_hours=1,
            is_active=True,
        )
        db.session.add_all([self.cat_b1, self.cat_b2])
        db.session.flush()

        self.r_101 = Room(
            branch_id=self.b1.id,
            category_id=self.cat_b1.id,
            room_number="101",
            floor=1,
            status="available",
            is_active=True,
            is_ac=True,
        )
        self.r_201 = Room(
            branch_id=self.b2.id,
            category_id=self.cat_b2.id,
            room_number="201",
            floor=2,
            status="available",
            is_active=True,
            is_ac=True,
        )
        db.session.add_all([self.r_101, self.r_201])

        self.owner = User(
            full_name="Owner Admin",
            email="owner@hotelhgrand.in",
            role="owner",
            is_active=True,
        )
        self.owner.set_password("OwnerPass!123")

        self.rec1 = User(
            full_name="Hastinapuram Receptionist",
            email="rec1@hotelhgrand.in",
            role="branch_manager",
            branch_id=self.b1.id,
            is_active=True,
        )
        self.rec1.set_password("ReceptionistPass!123")

        self.cust = User(
            full_name="Kiran Rao",
            email="kiran@example.com",
            phone="+919800011223",
            phone_e164="+919800011223",
            role="customer",
            is_active=True,
        )
        self.cust.set_password("GuestPass!123")

        db.session.add_all([self.owner, self.rec1, self.cust])
        db.session.commit()

        self.owner_tok = self._login("owner@hotelhgrand.in", "OwnerPass!123")
        self.rec1_tok = self._login("rec1@hotelhgrand.in", "ReceptionistPass!123")

    def tearDown(self):
        db.session.remove()
        db.engine.dispose()
        self.ctx.pop()

    def _login(self, email: str, password: str) -> str:
        res = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(res.status_code, 200, res.get_json())
        return res.get_json()["access_token"]

    def _auth(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def test_receptionist_cannot_access_owner_payroll_finance_or_admin_apis(self):
        me_res = self.client.get("/api/auth/me", headers=self._auth(self.rec1_tok))
        self.assertEqual(me_res.status_code, 200)
        self.assertEqual(me_res.get_json()["user"]["role"], "branch_manager")

        denied_gets = [
            "/api/team/meta",
            "/api/team/employees",
            "/api/team/salary-payments",
            "/api/team/summary?pay_period=2026-12",
            "/api/finance/summary",
            "/api/finance/expenses",
            "/api/expenses",
            "/api/reports/expenses",
            "/api/reports/profit-loss",
            "/api/auth/branch-managers",
            "/api/auth/owner/settings",
        ]
        for path in denied_gets:
            res = self.client.get(path, headers=self._auth(self.rec1_tok))
            self.assertEqual(res.status_code, 403, f"Expected 403 for receptionist on GET {path}")

        denied_posts = [
            ("/api/team/employees", {"full_name": "Test"}),
            ("/api/team/salary-payments", {"amount": 5000}),
            ("/api/finance/expenses", {"expense_name": "Test", "amount": 100}),
            ("/api/branches", {"name": "New Branch", "code": "HGR-NEW"}),
        ]
        for path, payload in denied_posts:
            res = self.client.post(path, headers=self._auth(self.rec1_tok), json=payload)
            self.assertEqual(res.status_code, 403, f"Expected 403 for receptionist on POST {path}")

        # Owner retains access
        for path in ("/api/team/employees", "/api/finance/summary", "/api/expenses", "/api/auth/branch-managers"):
            res = self.client.get(path, headers=self._auth(self.owner_tok))
            self.assertEqual(res.status_code, 200, f"Expected 200 for owner on GET {path}")

    def test_receptionist_walkin_offline_housekeeping_and_branch_isolation(self):
        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        slot1_in = (now + timedelta(hours=1)).isoformat()
        slot1_out = (now + timedelta(hours=3)).isoformat()
        slot2_in = (now + timedelta(hours=5)).isoformat()
        slot2_out = (now + timedelta(hours=7)).isoformat()

        # Walk-in booking
        walkin_res = self.client.post(
            "/api/bookings",
            headers=self._auth(self.rec1_tok),
            json={
                "user_id": self.cust.id,
                "branch_id": self.b1.id,
                "room_id": self.r_101.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": slot1_in,
                "check_out_at": slot1_out,
                "guest_count": 2,
            },
        )
        self.assertEqual(walkin_res.status_code, 201, walkin_res.get_json())
        walkin_booking = walkin_res.get_json()["booking"]
        self.assertEqual(walkin_booking["booking_source"], "walk_in")

        # Offline booking
        offline_res = self.client.post(
            "/api/bookings",
            headers=self._auth(self.rec1_tok),
            json={
                "user_id": self.cust.id,
                "branch_id": self.b1.id,
                "room_id": self.r_101.id,
                "booking_type": "hourly",
                "booking_source": "offline",
                "check_in_at": slot2_in,
                "check_out_at": slot2_out,
                "guest_count": 1,
            },
        )
        self.assertEqual(offline_res.status_code, 201, offline_res.get_json())
        self.assertEqual(offline_res.get_json()["booking"]["booking_source"], "offline")

        # Cross-branch booking blocked
        cross_res = self.client.post(
            "/api/bookings",
            headers=self._auth(self.rec1_tok),
            json={
                "user_id": self.cust.id,
                "branch_id": self.b2.id,
                "room_id": self.r_201.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": slot1_in,
                "check_out_at": slot1_out,
                "guest_count": 1,
            },
        )
        self.assertEqual(cross_res.status_code, 403)

        # Housekeeping status transition: mark cleaning -> available for own branch only
        clean_res = self.client.patch(
            f"/api/rooms/{self.r_101.id}/status",
            headers=self._auth(self.rec1_tok),
            json={"status": "cleaning"},
        )
        self.assertEqual(clean_res.status_code, 200)
        avail_res = self.client.patch(
            f"/api/rooms/{self.r_101.id}/status",
            headers=self._auth(self.rec1_tok),
            json={"status": "available"},
        )
        self.assertEqual(avail_res.status_code, 200)
        self.assertEqual(avail_res.get_json()["room"]["status"], "available")

        cross_room_res = self.client.patch(
            f"/api/rooms/{self.r_201.id}/status",
            headers=self._auth(self.rec1_tok),
            json={"status": "available"},
        )
        self.assertEqual(cross_room_res.status_code, 403)

    def test_phone_only_customer_registration_duplicate_prevention_and_bookings(self):
        # Register new guest using only full_name and mobile number (no email)
        reg_res = self.client.post(
            "/api/customers",
            headers=self._auth(self.rec1_tok),
            json={
                "full_name": "Raju Sharma",
                "phone": "9876501234",
                "phone_country": "IN",
            },
        )
        self.assertEqual(reg_res.status_code, 201, reg_res.get_json())
        created = reg_res.get_json()["customer"]
        self.assertEqual(created["full_name"], "Raju Sharma")
        self.assertEqual(created["phone"], "+919876501234")
        self.assertTrue(created["email"].endswith("@walkin.hotelhgrand.local"))

        # Duplicate mobile registration is rejected cleanly (409) and phone lookup returns same record
        dup_res = self.client.post(
            "/api/customers",
            headers=self._auth(self.rec1_tok),
            json={
                "full_name": "Duplicate Attempt",
                "phone": "+91 98765 01234",
            },
        )
        self.assertEqual(dup_res.status_code, 409)

        lookup_res = self.client.get(
            "/api/customers/lookup-phone?phone=9876501234&phone_country=IN",
            headers=self._auth(self.rec1_tok),
        )
        self.assertEqual(lookup_res.status_code, 200)
        self.assertEqual(lookup_res.get_json()["customer"]["id"], created["id"])

        # Newly registered customer can immediately complete both walk-in and offline bookings
        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        for idx, source in enumerate(("walk_in", "offline"), start=1):
            slot_in = (now + timedelta(hours=idx * 4)).isoformat()
            slot_out = (now + timedelta(hours=idx * 4 + 2)).isoformat()
            bk_res = self.client.post(
                "/api/bookings",
                headers=self._auth(self.rec1_tok),
                json={
                    "user_id": created["id"],
                    "branch_id": self.b1.id,
                    "room_id": self.r_101.id,
                    "booking_type": "hourly",
                    "booking_source": source,
                    "check_in_at": slot_in,
                    "check_out_at": slot_out,
                    "guest_count": 2,
                },
            )
            self.assertEqual(bk_res.status_code, 201, bk_res.get_json())
            self.assertEqual(bk_res.get_json()["booking"]["booking_source"], source)

    def test_initial_payment_amounts_statuses_subsequent_collection_and_idempotency(self):
        from app.models import Booking, Payment

        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        hdrs = self._auth(self.rec1_tok)

        # 1. Zero payment -> Unpaid, no Payment row created
        s1_in = (now + timedelta(hours=2)).isoformat()
        s1_out = (now + timedelta(hours=4)).isoformat()  # 2h * 600 = 1200
        zero_res = self.client.post(
            "/api/bookings",
            headers=hdrs,
            json={
                "user_id": self.cust.id,
                "branch_id": self.b1.id,
                "room_id": self.r_101.id,
                "booking_type": "hourly",
                "booking_source": "offline",
                "check_in_at": s1_in,
                "check_out_at": s1_out,
                "guest_count": 1,
                "initial_payment": {"payment_method": "cash", "amount_paid": 0},
            },
        )
        self.assertEqual(zero_res.status_code, 201, zero_res.get_json())
        z_body = zero_res.get_json()
        self.assertNotIn("payment", z_body)
        self.assertEqual(z_body["booking"]["payment_status"], "unpaid")
        self.assertEqual(float(z_body["booking"]["paid_amount"]), 0.0)
        self.assertEqual(float(z_body["booking"]["outstanding_balance"]), 1200.0)
        self.assertEqual(
            db.session.execute(
                db.select(Payment).where(Payment.booking_id == z_body["booking"]["id"])
            ).scalars().all(),
            [],
        )

        # 2. Negative payment rejected cleanly (400) without creating booking
        neg_res = self.client.post(
            "/api/bookings",
            headers=hdrs,
            json={
                "user_id": self.cust.id,
                "branch_id": self.b1.id,
                "room_id": self.r_101.id,
                "booking_type": "hourly",
                "booking_source": "offline",
                "check_in_at": (now + timedelta(hours=10)).isoformat(),
                "check_out_at": (now + timedelta(hours=12)).isoformat(),
                "guest_count": 1,
                "initial_payment": {"payment_method": "cash", "amount_paid": -50},
            },
        )
        self.assertEqual(neg_res.status_code, 400)

        # 3. Overpayment rejected cleanly (409) and rolls back booking + payment atomically
        s_over_in = (now + timedelta(hours=14)).isoformat()
        s_over_out = (now + timedelta(hours=16)).isoformat()
        over_res = self.client.post(
            "/api/bookings",
            headers=hdrs,
            json={
                "user_id": self.cust.id,
                "branch_id": self.b1.id,
                "room_id": self.r_101.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": s_over_in,
                "check_out_at": s_over_out,
                "guest_count": 1,
                "initial_payment": {"payment_method": "upi", "amount_paid": 2500},
            },
        )
        self.assertEqual(over_res.status_code, 409)
        self.assertEqual(over_res.get_json()["error"], "overpayment")

        # 4. Partial payment (300 of 1200) with Idempotency-Key -> Partially Paid + 1 payment + staff tag
        s2_in = (now + timedelta(hours=6)).isoformat()
        s2_out = (now + timedelta(hours=8)).isoformat()
        partial_payload = {
            "user_id": self.cust.id,
            "branch_id": self.b1.id,
            "room_id": self.r_101.id,
            "booking_type": "hourly",
            "booking_source": "offline",
            "check_in_at": s2_in,
            "check_out_at": s2_out,
            "guest_count": 1,
            "confirm": True,
            "initial_payment": {
                "payment_method": "upi",
                "amount_paid": 300,
                "transaction_reference": "UTR-OFFLINE-300",
                "notes": "Desk advance",
            },
        }
        idem = "22222222-3333-4444-8555-666666666666"
        p_res = self.client.post(
            "/api/bookings",
            headers={**hdrs, "Idempotency-Key": idem},
            json=partial_payload,
        )
        self.assertEqual(p_res.status_code, 201, p_res.get_json())
        p_body = p_res.get_json()
        self.assertEqual(p_body["booking"]["payment_status"], "partially_paid")
        self.assertEqual(float(p_body["booking"]["paid_amount"]), 300.0)
        self.assertEqual(float(p_body["booking"]["outstanding_balance"]), 900.0)
        self.assertEqual(p_body["payment"]["payment_method"], "upi")
        self.assertEqual(p_body["payment"]["branch_id"], self.b1.id)
        self.assertIn(f"Collected by staff #{self.rec1.id}", p_body["payment"]["notes"])

        # Duplicate click/retry with same Idempotency-Key replays original without creating 2nd payment
        replay_res = self.client.post(
            "/api/bookings",
            headers={**hdrs, "Idempotency-Key": idem},
            json=partial_payload,
        )
        self.assertEqual(replay_res.status_code, 200)
        self.assertTrue(replay_res.get_json()["idempotent_replay"])
        self.assertEqual(replay_res.get_json()["booking"]["id"], p_body["booking"]["id"])
        self.assertEqual(
            len(
                db.session.execute(
                    db.select(Payment).where(Payment.booking_id == p_body["booking"]["id"])
                ).scalars().all()
            ),
            1,
        )

        # Mismatched initial payment under same Idempotency-Key is rejected
        mismatch_res = self.client.post(
            "/api/bookings",
            headers={**hdrs, "Idempotency-Key": idem},
            json={
                **partial_payload,
                "initial_payment": {"payment_method": "cash", "amount_paid": 600},
            },
        )
        self.assertEqual(mismatch_res.status_code, 409)

        # 5. Subsequent balance collection (500 + 400) completes Paid status & preserves history
        pay2_res = self.client.post(
            "/api/payments",
            headers=hdrs,
            json={
                "booking_id": p_body["booking"]["id"],
                "payment_method": "card",
                "amount": 500,
                "status": "completed",
            },
        )
        self.assertEqual(pay2_res.status_code, 201)

        pay3_res = self.client.post(
            "/api/payments",
            headers=hdrs,
            json={
                "booking_id": p_body["booking"]["id"],
                "payment_method": "bank_transfer",
                "amount": 400,
                "status": "completed",
            },
        )
        self.assertEqual(pay3_res.status_code, 201)

        history_res = self.client.get(
            f"/api/bookings/{p_body['booking']['id']}/payments",
            headers=hdrs,
        )
        self.assertEqual(history_res.status_code, 200)
        hist_json = history_res.get_json()
        self.assertEqual(len(hist_json["payments"]), 3)
        self.assertEqual(float(hist_json["paid_amount"]), 1200.0)
        self.assertEqual(float(hist_json["outstanding_balance"]), 0.0)
        bk_after = self.client.get(f"/api/bookings/{p_body['booking']['id']}", headers=hdrs).get_json()["booking"]
        self.assertEqual(bk_after["payment_status"], "paid")

        # 6. Full payment on creation -> Paid directly
        s3_in = (now + timedelta(hours=18)).isoformat()
        s3_out = (now + timedelta(hours=20)).isoformat()
        full_res = self.client.post(
            "/api/bookings",
            headers=hdrs,
            json={
                "user_id": self.cust.id,
                "branch_id": self.b1.id,
                "room_id": self.r_101.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": s3_in,
                "check_out_at": s3_out,
                "guest_count": 1,
                "initial_payment": {"payment_method": "cash", "amount_paid": 1200},
            },
        )
        self.assertEqual(full_res.status_code, 201, full_res.get_json())
        self.assertEqual(full_res.get_json()["booking"]["payment_status"], "paid")
        self.assertEqual(float(full_res.get_json()["booking"]["outstanding_balance"]), 0.0)
        self.assertIsNotNone(db.session.get(Booking, full_res.get_json()["booking"]["id"]))

    def test_availability_query_count_and_weekday_pricing_parity(self):
        from urllib.parse import quote
        from sqlalchemy import event
        from app.models import BranchPricingRule

        # Add 25 extra rooms plus package & weekday pricing rules to verify no N+1 query scaling
        extra_rooms = [
            Room(
                branch_id=self.b1.id,
                category_id=self.cat_b1.id,
                room_number=f"1{idx:02d}",
                floor=1,
                status="available",
                is_active=True,
                is_ac=True,
            )
            for idx in range(10, 35)
        ]
        db.session.add_all(extra_rooms)

        ci = (datetime.now(timezone.utc) + timedelta(days=2)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        co = ci + timedelta(hours=2)
        ist_weekday = (ci + timedelta(hours=5, minutes=30)).weekday()
        db.session.add_all(
            [
                BranchPricingRule(
                    branch_id=self.b1.id,
                    category_id=self.cat_b1.id,
                    is_ac=True,
                    duration_hours=2,
                    weekday=None,
                    package_price=Decimal("799.00"),
                    included_occupancy=2,
                    extra_person_fee=Decimal("300.00"),
                    max_occupancy=4,
                    is_active=True,
                ),
                BranchPricingRule(
                    branch_id=self.b1.id,
                    category_id=self.cat_b1.id,
                    is_ac=True,
                    duration_hours=2,
                    weekday=ist_weekday,
                    package_price=Decimal("699.00"),
                    included_occupancy=2,
                    extra_person_fee=Decimal("300.00"),
                    max_occupancy=4,
                    special_name="Weekday Offer",
                    is_active=True,
                ),
            ]
        )
        db.session.commit()

        queries = []

        def _capture_query(conn, cursor, statement, parameters, context, executemany):
            queries.append(statement)

        event.listen(db.engine, "before_cursor_execute", _capture_query)
        try:
            res = self.client.get(
                f"/api/rooms/availability?branch_id={self.b1.id}&booking_type=hourly"
                f"&check_in_at={quote(ci.isoformat())}&check_out_at={quote(co.isoformat())}&guest_count=3",
                headers=self._auth(self.rec1_tok),
            )
            pub_res = self.client.get(
                f"/api/public/availability?branch_id={self.b1.id}&booking_type=hourly"
                f"&check_in_at={quote(ci.isoformat())}&check_out_at={quote(co.isoformat())}&guest_count=3"
            )
            cat_res = self.client.get(
                f"/api/public/categories?branch_id={self.b1.id}&booking_type=hourly"
                f"&check_in_at={quote(ci.isoformat())}&check_out_at={quote(co.isoformat())}&guest_count=3"
            )
        finally:
            event.remove(db.engine, "before_cursor_execute", _capture_query)

        self.assertEqual(res.status_code, 200, res.get_json())
        body = res.get_json()
        self.assertEqual(body["available_count"], 26)
        self.assertEqual(float(body["available_rooms"][0]["estimated_total"]), 999.0)
        self.assertEqual(body["available_rooms"][0]["applied_offer"], "Weekday Offer")
        self.assertEqual(pub_res.status_code, 200, pub_res.get_json())
        self.assertEqual(pub_res.get_json()["available_count"], 26)
        self.assertEqual(cat_res.status_code, 200, cat_res.get_json())

        # Bounded query count across all 3 endpoints combined (no 26x N+1 pricing queries)
        bpr_queries = [q for q in queries if "branch_pricing_rules" in q.lower()]
        self.assertLessEqual(len(bpr_queries), 3, f"Unexpected N+1 pricing queries: {len(bpr_queries)}")

    def test_walkin_customer_validation_duplicates_inline_guest_and_rollback(self):
        from app.models import Booking

        hdrs = self._auth(self.rec1_tok)
        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        ci = (now + timedelta(hours=2)).isoformat()
        co = (now + timedelta(hours=4)).isoformat()

        # 1. Invalid name/phone/email rejected cleanly with 400
        for bad in (
            {"full_name": "", "phone": "9876543210", "phone_country": "IN"},
            {"full_name": "Bad Phone", "phone": "123", "phone_country": "IN"},
            {"full_name": "Bad Email", "phone": "9876543210", "phone_country": "IN", "email": "not-valid"},
        ):
            r = self.client.post("/api/customers", headers=hdrs, json=bad)
            self.assertEqual(r.status_code, 400, r.get_json())

        # 2. Missing customer profile in POST /api/bookings rejected cleanly
        miss_bk = self.client.post(
            "/api/bookings",
            headers=hdrs,
            json={
                "branch_id": self.b1.id,
                "room_id": self.r_101.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": ci,
                "check_out_at": co,
                "guest_count": 1,
            },
        )
        self.assertEqual(miss_bk.status_code, 400)
        self.assertEqual(miss_bk.get_json()["error"], "validation_error")

        # 3. Unknown user_id rejected with 404
        unknown_bk = self.client.post(
            "/api/bookings",
            headers=hdrs,
            json={
                "user_id": 999999,
                "branch_id": self.b1.id,
                "room_id": self.r_101.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": ci,
                "check_out_at": co,
                "guest_count": 1,
            },
        )
        self.assertEqual(unknown_bk.status_code, 404)

        # 4. Duplicate email (case-insensitive) rejected cleanly with duplicate_email (409)
        dup_email = self.client.post(
            "/api/customers",
            headers=hdrs,
            json={
                "full_name": "Dup Email Test",
                "phone": "9800099999",
                "phone_country": "IN",
                "email": "  KIRAN@EXAMPLE.COM ",
            },
        )
        self.assertEqual(dup_email.status_code, 409)
        self.assertEqual(dup_email.get_json()["error"], "duplicate_email")

        # 5. Inline guest booking by receptionist for existing password-protected customer (self.cust) succeeds
        inline_res = self.client.post(
            "/api/bookings",
            headers=hdrs,
            json={
                "guest": {
                    "full_name": "Kiran Rao",
                    "email": "kiran@example.com",
                    "phone": "+919800011223",
                },
                "branch_id": self.b1.id,
                "room_id": self.r_101.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": ci,
                "check_out_at": co,
                "guest_count": 1,
            },
        )
        self.assertEqual(inline_res.status_code, 201, inline_res.get_json())
        self.assertEqual(inline_res.get_json()["booking"]["user_id"], self.cust.id)
        self.assertEqual(inline_res.get_json()["booking"]["booking_source"], "walk_in")

        # 6. Transaction rollback: failing overpayment on inline new guest leaves 0 new bookings & 0 new customers
        users_before = db.session.execute(db.select(User)).scalars().all()
        bookings_before = db.session.execute(db.select(Booking)).scalars().all()
        fail_res = self.client.post(
            "/api/bookings",
            headers=hdrs,
            json={
                "guest": {
                    "full_name": "Rollback Guest",
                    "email": "rollback.guest@example.com",
                    "phone": "+919800055566",
                },
                "branch_id": self.b1.id,
                "room_id": self.r_101.id,
                "booking_type": "hourly",
                "booking_source": "offline",
                "check_in_at": (now + timedelta(hours=6)).isoformat(),
                "check_out_at": (now + timedelta(hours=8)).isoformat(),
                "guest_count": 1,
                "initial_payment": {"payment_method": "cash", "amount_paid": 9999},
            },
        )
        self.assertEqual(fail_res.status_code, 409)
        self.assertEqual(fail_res.get_json()["error"], "overpayment")
        self.assertEqual(len(db.session.execute(db.select(User)).scalars().all()), len(users_before))
        self.assertEqual(len(db.session.execute(db.select(Booking)).scalars().all()), len(bookings_before))

    def test_receptionist_customer_all_five_resolution_cases(self):
        hdrs = self._auth(self.rec1_tok)
        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        ci = (now + timedelta(hours=10)).isoformat()
        co = (now + timedelta(hours=12)).isoformat()

        # Give branch manager a personal phone to verify staff-phone collision protection too
        staff_with_phone = User(
            full_name="Staff Contact Mgr",
            email="staff.contact@gmail.com",
            phone="+919845000099",
            phone_e164="+919845000099",
            role="branch_manager",
            branch_id=self.b2.id,
            is_active=True,
        )
        staff_with_phone.set_password("StaffStrong!123")
        db.session.add(staff_with_phone)
        db.session.commit()

        # Case 1: New customer with unique phone/email -> 201 + booking 201
        new_c = self.client.post(
            "/api/customers",
            headers=hdrs,
            json={
                "full_name": "Unique Guest",
                "phone": "9845011199",
                "phone_country": "IN",
                "email": "unique.guest@example.com",
            },
        )
        self.assertEqual(new_c.status_code, 201, new_c.get_json())
        new_cid = new_c.get_json()["customer"]["id"]
        bk_new = self.client.post(
            "/api/bookings",
            headers=hdrs,
            json={
                "user_id": new_cid,
                "branch_id": self.b1.id,
                "room_id": self.r_101.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": ci,
                "check_out_at": co,
                "guest_count": 1,
            },
        )
        self.assertEqual(bk_new.status_code, 201, bk_new.get_json())

        # Case 2: Existing customer retrieved by lookup-phone & reused for second booking
        lookup_existing = self.client.get(
            "/api/customers/lookup-phone?phone=9845011199&phone_country=IN",
            headers=hdrs,
        )
        self.assertEqual(lookup_existing.status_code, 200)
        self.assertEqual(lookup_existing.get_json()["customer"]["id"], new_cid)
        bk_existing = self.client.post(
            "/api/bookings",
            headers=hdrs,
            json={
                "user_id": new_cid,
                "branch_id": self.b1.id,
                "room_id": self.r_101.id,
                "booking_type": "hourly",
                "booking_source": "offline",
                "check_in_at": (now + timedelta(hours=14)).isoformat(),
                "check_out_at": (now + timedelta(hours=16)).isoformat(),
                "guest_count": 1,
            },
        )
        self.assertEqual(bk_existing.status_code, 201, bk_existing.get_json())

        # Case 3: Contact matching staff account is isolated from customer lookup, cannot create dup, cannot bind booking
        staff_lookup = self.client.get(
            "/api/customers/lookup-phone?phone=9845000099&phone_country=IN",
            headers=hdrs,
        )
        self.assertEqual(staff_lookup.status_code, 200)
        self.assertIsNone(staff_lookup.get_json()["customer"])

        staff_search = self.client.get("/api/customers?q=staff.contact@gmail.com", headers=hdrs)
        self.assertEqual(staff_search.status_code, 200)
        self.assertEqual(staff_search.get_json()["customers"], [])

        staff_dup_email = self.client.post(
            "/api/customers",
            headers=hdrs,
            json={"full_name": "Guest Using Staff Email", "phone": "9845088811", "phone_country": "IN", "email": "staff.contact@gmail.com"},
        )
        self.assertEqual(staff_dup_email.status_code, 409)
        self.assertEqual(staff_dup_email.get_json()["error"], "duplicate_email")

        staff_dup_phone = self.client.post(
            "/api/customers",
            headers=hdrs,
            json={"full_name": "Guest Using Staff Phone", "phone": "9845000099", "phone_country": "IN", "email": "other.guest@example.com"},
        )
        self.assertEqual(staff_dup_phone.status_code, 409)
        self.assertEqual(staff_dup_phone.get_json()["error"], "duplicate_phone")

        staff_uid_bk = self.client.post(
            "/api/bookings",
            headers=hdrs,
            json={
                "user_id": staff_with_phone.id,
                "branch_id": self.b1.id,
                "room_id": self.r_101.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": (now + timedelta(hours=18)).isoformat(),
                "check_out_at": (now + timedelta(hours=20)).isoformat(),
                "guest_count": 1,
            },
        )
        self.assertEqual(staff_uid_bk.status_code, 400)

        staff_inline_bk = self.client.post(
            "/api/bookings",
            headers=hdrs,
            json={
                "guest": {"full_name": "Staff Email Guest", "email": "staff.contact@gmail.com", "phone": "+919845088811"},
                "branch_id": self.b1.id,
                "room_id": self.r_101.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": (now + timedelta(hours=18)).isoformat(),
                "check_out_at": (now + timedelta(hours=20)).isoformat(),
                "guest_count": 1,
            },
        )
        self.assertEqual(staff_inline_bk.status_code, 409)
        self.assertEqual(staff_inline_bk.get_json()["error"], "guest_contact_unavailable")

        # Case 4: Existing password-protected customer works via user_id AND inline guest without losing password
        orig_pwd_hash = self.cust.password_hash
        pwd_lookup = self.client.get(
            "/api/customers/lookup-phone?phone=9800011223&phone_country=IN",
            headers=hdrs,
        )
        self.assertEqual(pwd_lookup.status_code, 200)
        self.assertEqual(pwd_lookup.get_json()["customer"]["id"], self.cust.id)
        bk_pwd_uid = self.client.post(
            "/api/bookings",
            headers=hdrs,
            json={
                "user_id": self.cust.id,
                "branch_id": self.b1.id,
                "room_id": self.r_101.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": (now + timedelta(hours=18)).isoformat(),
                "check_out_at": (now + timedelta(hours=20)).isoformat(),
                "guest_count": 1,
            },
        )
        self.assertEqual(bk_pwd_uid.status_code, 201, bk_pwd_uid.get_json())
        db.session.refresh(self.cust)
        self.assertEqual(self.cust.password_hash, orig_pwd_hash)

        # Case 5: Invalid customer info rejected cleanly with 400
        bad_res = self.client.post(
            "/api/customers",
            headers=hdrs,
            json={"full_name": "A", "phone": "not-a-phone", "email": "bad"},
        )
        self.assertEqual(bad_res.status_code, 400)

    def test_staff_booking_idempotency_without_branch_id_and_conflict(self):
        """POST /api/bookings with Idempotency-Key and omitted branch_id resolves room branch cleanly."""
        hdrs = self._auth(self.rec1_tok)
        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        idem_key = str(uuid.uuid4())
        payload = {
            "user_id": self.cust.id,
            "room_id": self.r_101.id,
            "booking_type": "hourly",
            "booking_source": "walk_in",
            "check_in_at": (now + timedelta(hours=22)).isoformat(),
            "check_out_at": (now + timedelta(hours=24)).isoformat(),
            "guest_count": 1,
            "initial_payment": {"amount_paid": 1200, "payment_method": "cash"},
        }
        first = self.client.post(
            "/api/bookings",
            headers={**hdrs, "Idempotency-Key": idem_key},
            json=payload,
        )
        self.assertEqual(first.status_code, 201, first.get_json())
        ref = first.get_json()["booking"]["booking_reference"]

        replay = self.client.post(
            "/api/bookings",
            headers={**hdrs, "Idempotency-Key": idem_key},
            json=payload,
        )
        self.assertEqual(replay.status_code, 200, replay.get_json())
        self.assertEqual(replay.get_json()["booking"]["booking_reference"], ref)
        self.assertTrue(replay.get_json()["idempotent_replay"])

        conflict = self.client.post(
            "/api/bookings",
            headers={**hdrs, "Idempotency-Key": str(uuid.uuid4())},
            json=payload,
        )
        self.assertEqual(conflict.status_code, 409, conflict.get_json())


if __name__ == "__main__":
    unittest.main(verbosity=2)
