import hashlib
import hmac
import io
import json
import os
import sys
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from flask_migrate import downgrade, upgrade
from sqlalchemy import inspect as sa_inspect, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.extensions import db
from app.models import (
    AdminAuditLog,
    Booking,
    Branch,
    BranchPricingRule,
    CustomerFeedback,
    DashboardNotification,
    Expense,
    Payment,
    PaymentAttempt,
    PaymentWebhookEvent,
    Room,
    RoomCategory,
    User,
)
from app.services.payment_gateway import RazorpayAdapter
from app.services.booking_service import (
    PROPERTY_TIMEZONE,
    _is_user_uniqueness_integrity_error,
    cancel_expired_unpaid_bookings,
)
from app.services.production_pricing_seed import seed_approved_production_pricing_core

_PG_TEST_URL = (os.getenv("PG_TEST_DATABASE_URL") or "").strip()
_MIGRATIONS_DIR = str(BACKEND_DIR / "migrations")


class _FakeHTTPResponse:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self._body = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _razorpay_checkout_sig(secret: str, order_id: str, payment_id: str) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        f"{order_id}|{payment_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _razorpay_webhook_sig(secret: str, raw_body: bytes) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()


def _future_ist_weekday_utc(target_weekday: int, hour_ist: int = 14) -> datetime:
    """Return a future UTC datetime whose Asia/Kolkata weekday matches target_weekday (0=Mon..6=Sun)."""
    now_ist = datetime.now(PROPERTY_TIMEZONE).replace(
        hour=hour_ist, minute=0, second=0, microsecond=0
    )
    delta_days = (target_weekday - now_ist.weekday()) % 7
    if delta_days == 0:
        delta_days = 7
    return (now_ist + timedelta(days=delta_days)).astimezone(timezone.utc)


def _pg_app_config(*, rate_limits: bool = False) -> dict:
    return {
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": _PG_TEST_URL,
        "SECRET_KEY": "pg-integration-test-secret-key-at-least-32-bytes",
        "JWT_SECRET_KEY": "pg-integration-jwt-secret-key-at-least-32-bytes",
        "ONLINE_PAYMENTS_ENABLED": True,
        "RAZORPAY_ENVIRONMENT": "test",
        "RAZORPAY_LIVE_MODE_APPROVED": False,
        "RAZORPAY_KEY_ID": "rzp_test_HotelHGrandPG",
        "RAZORPAY_KEY_SECRET": "rzp_test_pg_secret_123456",
        "RAZORPAY_WEBHOOK_SECRET": "rzp_pg_webhook_secret_7890",
        "RAZORPAY_USE_UNIQUE_RECEIPT": True,
        "PUBLIC_BOOKING_RATE_LIMIT_ENABLED": rate_limits,
        "PUBLIC_PAYMENT_RATE_LIMIT_ENABLED": rate_limits,
        "PUBLIC_DISCOVERY_RATE_LIMIT_ENABLED": rate_limits,
        "PUBLIC_GUEST_READ_RATE_LIMIT_ENABLED": rate_limits,
        "PUBLIC_GUEST_CANCEL_RATE_LIMIT_ENABLED": rate_limits,
        "PUBLIC_GUEST_FEEDBACK_RATE_LIMIT_ENABLED": rate_limits,
        "OPERATIONS_RATE_LIMIT_ENABLED": rate_limits,
        "AUTH_RATE_LIMIT_ENABLED": rate_limits,
        "OWNER_SETTINGS_RATE_LIMIT_ENABLED": rate_limits,
    }


@unittest.skipUnless(
    bool(_PG_TEST_URL),
    "PG_TEST_DATABASE_URL is not set; skipping real PostgreSQL integration tests.",
)
class PostgreSQLIntegrationTestCase(unittest.TestCase):
    """End-to-end integration tests executed against a real disposable PostgreSQL 16 instance."""

    @classmethod
    def setUpClass(cls):
        cls.app = create_app(_pg_app_config())
        with cls.app.app_context():
            cls._reset_schema_and_replay_migrations()

    @classmethod
    def tearDownClass(cls):
        with cls.app.app_context():
            db.session.remove()
            db.engine.dispose()

    @classmethod
    def _reset_schema_and_replay_migrations(cls):
        db.session.remove()
        db.session.execute(text("DROP SCHEMA public CASCADE"))
        db.session.execute(text("CREATE SCHEMA public"))
        db.session.commit()
        upgrade(directory=_MIGRATIONS_DIR, revision="head")

    def setUp(self):
        with self.app.app_context():
            db.session.remove()
            db.session.execute(
                text(
                    "TRUNCATE TABLE "
                    "admin_audit_logs, customer_feedbacks, dashboard_notifications, payment_webhook_events, "
                    "payment_attempts, payments, booking_idempotency_records, bookings, "
                    "expenses, pricing_audit_logs, branch_pricing_rules, rooms, "
                    "room_categories, token_blocklist, users, branches "
                    "RESTART IDENTITY CASCADE"
                )
            )
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()

    @classmethod
    def _build_mock_razorpay_adapter(cls, *, order_id: str, payment_id: str, amount_paise: int) -> RazorpayAdapter:
        def _mock_urlopen(req, timeout=10):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url.endswith("/orders"):
                sent = json.loads(req.data.decode("utf-8"))
                return _FakeHTTPResponse(
                    {
                        "id": order_id,
                        "entity": "order",
                        "amount": sent["amount"],
                        "currency": sent["currency"],
                        "receipt": sent["receipt"],
                        "status": "created",
                    }
                )
            if url.endswith(f"/payments/{payment_id}"):
                return _FakeHTTPResponse(
                    {
                        "id": payment_id,
                        "entity": "payment",
                        "order_id": order_id,
                        "amount": amount_paise,
                        "currency": "INR",
                        "status": "captured",
                        "captured": True,
                        "method": "upi",
                    }
                )
            raise AssertionError(f"Unexpected HTTP call in mock: {url}")

        return RazorpayAdapter(
            key_id="rzp_test_HotelHGrandPG",
            key_secret="rzp_test_pg_secret_123456",
            webhook_secret="rzp_pg_webhook_secret_7890",
            environment="test",
            live_mode_approved=False,
            unique_receipt=True,
            urlopen_fn=_mock_urlopen,
        )

    def _login(self, client, email: str, password: str, expected_role: str | None = None) -> str:
        payload = {"email": email, "password": password}
        if expected_role is not None:
            payload["expected_role"] = expected_role
        resp = client.post("/api/auth/login", json=payload)
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        return resp.get_json()["access_token"]

    def _seed_standard_setup(self):
        owner = User(
            full_name="Owner User",
            email="owner@hotelhgrand.in",
            phone="+919900000001",
            phone_e164="+919900000001",
            role="owner",
            is_active=True,
        )
        owner.set_password("StrongOwnerPass!2026")
        b1 = Branch(
            name="Hastinapuram",
            code="HGR-HYD-01",
            city="Hyderabad",
            state="Telangana",
            country="India",
            phone="+91-40-40001001",
            is_active=True,
        )
        b2 = Branch(
            name="Panjagutta",
            code="HGR-HYD-02",
            city="Hyderabad",
            state="Telangana",
            country="India",
            phone="+91-40-40001002",
            is_active=True,
        )
        db.session.add_all([owner, b1, b2])
        db.session.flush()

        mgr1 = User(
            full_name="Manager One",
            email="mgr1@hotelhgrand.in",
            phone="+919900000002",
            phone_e164="+919900000002",
            role="branch_manager",
            branch_id=b1.id,
            branch=b1,
            is_active=True,
        )
        mgr1.set_password("StrongMgrPass!2026")

        c1 = RoomCategory(branch_id=b1.id, branch=b1, name="Standard", max_occupancy=4, is_active=True)
        c2 = RoomCategory(branch_id=b2.id, branch=b2, name="Standard", max_occupancy=4, is_active=True)
        db.session.add_all([mgr1, c1, c2])
        db.session.flush()

        r1_non_ac = Room(branch=b1, category=c1, room_number="101", is_ac=False, is_active=True)
        r1_ac = Room(branch=b1, category=c1, room_number="201", is_ac=True, is_active=True)
        r2_non_ac = Room(branch=b2, category=c2, room_number="101", is_ac=False, is_active=True)
        db.session.add_all([r1_non_ac, r1_ac, r2_non_ac])
        db.session.commit()

        seed_approved_production_pricing_core(db.session.connection())
        db.session.commit()
        return {
            "owner": owner,
            "mgr1": mgr1,
            "b1": b1,
            "b2": b2,
            "c1": c1,
            "c2": c2,
            "r1_non_ac": r1_non_ac,
            "r1_ac": r1_ac,
            "r2_non_ac": r2_non_ac,
        }

    def test_01_full_alembic_replay_schema_and_functional_index_roundtrip(self):
        with self.app.app_context():
            self._reset_schema_and_replay_migrations()

            rev = db.session.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            self.assertEqual(rev, "c9f1a4b7d208")

            insp = sa_inspect(db.engine)
            self.assertEqual(insp.dialect.name, "postgresql")
            tables = set(insp.get_table_names())
            expected_tables = {
                "admin_audit_logs",
                "alembic_version",
                "booking_idempotency_records",
                "bookings",
                "branch_pricing_rules",
                "branch_staff",
                "branches",
                "customer_feedbacks",
                "dashboard_notifications",
                "expenses",
                "hotel_media_assets",
                "owner_invitations",
                "payment_attempts",
                "payment_webhook_events",
                "payments",
                "pricing_audit_logs",
                "promotional_offers",
                "room_categories",
                "rooms",
                "smtp_settings",
                "staff_attendance",
                "staff_salary_payments",
                "token_blocklist",
                "users",
            }
            self.assertEqual(tables, expected_tables)

            pg_indexes = set(
                db.session.execute(
                    text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")
                ).scalars().all()
            )
            for idx_name in (
                "uq_users_email_lower",
                "uq_branches_code_upper",
                "uq_room_categories_branch_name_lower",
                "uq_rooms_branch_room_number_lower",
            ):
                self.assertIn(idx_name, pg_indexes)

            # Verify downgrade removes functional indexes cleanly and re-upgrade restores them
            db.session.remove()
            downgrade(directory=_MIGRATIONS_DIR, revision="f8c2d9a14e70")
            self.assertEqual(
                db.session.execute(text("SELECT version_num FROM alembic_version")).scalar_one(),
                "f8c2d9a14e70",
            )
            after_down = set(
                db.session.execute(
                    text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")
                ).scalars().all()
            )
            self.assertNotIn("uq_users_email_lower", after_down)

            db.session.remove()
            upgrade(directory=_MIGRATIONS_DIR, revision="head")
            self.assertEqual(
                db.session.execute(text("SELECT version_num FROM alembic_version")).scalar_one(),
                "c9f1a4b7d208",
            )

    def test_02_case_insensitive_functional_unique_indexes_reject_variants(self):
        with self.app.app_context():
            data = self._seed_standard_setup()

            # 1. LOWER(users.email)
            with self.assertRaises(IntegrityError) as user_ctx:
                db.session.execute(
                    text(
                        "INSERT INTO users (full_name, email, role, is_active, token_version, created_at, updated_at) "
                        "VALUES ('Dup Owner', 'OWNER@HotelHGrand.in', 'customer', true, 1, NOW(), NOW())"
                    )
                )
                db.session.commit()
            db.session.rollback()
            self.assertTrue(_is_user_uniqueness_integrity_error(user_ctx.exception))

            # 2. UPPER(branches.code)
            with self.assertRaises(IntegrityError):
                db.session.execute(
                    text(
                        "INSERT INTO branches (name, code, city, country, phone, is_active, created_at, updated_at) "
                        "VALUES ('Other', 'hgr-hyd-01', 'Hyderabad', 'India', '+91-40-40009999', true, NOW(), NOW())"
                    )
                )
                db.session.commit()
            db.session.rollback()

            # 3. LOWER(room_categories.name) scoped by branch_id
            with self.assertRaises(IntegrityError):
                db.session.execute(
                    text(
                        "INSERT INTO room_categories (branch_id, name, max_occupancy, min_booking_hours, is_active, created_at, updated_at) "
                        "VALUES (:bid, 'standard', 4, 1, true, NOW(), NOW())"
                    ),
                    {"bid": data["b1"].id},
                )
                db.session.commit()
            db.session.rollback()

            # 4. LOWER(rooms.room_number) scoped by branch_id:
            # Insert '101A' first, then '101a' must fail in same branch, while '101A' succeeds in branch 2
            db.session.execute(
                text(
                    "INSERT INTO rooms (branch_id, category_id, room_number, status, is_active, is_ac, created_at, updated_at) "
                    "VALUES (:bid, :cid, '101A', 'available', true, true, NOW(), NOW())"
                ),
                {"bid": data["b1"].id, "cid": data["c1"].id},
            )
            db.session.commit()
            with self.assertRaises(IntegrityError):
                db.session.execute(
                    text(
                        "INSERT INTO rooms (branch_id, category_id, room_number, status, is_active, is_ac, created_at, updated_at) "
                        "VALUES (:bid, :cid, '101a', 'available', true, true, NOW(), NOW())"
                    ),
                    {"bid": data["b1"].id, "cid": data["c1"].id},
                )
                db.session.commit()
            db.session.rollback()

            db.session.execute(
                text(
                    "INSERT INTO rooms (branch_id, category_id, room_number, status, is_active, is_ac, created_at, updated_at) "
                    "VALUES (:bid, :cid, '101A', 'available', true, true, NOW(), NOW())"
                ),
                {"bid": data["b2"].id, "cid": data["c2"].id},
            )
            db.session.commit()

    def test_03_inventory_ist_weekday_offers_auth_and_branch_isolation(self):
        client = self.app.test_client()
        with self.app.app_context():
            data = self._seed_standard_setup()
            b1_id = data["b1"].id
            b2_id = data["b2"].id
            c1_id = data["c1"].id

        # Monday 1-hour Non-AC Offer (Rs 99) + Thursday 2-hour Non-AC Offer (Rs 299) + extra person Rs 300
        mon_in = _future_ist_weekday_utc(0, 14)
        mon_out = mon_in + timedelta(hours=1)
        thu_in = _future_ist_weekday_utc(3, 14)
        thu_out = thu_in + timedelta(hours=2)

        avail_mon = client.get(
            f"/api/public/availability?branch_id={b1_id}&category_id={c1_id}&is_ac=false&booking_type=hourly"
            f"&check_in_at={mon_in.isoformat().replace('+', '%2B')}"
            f"&check_out_at={mon_out.isoformat().replace('+', '%2B')}&guest_count=3"
        )
        self.assertEqual(avail_mon.status_code, 200, avail_mon.get_data(as_text=True))
        mon_json = avail_mon.get_json()
        self.assertEqual(len(mon_json["available_rooms"]), 1)
        # Base 99 + 1 extra person (300) = 399
        self.assertEqual(mon_json["available_rooms"][0]["estimated_total"], 399.0)

        # Public category-first discovery must never expose physical room_number
        cats_resp = client.get(f"/api/public/categories?branch_id={b1_id}")
        self.assertEqual(cats_resp.status_code, 200)
        self.assertNotIn("room_number", json.dumps(cats_resp.get_json()))

        avail_thu = client.get(
            f"/api/public/availability?branch_id={b1_id}&category_id={c1_id}&is_ac=false&booking_type=hourly"
            f"&check_in_at={thu_in.isoformat().replace('+', '%2B')}"
            f"&check_out_at={thu_out.isoformat().replace('+', '%2B')}&guest_count=2"
        )
        self.assertEqual(avail_thu.status_code, 200)
        self.assertEqual(avail_thu.get_json()["available_rooms"][0]["estimated_total"], 299.0)

        # Staff auth, branch isolation, JWT logout revocation
        mgr_token = self._login(client, "mgr1@hotelhgrand.in", "StrongMgrPass!2026", "branch_manager")
        mgr_headers = {"Authorization": f"Bearer {mgr_token}"}

        own_summary = client.get(f"/api/rooms/inventory-summary?branch_id={b1_id}", headers=mgr_headers)
        self.assertEqual(own_summary.status_code, 200)
        other_branch = client.get(f"/api/rooms/inventory-summary?branch_id={b2_id}", headers=mgr_headers)
        self.assertEqual(other_branch.status_code, 403)

        logout_resp = client.post("/api/auth/logout", headers=mgr_headers)
        self.assertEqual(logout_resp.status_code, 200)
        revoked_resp = client.get("/api/auth/me", headers=mgr_headers)
        self.assertEqual(revoked_resp.status_code, 401)

    def test_04_booking_idempotency_checkin_checkout_and_feedback(self):
        client = self.app.test_client()
        with self.app.app_context():
            data = self._seed_standard_setup()
            b1_id = data["b1"].id
            c1_id = data["c1"].id

        ci = _future_ist_weekday_utc(1, 15)  # Tuesday 2h standard Non-AC = 599
        co = ci + timedelta(hours=2)
        idem_key = str(uuid.uuid4())
        payload = {
            "branch_id": b1_id,
            "category_id": c1_id,
            "is_ac": False,
            "booking_type": "hourly",
            "check_in_at": ci.isoformat(),
            "check_out_at": co.isoformat(),
            "guest_count": 2,
            "full_name": "PG Guest One",
            "email": "pg-guest-1@example.com",
            "phone": "+919876543210",
            "special_requests": "Quiet room",
        }
        create_resp = client.post(
            "/api/public/bookings",
            json=payload,
            headers={"Idempotency-Key": idem_key},
        )
        self.assertEqual(create_resp.status_code, 201, create_resp.get_data(as_text=True))
        created = create_resp.get_json()
        booking_ref = created["booking"]["booking_reference"]
        booking_id = created["booking"]["id"]
        guest_token = created["guest_token"]
        self.assertNotIn("room_number", created["booking"])
        self.assertTrue(created["booking"]["check_in_at"].endswith("+00:00"))
        self.assertEqual(created["booking"]["total_amount"], 599.0)

        # Replay with identical payload -> 200 idempotent_replay
        replay_resp = client.post(
            "/api/public/bookings",
            json=payload,
            headers={"Idempotency-Key": idem_key},
        )
        self.assertEqual(replay_resp.status_code, 200)
        self.assertTrue(replay_resp.get_json()["idempotent_replay"])

        # Same Idempotency-Key with modified payload -> 409
        bad_replay = client.post(
            "/api/public/bookings",
            json={**payload, "guest_count": 3},
            headers={"Idempotency-Key": idem_key},
        )
        self.assertEqual(bad_replay.status_code, 409)

        # Feedback rejected before checkout
        pre_fb = client.post(
            f"/api/public/bookings/{booking_ref}/feedback",
            json={"rating": 5, "comment": "Too early"},
            headers={"X-Guest-Token": guest_token},
        )
        self.assertEqual(pre_fb.status_code, 409)

        # Complete verified online payment before check-in (online bookings start pending)
        fake_order_id = "order_PGTest04_001"
        fake_payment_id = "pay_PGTest04_001"
        self.app.config["PAYMENT_GATEWAY_ADAPTER_OVERRIDE"] = self._build_mock_razorpay_adapter(
            order_id=fake_order_id,
            payment_id=fake_payment_id,
            amount_paise=59900,
        )
        try:
            ord_resp = client.post(
                f"/api/public/bookings/{booking_ref}/payments/order",
                json={},
                headers={
                    "X-Guest-Token": guest_token,
                    "Idempotency-Key": str(uuid.uuid4()),
                },
            )
            self.assertEqual(ord_resp.status_code, 201, ord_resp.get_data(as_text=True))
            ver_resp = client.post(
                f"/api/public/bookings/{booking_ref}/payments/verify",
                json={
                    "razorpay_order_id": fake_order_id,
                    "razorpay_payment_id": fake_payment_id,
                    "razorpay_signature": _razorpay_checkout_sig(
                        "rzp_test_pg_secret_123456",
                        fake_order_id,
                        fake_payment_id,
                    ),
                },
                headers={"X-Guest-Token": guest_token},
            )
            self.assertEqual(ver_resp.status_code, 200, ver_resp.get_data(as_text=True))
            self.assertEqual(ver_resp.get_json()["booking_status"], "confirmed")
        finally:
            self.app.config.pop("PAYMENT_GATEWAY_ADAPTER_OVERRIDE", None)

        # Staff check-in & check-out
        owner_token = self._login(client, "owner@hotelhgrand.in", "StrongOwnerPass!2026", "owner")
        owner_headers = {"Authorization": f"Bearer {owner_token}"}
        ci_resp = client.patch(f"/api/bookings/{booking_id}/check-in", json={}, headers=owner_headers)
        self.assertEqual(ci_resp.status_code, 200, ci_resp.get_data(as_text=True))
        co_resp = client.patch(f"/api/bookings/{booking_id}/check-out", json={}, headers=owner_headers)
        self.assertEqual(co_resp.status_code, 200, co_resp.get_data(as_text=True))

        # Invalid rating rejected
        bad_rating = client.post(
            f"/api/public/bookings/{booking_ref}/feedback",
            json={"rating": 6, "comment": "Out of range"},
            headers={"X-Guest-Token": guest_token},
        )
        self.assertEqual(bad_rating.status_code, 400)

        # Valid feedback succeeds, duplicate rejected, owner summary hides email/phone
        ok_fb = client.post(
            f"/api/public/bookings/{booking_ref}/feedback",
            json={"rating": 5, "comment": "Excellent PG stay"},
            headers={"X-Guest-Token": guest_token},
        )
        self.assertEqual(ok_fb.status_code, 201, ok_fb.get_data(as_text=True))

        dup_fb = client.post(
            f"/api/public/bookings/{booking_ref}/feedback",
            json={"rating": 4, "comment": "Duplicate"},
            headers={"X-Guest-Token": guest_token},
        )
        self.assertEqual(dup_fb.status_code, 409)

        owner_fb = client.get("/api/feedback", headers=owner_headers)
        self.assertEqual(owner_fb.status_code, 200)
        fb_item = owner_fb.get_json()["feedback"][0]
        self.assertEqual(fb_item["rating"], 5)
        self.assertNotIn("email", fb_item)
        self.assertNotIn("phone", fb_item)
        self.assertNotIn("guest_email", fb_item)
        self.assertNotIn("guest_phone", fb_item)

    def test_05_concurrent_booking_double_allocation_protection(self):
        with self.app.app_context():
            data = self._seed_standard_setup()
            b1_id = data["b1"].id
            c1_id = data["c1"].id
            # Single Non-AC room (101) exists in b1/c1; 6 threads will race for it
            ci = _future_ist_weekday_utc(2, 16)
            co = ci + timedelta(hours=2)

        worker_count = 6
        barrier = threading.Barrier(worker_count)

        def _book_worker(idx: int) -> tuple[int, dict]:
            barrier.wait(timeout=15)
            local_client = self.app.test_client()
            resp = local_client.post(
                "/api/public/bookings",
                json={
                    "branch_id": b1_id,
                    "category_id": c1_id,
                    "is_ac": False,
                    "booking_type": "hourly",
                    "check_in_at": ci.isoformat(),
                    "check_out_at": co.isoformat(),
                    "guest_count": 2,
                    "full_name": f"Race Guest {idx}",
                    "email": f"race-guest-{idx}@example.com",
                    "phone": f"+9198765432{10 + idx}",
                },
                headers={"Idempotency-Key": str(uuid.uuid4())},
            )
            return resp.status_code, resp.get_json()

        with ThreadPoolExecutor(max_workers=worker_count) as pool:
            results = list(pool.map(_book_worker, range(worker_count)))

        statuses = [code for code, _ in results]
        self.assertEqual(statuses.count(201), 1, f"Expected exactly 1 winner, got {results}")
        self.assertEqual(statuses.count(409), worker_count - 1, f"Expected 409 conflicts, got {results}")

        with self.app.app_context():
            total_bookings = db.session.execute(db.select(db.func.count(Booking.id))).scalar_one()
            self.assertEqual(total_bookings, 1)

    def test_06_razorpay_test_mode_webhook_idempotency_and_late_payment(self):
        client = self.app.test_client()
        with self.app.app_context():
            data = self._seed_standard_setup()
            b1_id = data["b1"].id
            c1_id = data["c1"].id

        ci = _future_ist_weekday_utc(4, 14)  # Friday 2h Non-AC = 599
        co = ci + timedelta(hours=2)
        b_resp = client.post(
            "/api/public/bookings",
            json={
                "branch_id": b1_id,
                "category_id": c1_id,
                "is_ac": False,
                "booking_type": "hourly",
                "check_in_at": ci.isoformat(),
                "check_out_at": co.isoformat(),
                "guest_count": 2,
                "full_name": "Pay Guest",
                "email": "pay-guest@example.com",
                "phone": "+919876543299",
            },
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        self.assertEqual(b_resp.status_code, 201)
        booking_ref = b_resp.get_json()["booking"]["booking_reference"]
        guest_token = b_resp.get_json()["guest_token"]

        fake_order_id = "order_PGTest000001"
        fake_payment_id = "pay_PGTest000001"
        self.app.config["PAYMENT_GATEWAY_ADAPTER_OVERRIDE"] = self._build_mock_razorpay_adapter(
            order_id=fake_order_id,
            payment_id=fake_payment_id,
            amount_paise=59900,
        )
        try:
            ord_resp = client.post(
                f"/api/public/bookings/{booking_ref}/payments/order",
                json={},
                headers={
                    "X-Guest-Token": guest_token,
                    "Idempotency-Key": str(uuid.uuid4()),
                },
            )
            self.assertEqual(ord_resp.status_code, 201, ord_resp.get_data(as_text=True))

            sig = _razorpay_checkout_sig("rzp_test_pg_secret_123456", fake_order_id, fake_payment_id)
            ver_resp = client.post(
                f"/api/public/bookings/{booking_ref}/payments/verify",
                json={
                    "razorpay_order_id": fake_order_id,
                    "razorpay_payment_id": fake_payment_id,
                    "razorpay_signature": sig,
                },
                headers={"X-Guest-Token": guest_token},
            )
            self.assertEqual(ver_resp.status_code, 200, ver_resp.get_data(as_text=True))
            self.assertEqual(ver_resp.get_json()["payment_status"], "paid")
        finally:
            self.app.config.pop("PAYMENT_GATEWAY_ADAPTER_OVERRIDE", None)

        # Duplicate webhook event idempotency on PG
        wh_payload = json.dumps(
            {
                "event": "payment.captured",
                "payload": {
                    "payment": {
                        "entity": {
                            "id": fake_payment_id,
                            "order_id": fake_order_id,
                            "amount": 59900,
                            "currency": "INR",
                            "status": "captured",
                            "captured": True,
                            "method": "upi",
                        }
                    }
                },
            }
        ).encode("utf-8")
        wh_sig = _razorpay_webhook_sig("rzp_pg_webhook_secret_7890", wh_payload)
        wh_headers = {
            "X-Razorpay-Signature": wh_sig,
            "X-Razorpay-Event-Id": "evt_pg_test_001",
            "Content-Type": "application/json",
        }
        wh1 = client.post("/api/webhooks/payments/razorpay", data=wh_payload, headers=wh_headers)
        self.assertEqual(wh1.status_code, 200, wh1.get_data(as_text=True))
        wh2 = client.post("/api/webhooks/payments/razorpay", data=wh_payload, headers=wh_headers)
        self.assertEqual(wh2.status_code, 200)
        self.assertEqual(wh2.get_json()["status"], "duplicate_ignored")

        # Late payment after unpaid auto-cancellation must flag investigation and not reactivate booking
        with self.app.app_context():
            b2 = db.session.execute(db.select(Branch).where(Branch.code == "HGR-HYD-02")).scalar_one()
            r2 = db.session.execute(db.select(Room).where(Room.branch_id == b2.id)).scalar_one()
            late_user = User(
                full_name="Late Guest",
                email="late-guest@example.com",
                phone="+919876543288",
                phone_e164="+919876543288",
                role="customer",
            )
            db.session.add(late_user)
            db.session.flush()

            past_ci = datetime.now(timezone.utc) - timedelta(minutes=45)
            late_booking = Booking(
                booking_reference="HGR-LATE-PG-01",
                branch_id=b2.id,
                room_id=r2.id,
                user_id=late_user.id,
                booking_type="hourly",
                booking_source="online",
                status="confirmed",
                check_in_at=past_ci,
                check_out_at=past_ci + timedelta(hours=2),
                guest_count=2,
                duration_units=2,
                unit_rate=Decimal("599.00"),
                total_amount=Decimal("599.00"),
                guest_name="Late Guest",
                guest_email="late-guest@example.com",
                guest_phone="+919876543288",
            )
            db.session.add(late_booking)
            db.session.flush()
            late_attempt = PaymentAttempt(
                booking_id=late_booking.id,
                attempt_reference="ATT-PG-LATE-01",
                provider="razorpay",
                gateway_order_id="order_PGLate01",
                idempotency_key="idem-pg-late-01",
                amount_paise=59900,
                currency="INR",
                attempt_status="pending",
                active_slot_booking_id=late_booking.id,
            )
            db.session.add(late_attempt)
            db.session.commit()

            cancel_summary = cancel_expired_unpaid_bookings(grace_minutes=30)
            self.assertEqual(cancel_summary["cancelled_count"], 1)

        late_wh_body = json.dumps(
            {
                "event": "payment.captured",
                "payload": {
                    "payment": {
                        "entity": {
                            "id": "pay_PGLate01",
                            "order_id": "order_PGLate01",
                            "amount": 59900,
                            "currency": "INR",
                            "status": "captured",
                            "captured": True,
                            "method": "card",
                        }
                    }
                },
            }
        ).encode("utf-8")
        late_wh_resp = client.post(
            "/api/webhooks/payments/razorpay",
            data=late_wh_body,
            headers={
                "X-Razorpay-Signature": _razorpay_webhook_sig("rzp_pg_webhook_secret_7890", late_wh_body),
                "X-Razorpay-Event-Id": "evt_pg_late_001",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(late_wh_resp.status_code, 200, late_wh_resp.get_data(as_text=True))

        with self.app.app_context():
            refreshed = db.session.execute(
                db.select(Booking).where(Booking.booking_reference == "HGR-LATE-PG-01")
            ).scalar_one()
            self.assertEqual(refreshed.status, "cancelled")
            late_pmt = db.session.execute(
                db.select(Payment).where(Payment.booking_id == refreshed.id)
            ).scalar_one()
            self.assertTrue(late_pmt.post_cancellation)
            self.assertTrue(late_pmt.requires_investigation)
            self.assertEqual(late_pmt.investigation_status, "late_payment_review")

    def test_07_expenses_reports_rollback_and_sequence_synchronization(self):
        client = self.app.test_client()
        with self.app.app_context():
            data = self._seed_standard_setup()
            b1_id = data["b1"].id

        owner_token = self._login(client, "owner@hotelhgrand.in", "StrongOwnerPass!2026", "owner")
        owner_headers = {"Authorization": f"Bearer {owner_token}"}

        today_ist = datetime.now(PROPERTY_TIMEZONE).date().isoformat()
        exp1 = client.post(
            "/api/expenses",
            json={
                "expense_name": "Laundry Service",
                "category": "Housekeeping",
                "expense_type": "branch",
                "branch_id": b1_id,
                "amount": 1200,
                "expense_date": today_ist,
            },
            headers=owner_headers,
        )
        self.assertEqual(exp1.status_code, 201, exp1.get_data(as_text=True))

        exp2 = client.post(
            "/api/expenses",
            json={
                "expense_name": "Cloud Hosting",
                "category": "Other",
                "expense_type": "company_wide",
                "amount": 800,
                "expense_date": today_ist,
            },
            headers=owner_headers,
        )
        self.assertEqual(exp2.status_code, 201, exp2.get_data(as_text=True))

        pl_resp = client.get("/api/reports/profit-loss", headers=owner_headers)
        self.assertEqual(pl_resp.status_code, 200, pl_resp.get_data(as_text=True))
        self.assertEqual(pl_resp.get_json()["summary"]["total_expenses"], 2000.0)

        # Rollback verification & explicit-ID sequence synchronization (e.g. baseline migration with gaps)
        with self.app.app_context():
            with self.assertRaises((IntegrityError, ProgrammingError)) as chk_ctx:
                db.session.execute(
                    text(
                        "INSERT INTO expenses (expense_name, category, expense_type, branch_id, amount, expense_date, created_by, created_at, updated_at) "
                        "VALUES ('Bad', 'Other', 'company_wide', :bid, 100, CURRENT_DATE, 1, NOW(), NOW())"
                    ),
                    {"bid": b1_id},
                )
                db.session.commit()
            self.assertIn("ck_expenses_type_branch_assignment", str(chk_ctx.exception))
            db.session.rollback()
            # Ensure session remains usable after PG rollback
            self.assertEqual(db.session.execute(text("SELECT COUNT(*) FROM expenses")).scalar_one(), 2)

            # Simulate explicit primary-key import with gap (like MySQL rooms up to ID=320)
            b1 = db.session.get(Branch, b1_id)
            c1 = db.session.execute(db.select(RoomCategory).where(RoomCategory.branch_id == b1_id)).scalar_one()
            db.session.execute(
                text(
                    "INSERT INTO rooms (id, branch_id, category_id, room_number, status, is_active, is_ac, created_at, updated_at) "
                    "VALUES (320, :bid, :cid, '320', 'available', true, true, NOW(), NOW())"
                ),
                {"bid": b1.id, "cid": c1.id},
            )
            db.session.commit()

            # Sync sequence to MAX(id), mimicking Phase 5 data migration step
            db.session.execute(
                text("SELECT setval(pg_get_serial_sequence('rooms', 'id'), COALESCE((SELECT MAX(id) FROM rooms), 1), true)")
            )
            db.session.commit()

            next_room = Room(branch_id=b1.id, category_id=c1.id, room_number="321", is_ac=True)
            db.session.add(next_room)
            db.session.commit()
            self.assertEqual(next_room.id, 321)

    def test_08_rls_policies_enforce_anon_manager_and_owner_isolation(self):
        with self.app.app_context():
            data = self._seed_standard_setup()
            owner = data["owner"]
            mgr1 = data["mgr1"]
            b1 = data["b1"]
            b2 = data["b2"]

            owner_sub = str(uuid.uuid4())
            mgr1_sub = str(uuid.uuid4())
            cust_sub = str(uuid.uuid4())
            owner.supabase_user_id = owner_sub
            mgr1.supabase_user_id = mgr1_sub

            cust = User(
                full_name="RLS Customer",
                email="rlscust@example.com",
                phone="+919800000101",
                phone_e164="+919800000101",
                role="customer",
                supabase_user_id=cust_sub,
                is_active=True,
            )
            db.session.add(cust)
            db.session.flush()

            b1_booking = Booking(
                booking_reference="HGR-RLS-01",
                branch_id=b1.id,
                room_id=data["r1_non_ac"].id,
                user_id=cust.id,
                booking_type="hourly",
                booking_source="walk_in",
                status="confirmed",
                check_in_at=datetime.now(timezone.utc) + timedelta(hours=2),
                check_out_at=datetime.now(timezone.utc) + timedelta(hours=5),
                duration_units=3,
                guest_count=2,
                guest_name="RLS Guest One",
                guest_email="rls1@example.com",
                guest_phone="+919800000101",
                unit_rate=Decimal("233.00"),
                total_amount=Decimal("699.00"),
            )
            b2_booking = Booking(
                booking_reference="HGR-RLS-02",
                branch_id=b2.id,
                room_id=data["r2_non_ac"].id,
                user_id=owner.id,
                booking_type="hourly",
                booking_source="walk_in",
                status="confirmed",
                check_in_at=datetime.now(timezone.utc) + timedelta(hours=2),
                check_out_at=datetime.now(timezone.utc) + timedelta(hours=5),
                duration_units=3,
                guest_count=2,
                guest_name="RLS Guest Two",
                guest_email="rls2@example.com",
                guest_phone="+919800000102",
                unit_rate=Decimal("233.00"),
                total_amount=Decimal("699.00"),
            )
            exp = Expense(
                expense_name="RLS Expense",
                category="Electricity & Utilities",
                expense_type="branch",
                branch_id=b1.id,
                amount=Decimal("500.00"),
                expense_date=datetime.now(PROPERTY_TIMEZONE).date(),
                created_by=owner.id,
            )
            db.session.add_all([b1_booking, b2_booking, exp])
            db.session.commit()

            # Create a non-superuser role to exercise actual PostgreSQL RLS policies
            db.session.execute(
                text(
                    "DO $$ BEGIN "
                    "IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hhg_rls_tester') THEN "
                    "CREATE ROLE hhg_rls_tester NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE; "
                    "END IF; END $$;"
                )
            )
            db.session.execute(text("GRANT USAGE ON SCHEMA public TO hhg_rls_tester"))
            db.session.execute(
                text("GRANT SELECT ON public.branches, public.users, public.rooms, public.bookings, public.expenses TO hhg_rls_tester")
            )
            db.session.commit()

            try:
                # 1. Anonymous caller (no JWT sub): sees active catalog branches only, ZERO sensitive rows
                db.session.execute(text("SET LOCAL ROLE hhg_rls_tester"))
                db.session.execute(text("SELECT set_config('request.jwt.claim.sub', '', true)"))
                self.assertEqual(db.session.execute(text("SELECT COUNT(*) FROM public.branches")).scalar_one(), 2)
                self.assertEqual(db.session.execute(text("SELECT COUNT(*) FROM public.users")).scalar_one(), 0)
                self.assertEqual(db.session.execute(text("SELECT COUNT(*) FROM public.bookings")).scalar_one(), 0)
                self.assertEqual(db.session.execute(text("SELECT COUNT(*) FROM public.expenses")).scalar_one(), 0)
                db.session.rollback()

                # 2. Branch 1 Manager: sees own user row + Branch 1 booking/room only, ZERO Branch 2 or expenses
                db.session.execute(text("SET LOCAL ROLE hhg_rls_tester"))
                db.session.execute(text("SELECT set_config('request.jwt.claim.sub', :sub, true)"), {"sub": mgr1_sub})
                self.assertEqual(db.session.execute(text("SELECT COUNT(*) FROM public.users")).scalar_one(), 1)
                self.assertEqual(db.session.execute(text("SELECT COUNT(*) FROM public.bookings")).scalar_one(), 1)
                self.assertEqual(
                    db.session.execute(text("SELECT booking_reference FROM public.bookings")).scalar_one(),
                    "HGR-RLS-01",
                )
                self.assertEqual(db.session.execute(text("SELECT COUNT(*) FROM public.expenses")).scalar_one(), 0)
                db.session.rollback()

                # 2.5 Customer: sees only own user row & own booking, ZERO rooms or other bookings or expenses
                db.session.execute(text("SET LOCAL ROLE hhg_rls_tester"))
                db.session.execute(text("SELECT set_config('request.jwt.claim.sub', :sub, true)"), {"sub": cust_sub})
                self.assertEqual(db.session.execute(text("SELECT COUNT(*) FROM public.users")).scalar_one(), 1)
                self.assertEqual(db.session.execute(text("SELECT COUNT(*) FROM public.bookings")).scalar_one(), 1)
                self.assertEqual(db.session.execute(text("SELECT COUNT(*) FROM public.rooms")).scalar_one(), 0)
                self.assertEqual(db.session.execute(text("SELECT COUNT(*) FROM public.expenses")).scalar_one(), 0)
                db.session.rollback()

                # 3. Owner: sees all users, both branch bookings, and expenses
                db.session.execute(text("SET LOCAL ROLE hhg_rls_tester"))
                db.session.execute(text("SELECT set_config('request.jwt.claim.sub', :sub, true)"), {"sub": owner_sub})
                self.assertEqual(db.session.execute(text("SELECT COUNT(*) FROM public.bookings")).scalar_one(), 2)
                self.assertEqual(db.session.execute(text("SELECT COUNT(*) FROM public.expenses")).scalar_one(), 1)
                self.assertGreaterEqual(db.session.execute(text("SELECT COUNT(*) FROM public.users")).scalar_one(), 2)
                db.session.rollback()
            finally:
                db.session.rollback()
                db.session.execute(text("REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM hhg_rls_tester"))
                db.session.execute(text("REVOKE USAGE ON SCHEMA public FROM hhg_rls_tester"))
                db.session.execute(text("DROP ROLE IF EXISTS hhg_rls_tester"))
                db.session.commit()

    def test_09_turnaround_inventory_adjustment_extension_and_pg_locking(self):
        client = self.app.test_client()
        with self.app.app_context():
            data = self._seed_standard_setup()
            b1_id = data["b1"].id
            b2_id = data["b2"].id
            c1_id = data["c1"].id
            owner_id = data["owner"].id
            r1_non_ac_id = data["r1_non_ac"].id
            r1_ac_id = data["r1_ac"].id
            r2_non_ac_id = data["r2_non_ac"].id

            guest = User(
                full_name="PG Turnaround Guest",
                email="pg-turnaround@example.com",
                phone="+919800000201",
                phone_e164="+919800000201",
                role="customer",
                is_active=True,
            )
            db.session.add(guest)
            db.session.commit()
            guest_id = guest.id

        owner_token = self._login(client, "owner@hotelhgrand.in", "StrongOwnerPass!2026", "owner")
        mgr_token = self._login(client, "mgr1@hotelhgrand.in", "StrongMgrPass!2026", "branch_manager")
        owner_headers = {"Authorization": f"Bearer {owner_token}"}
        mgr_headers = {"Authorization": f"Bearer {mgr_token}"}

        # 1. RBAC on turnaround configuration (manager scoped to b1, owner updates b2)
        self.assertEqual(
            client.patch(
                f"/api/branches/{b2_id}/turnaround",
                json={"cleaning_buffer_minutes": 45},
                headers=mgr_headers,
            ).status_code,
            403,
        )
        self.assertEqual(
            client.patch(
                f"/api/branches/{b1_id}/turnaround",
                json={"cleaning_buffer_minutes": 30, "reason": "PG 30m turnaround"},
                headers=mgr_headers,
            ).status_code,
            200,
        )
        self.assertEqual(
            client.patch(
                f"/api/branches/{b2_id}/turnaround",
                json={"cleaning_buffer_minutes": 45, "reason": "PG owner turnaround"},
                headers=owner_headers,
            ).status_code,
            200,
        )

        # 2. 4 PM - 6 PM booking blocks before 6:30 PM, allows 6:30 PM
        mon_4pm = _future_ist_weekday_utc(0, 16)
        mon_6pm = mon_4pm + timedelta(hours=2)
        mon_615pm = mon_6pm + timedelta(minutes=15)
        mon_630pm = mon_6pm + timedelta(minutes=30)

        first_res = client.post(
            "/api/bookings",
            headers=mgr_headers,
            json={
                "user_id": guest_id,
                "room_id": r1_ac_id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": mon_4pm.isoformat(),
                "check_out_at": mon_6pm.isoformat(),
                "guest_count": 2,
                "confirm": True,
            },
        )
        self.assertEqual(first_res.status_code, 201, first_res.get_data(as_text=True))

        blocked_615 = client.post(
            "/api/bookings",
            headers=mgr_headers,
            json={
                "user_id": guest_id,
                "room_id": r1_ac_id,
                "booking_type": "hourly",
                "booking_source": "offline",
                "check_in_at": mon_615pm.isoformat(),
                "check_out_at": (mon_615pm + timedelta(hours=2)).isoformat(),
                "guest_count": 1,
            },
        )
        self.assertEqual(blocked_615.status_code, 409)

        allowed_630 = client.post(
            "/api/bookings",
            headers=mgr_headers,
            json={
                "user_id": guest_id,
                "room_id": r1_ac_id,
                "booking_type": "hourly",
                "booking_source": "offline",
                "check_in_at": mon_630pm.isoformat(),
                "check_out_at": (mon_630pm + timedelta(hours=2)).isoformat(),
                "guest_count": 1,
            },
        )
        self.assertEqual(allowed_630.status_code, 201, allowed_630.get_data(as_text=True))

        # 3. Inventory adjustment cannot override reservations or restore occupied/cleaning rooms
        self.assertEqual(
            client.post(
                "/api/rooms/inventory/adjust",
                headers=mgr_headers,
                json={
                    "branch_id": b1_id,
                    "category_id": c1_id,
                    "room_ids": [r1_ac_id],
                    "action": "block",
                    "status": "maintenance",
                },
            ).status_code,
            409,
        )
        self.assertEqual(
            client.post(
                "/api/rooms/inventory/adjust",
                headers=mgr_headers,
                json={
                    "branch_id": b1_id,
                    "category_id": c1_id,
                    "room_ids": [r1_non_ac_id],
                    "action": "block",
                    "status": "maintenance",
                    "reason": "Scheduled maintenance",
                },
            ).status_code,
            200,
        )
        self.assertEqual(
            client.post(
                "/api/rooms/inventory/adjust",
                headers=mgr_headers,
                json={
                    "branch_id": b1_id,
                    "category_id": c1_id,
                    "room_ids": [r1_non_ac_id],
                    "action": "restore",
                    "reason": "Maintenance finished",
                },
            ).status_code,
            200,
        )

        # Delayed checkout -> room becomes cleaning -> both status override and inventory restore blocked
        with self.app.app_context():
            delayed_ci = datetime.now(timezone.utc) - timedelta(hours=2)
            delayed_booking = Booking(
                booking_reference="HGR-PG-DELAYED-1",
                branch_id=b1_id,
                room_id=r1_non_ac_id,
                user_id=guest_id,
                booking_type="hourly",
                booking_source="walk_in",
                status="checked_in",
                check_in_at=delayed_ci,
                check_out_at=datetime.now(timezone.utc) - timedelta(minutes=10),
                actual_check_in_at=delayed_ci,
                guest_count=1,
                duration_units=2,
                unit_rate=Decimal("599.00"),
                total_amount=Decimal("599.00"),
            )
            r1_obj = db.session.get(Room, r1_non_ac_id)
            r1_obj.status = "occupied"
            db.session.add(delayed_booking)
            db.session.commit()
            delayed_booking_id = delayed_booking.id

        # Occupied room cannot be restored via inventory adjust
        self.assertEqual(
            client.post(
                "/api/rooms/inventory/adjust",
                headers=mgr_headers,
                json={
                    "branch_id": b1_id,
                    "category_id": c1_id,
                    "room_ids": [r1_non_ac_id],
                    "action": "restore",
                },
            ).status_code,
            409,
        )

        co_res = client.patch(
            f"/api/bookings/{delayed_booking_id}/check-out",
            headers=mgr_headers,
            json={},
        )
        self.assertEqual(co_res.status_code, 200, co_res.get_data(as_text=True))
        self.assertEqual(co_res.get_json()["booking"]["room"]["status"], "cleaning")

        # Turnaround active blocks immediate status restore -> available (409 turnaround_active)
        early_status = client.patch(
            f"/api/rooms/{r1_non_ac_id}/status",
            headers=mgr_headers,
            json={"status": "available"},
        )
        self.assertEqual(early_status.status_code, 409)
        self.assertEqual(early_status.get_json()["error"], "turnaround_active")

        # Even after turnaround elapses, inventory adjust restore refuses a room still in 'cleaning'
        with self.app.app_context():
            delayed_row = db.session.get(Booking, delayed_booking_id)
            delayed_row.actual_check_out_at = datetime.now(timezone.utc) - timedelta(minutes=35)
            db.session.commit()

        cleaning_restore_res = client.post(
            "/api/rooms/inventory/adjust",
            headers=mgr_headers,
            json={
                "branch_id": b1_id,
                "category_id": c1_id,
                "room_ids": [r1_non_ac_id],
                "action": "restore",
            },
        )
        self.assertEqual(cleaning_restore_res.status_code, 409)

        # Complete housekeeping cleanly
        self.assertEqual(
            client.patch(
                f"/api/rooms/{r1_non_ac_id}/status",
                headers=mgr_headers,
                json={"status": "available"},
            ).status_code,
            200,
        )

        # 4. Same-room 24h -> 48h extension preserving payment history + real PG FOR UPDATE concurrency
        # Clear b2 turnaround back to 0 so concurrent +24h extension vs immediate follow-up booking compete directly
        self.assertEqual(
            client.patch(
                f"/api/branches/{b2_id}/turnaround",
                json={"cleaning_buffer_minutes": 0},
                headers=owner_headers,
            ).status_code,
            200,
        )
        day1 = _future_ist_weekday_utc(2, 14)
        day2 = day1 + timedelta(days=1)
        b2_create = client.post(
            "/api/bookings",
            headers=owner_headers,
            json={
                "user_id": guest_id,
                "room_id": r2_non_ac_id,
                "booking_type": "full_day",
                "booking_source": "walk_in",
                "check_in_at": day1.isoformat(),
                "check_out_at": day2.isoformat(),
                "guest_count": 2,
                "confirm": True,
                "initial_payment": {
                    "amount_paid": 1299.00,
                    "payment_method": "upi",
                },
            },
        )
        self.assertEqual(b2_create.status_code, 201, b2_create.get_data(as_text=True))
        b2_booking_id = b2_create.get_json()["booking"]["id"]

        with self.app.app_context():
            c2_id = db.session.execute(
                db.select(RoomCategory.id).where(RoomCategory.branch_id == b2_id)
            ).scalar_one()

        # Deterministic same-room 24h -> 48h conflict rejection (turnaround/conflict) then success
        day3_blocker = client.post(
            "/api/bookings",
            headers=owner_headers,
            json={
                "user_id": guest_id,
                "room_id": r2_non_ac_id,
                "booking_type": "hourly",
                "booking_source": "offline",
                "check_in_at": (day2 + timedelta(hours=2)).isoformat(),
                "check_out_at": (day2 + timedelta(hours=4)).isoformat(),
                "guest_count": 1,
                "confirm": True,
            },
        )
        self.assertEqual(day3_blocker.status_code, 201)
        blocker_id = day3_blocker.get_json()["booking"]["id"]

        blocked_ext = client.patch(
            f"/api/bookings/{b2_booking_id}/extend",
            headers=owner_headers,
            json={"extend_days": 1},
        )
        self.assertEqual(blocked_ext.status_code, 409)

        self.assertEqual(
            client.patch(
                f"/api/bookings/{blocker_id}/cancel",
                headers=owner_headers,
                json={"cancellation_reason": "Clear slot for deterministic extension"},
            ).status_code,
            200,
        )

        # Deterministic same-room 24h -> 48h extension (always verifies total, payment preservation, and audit log)
        det_ext = client.patch(
            f"/api/bookings/{b2_booking_id}/extend",
            headers=owner_headers,
            json={"extend_days": 1, "reason": "PG deterministic +24h extension"},
        )
        self.assertEqual(det_ext.status_code, 200, det_ext.get_data(as_text=True))
        with self.app.app_context():
            b2_row = db.session.get(Booking, b2_booking_id)
            pmts = db.session.execute(
                db.select(Payment).where(Payment.booking_id == b2_booking_id)
            ).scalars().all()
            self.assertEqual(b2_row.room_id, r2_non_ac_id)
            self.assertEqual(b2_row.duration_units, 2)
            self.assertEqual(Decimal(str(b2_row.total_amount)), Decimal("2598.00"))
            self.assertEqual(len(pmts), 1)
            self.assertEqual(Decimal(str(pmts[0].amount)), Decimal("1299.00"))
            audit_row = db.session.execute(
                db.select(AdminAuditLog).where(
                    AdminAuditLog.action == "booking_extended",
                    AdminAuditLog.target_id == str(b2_booking_id),
                )
            ).scalars().first()
            self.assertIsNotNone(audit_row)
            self.assertEqual(audit_row.actor_user_id, owner_id)

        # 5. Real PostgreSQL FOR UPDATE OF rooms lock contention:
        # Booking b3 occupies [day4, day5); Thread A holds FOR UPDATE on r2_non_ac while extending b3 (+24h),
        # Thread B enters real PostgreSQL FOR UPDATE on the same r2_non_ac and must block until Thread A commits,
        # then observe the committed extension and fail with 409 booking_conflict.
        day4 = day2 + timedelta(days=2)
        day5 = day4 + timedelta(days=1)
        b3_create = client.post(
            "/api/bookings",
            headers=owner_headers,
            json={
                "user_id": guest_id,
                "room_id": r2_non_ac_id,
                "booking_type": "full_day",
                "booking_source": "walk_in",
                "check_in_at": day4.isoformat(),
                "check_out_at": day5.isoformat(),
                "guest_count": 2,
                "confirm": True,
            },
        )
        self.assertEqual(b3_create.status_code, 201, b3_create.get_data(as_text=True))
        b3_booking_id = b3_create.get_json()["booking"]["id"]

        from unittest.mock import patch as mock_patch
        from app.routes import bookings as bookings_route
        from app.services import availability as avail_svc

        orig_lock_room = avail_svc.lock_room_for_update
        orig_resolve_ext_pricing = bookings_route.resolve_booking_extension_pricing

        thread_role = threading.local()
        holder_acquired_pg_lock = threading.Event()
        contender_entering_pg_lock = threading.Event()
        events_lock = threading.Lock()
        events: list[str] = []

        def _record_event(label: str) -> None:
            with events_lock:
                events.append(label)

        def _instrumented_lock_room(room_id: int):
            role = getattr(thread_role, "name", None)
            if role == "public" and room_id == r2_non_ac_id:
                self.assertTrue(
                    holder_acquired_pg_lock.wait(timeout=10),
                    "Extend worker did not acquire PG FOR UPDATE lock in time.",
                )
                _record_event("public_entering_pg_lock")
                contender_entering_pg_lock.set()
            locked = orig_lock_room(room_id)
            if role == "extend" and room_id == r2_non_ac_id:
                _record_event("extend_acquired_pg_lock")
                holder_acquired_pg_lock.set()
            elif role == "public" and room_id == r2_non_ac_id:
                _record_event("public_acquired_pg_lock")
            return locked

        def _instrumented_resolve_ext_pricing(*args, **kwargs):
            result = orig_resolve_ext_pricing(*args, **kwargs)
            if getattr(thread_role, "name", None) == "extend":
                self.assertTrue(
                    contender_entering_pg_lock.wait(timeout=10),
                    "Public booking worker did not enter PG FOR UPDATE lock in time.",
                )
                _record_event("extend_about_to_commit")
            return result

        def _extend_worker() -> int:
            thread_role.name = "extend"
            try:
                local_client = self.app.test_client()
                resp = local_client.patch(
                    f"/api/bookings/{b3_booking_id}/extend",
                    headers=owner_headers,
                    json={"extend_days": 1, "reason": "PG lock contention +24h extension"},
                )
                return resp.status_code
            finally:
                holder_acquired_pg_lock.set()
                thread_role.name = None

        def _public_race_worker_scoped() -> int:
            thread_role.name = "public"
            try:
                local_client = self.app.test_client()
                resp = local_client.post(
                    "/api/public/bookings",
                    headers={"Idempotency-Key": str(uuid.uuid4())},
                    json={
                        "branch_id": b2_id,
                        "category_id": c2_id,
                        "is_ac": False,
                        "booking_type": "hourly",
                        "check_in_at": (day5 + timedelta(hours=1)).isoformat(),
                        "check_out_at": (day5 + timedelta(hours=3)).isoformat(),
                        "guest_count": 1,
                        "full_name": "PG Race Contender",
                        "email": "pg-race-contender@example.com",
                        "phone": "+919800000299",
                    },
                )
                return resp.status_code
            finally:
                contender_entering_pg_lock.set()
                thread_role.name = None

        with (
            mock_patch.object(avail_svc, "lock_room_for_update", side_effect=_instrumented_lock_room),
            mock_patch.object(
                bookings_route,
                "resolve_booking_extension_pricing",
                side_effect=_instrumented_resolve_ext_pricing,
            ),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            f_ext = pool.submit(_extend_worker)
            f_pub = pool.submit(_public_race_worker_scoped)
            ext_code = f_ext.result()
            pub_code = f_pub.result()

        self.assertEqual(ext_code, 200)
        self.assertEqual(pub_code, 409)
        self.assertEqual(
            events,
            [
                "extend_acquired_pg_lock",
                "public_entering_pg_lock",
                "extend_about_to_commit",
                "public_acquired_pg_lock",
            ],
        )
        with self.app.app_context():
            b3_row = db.session.get(Booking, b3_booking_id)
            self.assertEqual(b3_row.duration_units, 2)
            late_window_bookings = db.session.execute(
                db.select(db.func.count(Booking.id)).where(
                    Booking.room_id == r2_non_ac_id,
                    Booking.check_in_at >= day4,
                )
            ).scalar_one()
            self.assertEqual(late_window_bookings, 1)


if __name__ == "__main__":
    unittest.main()
