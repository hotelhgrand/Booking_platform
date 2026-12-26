from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from app import create_app
from app.auth.guest_tokens import create_guest_booking_token
from app.extensions import db
from app.models import (
    Booking,
    Branch,
    Payment,
    PaymentAttempt,
    Room,
    RoomCategory,
    User,
)


class TestGuestReceiptDocuments(unittest.TestCase):
    KEY_ID = "rzp_test_HotelHGrandDoc01"
    KEY_SECRET = "rzp_test_doc_secret_should_never_leak"
    WEBHOOK_SECRET = "rp_doc_webhook_secret_should_never_leak"

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._db_path = Path(self._tmpdir.name) / "guest_receipt_docs.db"
        self.app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": f"sqlite:///{self._db_path.as_posix()}",
                "SQLALCHEMY_ENGINE_OPTIONS": {"connect_args": {"check_same_thread": False, "timeout": 15}},
                "SECRET_KEY": "test-secret-key-at-least-32-bytes-long",
                "JWT_SECRET_KEY": "test-jwt-secret-key-at-least-32-bytes-long",
                "PUBLIC_BOOKING_RATE_LIMIT_ENABLED": False,
                "PUBLIC_PAYMENT_RATE_LIMIT_ENABLED": False,
                "ONLINE_PAYMENTS_ENABLED": True,
                "RAZORPAY_ENVIRONMENT": "test",
                "RAZORPAY_LIVE_MODE_APPROVED": False,
                "RAZORPAY_KEY_ID": self.KEY_ID,
                "RAZORPAY_KEY_SECRET": self.KEY_SECRET,
                "RAZORPAY_WEBHOOK_SECRET": self.WEBHOOK_SECRET,
            }
        )
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()
            branch = Branch(
                name="Hastinapuram",
                code="HGR-HYD-01",
                address="Plot 45, Sagar Ring Road",
                city="Hyderabad",
                state="Telangana",
                country="India",
                postal_code="500079",
                phone="+91 99661 11069",
                email="hastinapuram@hotelhgrand.in",
                is_active=True,
            )
            db.session.add(branch)
            db.session.flush()

            category = RoomCategory(
                branch_id=branch.id,
                name="Deluxe Executive",
                description="Private luxury stay",
                base_hourly_rate=Decimal("600.00"),
                base_full_day_rate=Decimal("2400.00"),
                min_booking_hours=2,
                max_occupancy=3,
                is_active=True,
            )
            db.session.add(category)
            db.session.flush()

            room = Room(
                branch_id=branch.id,
                category_id=category.id,
                room_number="304",
                floor=3,
                is_ac=True,
                status="available",
                hourly_rate=Decimal("600.00"),
                full_day_rate=Decimal("2400.00"),
                min_booking_hours=2,
                max_occupancy=3,
                is_active=True,
            )
            guest_a = User(
                full_name="Ananya Sharma",
                email="ananya@example.com",
                phone="+919876543210",
                role="customer",
                is_active=True,
            )
            guest_b = User(
                full_name="Vikram Rao",
                email="vikram@example.com",
                phone="+919876543211",
                role="customer",
                is_active=True,
            )
            db.session.add_all([room, guest_a, guest_b])
            db.session.flush()

            now_utc = datetime.now(timezone.utc)
            paid_booking = Booking(
                booking_reference="HGR-PAIDDOC01",
                branch_id=branch.id,
                room_id=room.id,
                user_id=guest_a.id,
                booking_type="hourly",
                booking_source="online",
                status="confirmed",
                check_in_at=now_utc + timedelta(hours=2),
                check_out_at=now_utc + timedelta(hours=5),
                guest_count=2,
                duration_units=3,
                unit_rate=Decimal("600.00"),
                total_amount=Decimal("1800.00"),
                guest_name="Ananya Sharma",
                guest_email="ananya@example.com",
                guest_phone="+919876543210",
            )
            pending_booking = Booking(
                booking_reference="HGR-PENDDOC02",
                branch_id=branch.id,
                room_id=room.id,
                user_id=guest_b.id,
                booking_type="hourly",
                booking_source="online",
                status="confirmed",
                check_in_at=now_utc + timedelta(hours=6),
                check_out_at=now_utc + timedelta(hours=8),
                guest_count=1,
                duration_units=2,
                unit_rate=Decimal("600.00"),
                total_amount=Decimal("1200.00"),
                guest_name="Vikram Rao",
                guest_email="vikram@example.com",
                guest_phone="+919876543211",
            )
            db.session.add_all([paid_booking, pending_booking])
            db.session.flush()

            verified_payment = Payment(
                booking_id=paid_booking.id,
                branch_id=branch.id,
                user_id=guest_a.id,
                amount=Decimal("1800.00"),
                currency="INR",
                payment_method="upi",
                status="completed",
                transaction_reference="pay_VerifiedRzpTx001",
                paid_at=now_utc,
            )
            db.session.add(verified_payment)
            db.session.flush()

            attempt_paid = PaymentAttempt(
                booking_id=paid_booking.id,
                attempt_reference="HGR-ATT-PAID001",
                provider="razorpay",
                gateway_order_id="order_VerifiedRzp001",
                gateway_payment_id="pay_VerifiedRzpTx001",
                idempotency_key="11111111-1111-4111-8111-111111111111",
                amount_paise=180000,
                currency="INR",
                attempt_status="succeeded",
                reconciliation_status="not_needed",
                gateway_method="upi",
                payment_id=verified_payment.id,
                last_reconciled_at=now_utc,
            )
            attempt_failed = PaymentAttempt(
                booking_id=pending_booking.id,
                attempt_reference="HGR-ATT-FAIL002",
                provider="razorpay",
                gateway_order_id="order_FailedRzp002",
                gateway_payment_id="pay_FailedRzp002",
                idempotency_key="22222222-2222-4222-8222-222222222222",
                amount_paise=120000,
                currency="INR",
                attempt_status="failed",
                reconciliation_status="not_needed",
                failure_reason_sanitized="Authentication failed",
            )
            db.session.add_all([attempt_paid, attempt_failed])
            db.session.commit()

            self.paid_ref = paid_booking.booking_reference
            self.pending_ref = pending_booking.booking_reference
            self.paid_token, _ = create_guest_booking_token(paid_booking)
            self.pending_token, _ = create_guest_booking_token(pending_booking)
            self.expected_receipt_ref = f"HGR-RCP-{self.paid_ref}-{verified_payment.id:06d}"

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        self._tmpdir.cleanup()

    def test_verified_paid_booking_status_and_pdf_downloads(self):
        # Repeated status calls yield deterministic identical receipt reference (no duplicate receipts)
        res1 = self.client.get(
            f"/api/public/bookings/{self.paid_ref}/payments/status",
            headers={"X-Guest-Token": self.paid_token},
        )
        res2 = self.client.get(
            f"/api/public/bookings/{self.paid_ref}/payments/status",
            headers={"X-Guest-Token": self.paid_token},
        )
        self.assertEqual(res1.status_code, 200)
        self.assertEqual(res2.status_code, 200)
        receipt1 = res1.get_json()["verified_receipt"]
        receipt2 = res2.get_json()["verified_receipt"]
        self.assertIsNotNone(receipt1)
        self.assertEqual(receipt1["receipt_reference"], self.expected_receipt_ref)
        self.assertEqual(receipt2["receipt_reference"], self.expected_receipt_ref)
        self.assertEqual(receipt1["transaction_id"], "pay_VerifiedRzpTx001")
        self.assertEqual(receipt1["amount_paid"], 1800.0)
        self.assertEqual(receipt1["payment_method"], "upi")

        for doc_type in ("confirmation", "receipt", "combined"):
            pdf_res = self.client.get(
                f"/api/public/bookings/{self.paid_ref}/documents/pdf?doc={doc_type}",
                headers={"X-Guest-Token": self.paid_token},
            )
            self.assertEqual(pdf_res.status_code, 200)
            self.assertEqual(pdf_res.mimetype, "application/pdf")
            self.assertTrue(pdf_res.data.startswith(b"%PDF-1.4"))
            text = pdf_res.data.decode("latin-1", errors="ignore")
            self.assertIn("HotelHGrand", text)
            self.assertIn(self.paid_ref, text)
            # Never expose physical room number or Razorpay secrets
            self.assertNotIn("304", text)
            self.assertNotIn(self.KEY_SECRET, text)
            self.assertNotIn(self.WEBHOOK_SECRET, text)

    def test_unpaid_or_failed_booking_never_generates_paid_receipt(self):
        status_res = self.client.get(
            f"/api/public/bookings/{self.pending_ref}/payments/status",
            headers={"X-Guest-Token": self.pending_token},
        )
        self.assertEqual(status_res.status_code, 200)
        body = status_res.get_json()
        self.assertEqual(body["payment_status"], "unpaid")
        self.assertIsNone(body["verified_receipt"])

        for doc_type in ("confirmation", "receipt", "combined"):
            res = self.client.get(
                f"/api/public/bookings/{self.pending_ref}/documents/pdf?doc={doc_type}",
                headers={"X-Guest-Token": self.pending_token},
            )
            self.assertEqual(res.status_code, 409)
            self.assertEqual(res.get_json()["error"], "payment_not_verified")

    def test_cross_customer_or_missing_token_blocked(self):
        no_tok = self.client.get(f"/api/public/bookings/{self.paid_ref}/documents/pdf?doc=combined")
        self.assertEqual(no_tok.status_code, 401)

        wrong_tok = self.client.get(
            f"/api/public/bookings/{self.paid_ref}/documents/pdf?doc=combined",
            headers={"X-Guest-Token": self.pending_token},
        )
        self.assertIn(wrong_tok.status_code, (401, 403))
