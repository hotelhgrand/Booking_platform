import io
import os
import struct
import sys
import unittest
import zlib
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.engine import Engine

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.extensions import db
from app.models import (
    AdminAuditLog,
    Booking,
    Branch,
    BranchStaff,
    DashboardNotification,
    OwnerInvitation,
    Payment,
    Room,
    RoomCategory,
    SmtpSettingsRecord,
    StaffSalaryPayment,
    User,
)
from app.services.email_service import decrypt_smtp_secret, encrypt_smtp_secret


@event.listens_for(Engine, "connect")
def _enable_sqlite_fk(dbapi_connection, connection_record):
    if dbapi_connection.__class__.__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def _make_valid_png(width: int = 400, height: int = 300, color: tuple[int, int, int] = (20, 45, 78)) -> bytes:
    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    pixel = bytes(color)
    raw_row = b"\x00" + (pixel * width)
    idat = zlib.compress(raw_row * height)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", idat)
        + _chunk(b"IEND", b"")
    )


class TestOwnerOpsPayrollMediaMultiOwner(unittest.TestCase):
    """Comprehensive tests for Check-In/Out, No-Show audit, Staff/Manager offboarding,
    Salary void/correction, Branch Photos, Multi-Owner invitations, and DB SMTP settings."""

    def setUp(self):
        self.sent_emails: list[dict] = []
        self.media_dir = Path(BACKEND_DIR) / "instance" / "test_media_ops_upgrade"
        self.app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "SECRET_KEY": "test-flask-secret-key-at-least-32-bytes-long",
                "JWT_SECRET_KEY": "test-jwt-secret-key-at-least-32-bytes-long",
                "MEDIA_ALLOW_LOCAL_FALLBACK": True,
                "MEDIA_UPLOAD_DIR": str(self.media_dir),
                "CLOUDINARY_CLOUD_NAME": "",
                "CLOUDINARY_API_KEY": "",
                "CLOUDINARY_API_SECRET": "",
                "FRONTEND_BASE_URL": "http://localhost:5174",
                "SMTP_HOST": "",
                "SMTP_FROM_EMAIL": "",
            }
        )
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.b1 = Branch(
            name="HotelHGrand Hastinapuram",
            code="HGR-HST-01",
            address="Hastinapuram Main Rd",
            city="Hyderabad",
            state="Telangana",
            country="India",
            phone="+91-9966111069",
            is_active=True,
        )
        self.b2 = Branch(
            name="HotelHGrand Panjagutta",
            code="HGR-PNJ-02",
            address="Panjagutta Cross",
            city="Hyderabad",
            state="Telangana",
            country="India",
            phone="+91-9966111069",
            is_active=True,
        )
        db.session.add_all([self.b1, self.b2])
        db.session.flush()

        self.cat1 = RoomCategory(
            branch_id=self.b1.id,
            name="Standard Room",
            description="Standard room",
            base_hourly_rate=Decimal("700.00"),
            base_full_day_rate=Decimal("2200.00"),
            max_occupancy=4,
            min_booking_hours=1,
            is_active=True,
        )
        db.session.add(self.cat1)
        db.session.flush()

        self.room1 = Room(
            branch_id=self.b1.id,
            category_id=self.cat1.id,
            room_number="101",
            floor=1,
            is_ac=True,
            status="available",
            is_active=True,
        )
        self.room2 = Room(
            branch_id=self.b1.id,
            category_id=self.cat1.id,
            room_number="102",
            floor=1,
            is_ac=True,
            status="available",
            is_active=True,
        )
        db.session.add_all([self.room1, self.room2])

        self.owner = self._make_user("Primary Owner", "contact@hotelhgrand.in", "owner", "OwnerPass!123")
        self.mgr1 = self._make_user(
            "Hastinapuram Manager", "mgr1@hotelhgrand.in", "branch_manager", "MgrPass!123", branch_id=self.b1.id
        )
        self.mgr2 = self._make_user(
            "Panjagutta Manager", "mgr2@hotelhgrand.in", "branch_manager", "MgrPass!123", branch_id=self.b2.id
        )
        self.customer = self._make_user(
            "Guest Priya", "priya@example.com", "customer", "CustPass!123", phone="+919876543210"
        )
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()
        if self.media_dir.exists():
            for p in self.media_dir.glob("*"):
                try:
                    p.unlink()
                except OSError:
                    pass
            try:
                self.media_dir.rmdir()
            except OSError:
                pass

    def _make_user(self, name: str, email: str, role: str, password: str, branch_id=None, phone=None) -> User:
        u = User(
            full_name=name,
            email=email,
            role=role,
            branch_id=branch_id,
            phone=phone,
            is_active=True,
            token_version=1,
        )
        u.set_password(password)
        db.session.add(u)
        db.session.flush()
        return u

    def _login_hdrs(self, email: str, password: str, expected_role: str | None = None) -> dict[str, str]:
        body = {"email": email, "password": password}
        if expected_role:
            body["expected_role"] = expected_role
        resp = self.client.post("/api/auth/login", json=body)
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        return {"Authorization": f"Bearer {resp.get_json()['access_token']}"}

    def test_booking_checkin_checkout_and_noshow_cutoff_with_paid_notification(self):
        owner_hdrs = self._login_hdrs("contact@hotelhgrand.in", "OwnerPass!123", "owner")
        mgr2_hdrs = self._login_hdrs("mgr2@hotelhgrand.in", "MgrPass!123", "branch_manager")

        now_utc = datetime.now(timezone.utc)
        past_ci = now_utc - timedelta(hours=2)
        past_co = now_utc + timedelta(hours=2)
        future_ci = now_utc + timedelta(hours=4)
        future_co = now_utc + timedelta(hours=8)

        b_past = Booking(
            booking_reference="HGR-NOSHOW-001",
            branch_id=self.b1.id,
            room_id=self.room1.id,
            user_id=self.customer.id,
            booking_source="online",
            booking_type="hourly",
            status="confirmed",
            check_in_at=past_ci,
            check_out_at=past_co,
            guest_count=2,
            duration_units=4,
            unit_rate=Decimal("700.00"),
            total_amount=Decimal("2800.00"),
            pricing_mode="hourly",
        )
        b_future = Booking(
            booking_reference="HGR-FUT-002",
            branch_id=self.b1.id,
            room_id=self.room2.id,
            user_id=self.customer.id,
            booking_source="walk_in",
            booking_type="hourly",
            status="confirmed",
            check_in_at=future_ci,
            check_out_at=future_co,
            guest_count=1,
            duration_units=4,
            unit_rate=Decimal("700.00"),
            total_amount=Decimal("2800.00"),
            pricing_mode="hourly",
        )
        db.session.add_all([b_past, b_future])
        db.session.flush()
        db.session.add(
            Payment(
                booking_id=b_past.id,
                branch_id=self.b1.id,
                user_id=self.customer.id,
                amount=Decimal("700.00"),
                currency="INR",
                payment_method="upi",
                status="completed",
                transaction_reference="TXN-PART-01",
            )
        )
        db.session.commit()

        # Other branch manager is forbidden
        self.assertEqual(
            self.client.patch(
                f"/api/bookings/{b_past.id}/no-show",
                headers=mgr2_hdrs,
                json={"reason": "Cross branch attempt", "enforce_cutoff": True},
            ).status_code,
            403,
        )

        # Future booking blocked when enforce_cutoff=True
        early_resp = self.client.patch(
            f"/api/bookings/{b_future.id}/no-show",
            headers=owner_hdrs,
            json={"reason": "Tried early", "enforce_cutoff": True},
        )
        self.assertEqual(early_resp.status_code, 409)
        self.assertEqual(early_resp.get_json()["error"], "no_show_cutoff_not_reached")

        # Past booking allowed with audit trail & paid no-show notification
        ok_noshow = self.client.patch(
            f"/api/bookings/{b_past.id}/no-show",
            headers=owner_hdrs,
            json={"reason": "Guest unreachable after 2h window", "enforce_cutoff": True},
        )
        self.assertEqual(ok_noshow.status_code, 200)
        b_data = ok_noshow.get_json()["booking"]
        self.assertEqual(b_data["status"], "no_show")
        self.assertEqual(b_data["no_show_reason"], "Guest unreachable after 2h window")
        self.assertEqual(b_data["no_show_initiator"], "owner")
        self.assertIsNone(b_data["cancellation_reason"])
        self.assertIsNotNone(b_data["no_show_marked_at_ist"])

        notif_types = {
            n.notification_type
            for n in db.session.execute(
                db.select(DashboardNotification).where(DashboardNotification.booking_id == b_past.id)
            ).scalars().all()
        }
        self.assertIn("partially_paid_no_show_review", notif_types)

        # Second booking full Check-In -> Check-Out syncs room operational status & actual timestamps
        ci_resp = self.client.patch(f"/api/bookings/{b_future.id}/check-in", headers=owner_hdrs)
        self.assertEqual(ci_resp.status_code, 200)
        self.assertEqual(ci_resp.get_json()["booking"]["status"], "checked_in")
        self.assertIsNotNone(ci_resp.get_json()["booking"]["actual_check_in_at"])
        db.session.refresh(self.room2)
        self.assertEqual(self.room2.status, "occupied")

        co_resp = self.client.patch(f"/api/bookings/{b_future.id}/check-out", headers=owner_hdrs)
        self.assertEqual(co_resp.status_code, 200)
        self.assertEqual(co_resp.get_json()["booking"]["status"], "checked_out")
        self.assertIsNotNone(co_resp.get_json()["booking"]["actual_check_out_at"])
        db.session.refresh(self.room2)
        self.assertEqual(self.room2.status, "cleaning")

    def test_staff_offboarding_manager_revocation_and_salary_void_correction(self):
        owner_hdrs = self._login_hdrs("contact@hotelhgrand.in", "OwnerPass!123", "owner")
        mgr1_hdrs = self._login_hdrs("mgr1@hotelhgrand.in", "MgrPass!123", "branch_manager")

        # Create staff member and record salary payment
        create_staff = self.client.post(
            "/api/team/employees",
            headers=owner_hdrs,
            json={
                "branch_id": self.b1.id,
                "full_name": "Ramesh Kumar",
                "phone": "9988776655",
                "job_role": "Front Desk",
                "joining_date": "2026-01-10",
                "monthly_salary": 20000,
            },
        )
        self.assertEqual(create_staff.status_code, 201)
        staff_id = create_staff.get_json()["employee"]["id"]

        pay_resp = self.client.post(
            "/api/team/salary-payments",
            headers=owner_hdrs,
            json={
                "staff_id": staff_id,
                "pay_period": "2026-12",
                "amount": 15000,
                "payment_date": "2026-12-05",
                "payment_method": "UPI",
                "payment_reference": "UTR-WRONG-1",
            },
        )
        self.assertEqual(pay_resp.status_code, 201)
        pay1_id = pay_resp.get_json()["salary_payment"]["id"]

        # Branch manager forbidden from void/correct salary payments
        self.assertEqual(
            self.client.post(
                f"/api/team/salary-payments/{pay1_id}/void",
                headers=mgr1_hdrs,
                json={"reason": "Trying void"},
            ).status_code,
            403,
        )

        # Owner corrects payment 15000 -> 12000 atomically
        corr_resp = self.client.post(
            f"/api/team/salary-payments/{pay1_id}/correct",
            headers=owner_hdrs,
            json={
                "reason": "Typo in original amount; actual paid INR 12000",
                "amount": 12000,
                "payment_method": "Bank Transfer",
                "payment_reference": "NEFT-FIX-1",
            },
        )
        self.assertEqual(corr_resp.status_code, 201)
        corr_data = corr_resp.get_json()
        self.assertEqual(corr_data["original_payment"]["entry_status"], "corrected")
        self.assertEqual(corr_data["salary_payment"]["entry_status"], "recorded")
        self.assertEqual(corr_data["salary_payment"]["corrected_from_payment_id"], pay1_id)
        self.assertEqual(corr_data["recalculated"]["paid_in_period"], 12000.0)
        self.assertEqual(corr_data["recalculated"]["salary_outstanding"], 8000.0)

        pay2_id = corr_data["salary_payment"]["id"]
        void_resp = self.client.post(
            f"/api/team/salary-payments/{pay2_id}/void",
            headers=owner_hdrs,
            json={"reason": "Duplicate transfer reversed by bank"},
        )
        self.assertEqual(void_resp.status_code, 200)
        self.assertEqual(void_resp.get_json()["recalculated"]["paid_in_period"], 0.0)
        self.assertEqual(void_resp.get_json()["recalculated"]["salary_outstanding"], 20000.0)

        # Deactivate & terminate property staff cleanly, preserving payroll history
        deact_staff = self.client.patch(
            f"/api/team/employees/{staff_id}/status",
            headers=owner_hdrs,
            json={"employment_status": "inactive", "reason": "Medical leave"},
        )
        self.assertEqual(deact_staff.status_code, 200)
        self.assertEqual(deact_staff.get_json()["employee"]["employment_status"], "inactive")

        term_staff = self.client.patch(
            f"/api/team/employees/{staff_id}/status",
            headers=owner_hdrs,
            json={
                "employment_status": "terminated",
                "reason": "Resigned with notice completed",
                "termination_date": "2026-12-20",
            },
        )
        self.assertEqual(term_staff.status_code, 200)
        term_emp = term_staff.get_json()["employee"]
        self.assertEqual(term_emp["employment_status"], "terminated")
        self.assertFalse(term_emp["is_active"])
        self.assertEqual(term_emp["termination_date"], "2026-12-20")

        # Historical salary payments preserved on employee detail
        emp_detail = self.client.get(f"/api/team/employees/{staff_id}", headers=owner_hdrs)
        self.assertEqual(emp_detail.status_code, 200)
        self.assertEqual(len(emp_detail.get_json()["salary_payments"]), 2)

        # Explicit branch manager session revocation invalidates existing manager JWT
        rev_resp = self.client.post(
            f"/api/auth/branch-managers/{self.mgr1.id}/revoke-sessions",
            headers=owner_hdrs,
            json={"reason": "Security rotation"},
        )
        self.assertEqual(rev_resp.status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me", headers=mgr1_hdrs).status_code, 401)

    def test_branch_photos_multi_upload_cover_reorder_replace_and_branch_isolation(self):
        owner_hdrs = self._login_hdrs("contact@hotelhgrand.in", "OwnerPass!123", "owner")

        up = self.client.post(
            "/api/media/upload",
            headers=owner_hdrs,
            data={
                "slot_type": "gallery",
                "branch_id": str(self.b1.id),
                "gallery_category": "interior",
                "files": [
                    (io.BytesIO(_make_valid_png(400, 300, (10, 20, 30))), "b1_a.png"),
                    (io.BytesIO(_make_valid_png(400, 300, (40, 50, 60))), "b1_b.png"),
                ],
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(up.status_code, 201, up.get_data(as_text=True))
        assets = up.get_json()["assets"]
        self.assertEqual(len(assets), 2)
        a_id, b_id = assets[0]["id"], assets[1]["id"]

        # Set second photo as cover and verify order + isolation
        cov = self.client.patch(f"/api/media/branch-photos/{b_id}/cover", headers=owner_hdrs)
        self.assertEqual(cov.status_code, 200)
        self.assertTrue(cov.get_json()["asset"]["is_cover"])

        reord = self.client.patch(
            "/api/media/branch-photos/reorder",
            headers=owner_hdrs,
            json={"branch_id": self.b1.id, "asset_ids": [a_id, b_id]},
        )
        self.assertEqual(reord.status_code, 200)

        # Public manifest keeps Branch 1 isolated from Branch 2
        pub = self.client.get("/api/public/media").get_json()["media"]
        self.assertIn(str(self.b1.id), pub["branches"])
        self.assertNotIn(str(self.b2.id), pub["branches"])
        self.assertEqual(pub["branches"][str(self.b1.id)]["cover_photo"]["id"], b_id)

        # Safe photo replacement uploads new asset and retires old one
        rep = self.client.post(
            f"/api/media/branch-photos/{a_id}/replace",
            headers=owner_hdrs,
            data={"file": (io.BytesIO(_make_valid_png(480, 320, (90, 90, 90))), "b1_a_new.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(rep.status_code, 200)
        self.assertNotEqual(rep.get_json()["asset"]["id"], a_id)

    def test_multi_owner_invitation_acceptance_last_owner_guard_and_smtp_encryption(self):
        self.app.config["EMAIL_DELIVERY_HANDLER"] = lambda **kw: self.sent_emails.append(kw)
        owner_hdrs = self._login_hdrs("contact@hotelhgrand.in", "OwnerPass!123", "owner")

        # SMTP config save & encrypted DB password verification + test email persistence
        smtp_save = self.client.put(
            "/api/auth/owner/settings/smtp",
            headers=owner_hdrs,
            json={
                "host": "smtp.hotelhgrand.in",
                "port": 587,
                "security_mode": "starttls",
                "from_name": "HotelHGrand Concierge",
                "from_email": "contact@hotelhgrand.in",
                "username": "contact@hotelhgrand.in",
                "password": "AppPassword!SuperSecret",
            },
        )
        self.assertEqual(smtp_save.status_code, 200)
        smtp_json = smtp_save.get_json()["smtp"]
        self.assertEqual(smtp_json["from_name"], "HotelHGrand Concierge")
        self.assertTrue(smtp_json["password_configured"])
        self.assertNotIn("AppPassword!SuperSecret", str(smtp_save.get_json()))

        db_smtp = db.session.execute(db.select(SmtpSettingsRecord)).scalar_one()
        self.assertNotEqual(db_smtp.encrypted_password, "AppPassword!SuperSecret")
        self.assertEqual(decrypt_smtp_secret(db_smtp.encrypted_password), "AppPassword!SuperSecret")

        smtp_test = self.client.post(
            "/api/auth/owner/settings/smtp/test",
            headers=owner_hdrs,
            json={"recipient_email": "qa@hotelhgrand.in"},
        )
        self.assertEqual(smtp_test.status_code, 200)
        self.assertEqual(smtp_test.get_json()["smtp"]["last_test_status"], "verified")

        # Invite second Owner cleanly
        inv_resp = self.client.post(
            "/api/auth/owners/invite",
            headers=owner_hdrs,
            json={"full_name": "Co-Owner Vikram", "email": "vikram.owner@hotelhgrand.in"},
        )
        self.assertEqual(inv_resp.status_code, 201)
        self.assertTrue(inv_resp.get_json()["email_sent"])
        inv_token = self.sent_emails[-1]["token"]
        self.assertNotIn(inv_token, str(inv_resp.get_json()))

        # Public validation + password setup acceptance
        val_resp = self.client.get(f"/api/auth/owner-invitations/validate?token={inv_token}")
        self.assertEqual(val_resp.status_code, 200)
        self.assertEqual(val_resp.get_json()["invitation"]["email"], "vikram.owner@hotelhgrand.in")

        acc_resp = self.client.post(
            "/api/auth/owner-invitations/accept",
            json={
                "token": inv_token,
                "password": "VikramOwner!2026",
                "confirm_password": "VikramOwner!2026",
            },
        )
        self.assertEqual(acc_resp.status_code, 201)
        co_owner_id = acc_resp.get_json()["user"]["id"]

        # Second Owner signs in, then first owner deactivates second, then self/last owner guard
        co_hdrs = self._login_hdrs("vikram.owner@hotelhgrand.in", "VikramOwner!2026", "owner")
        self.assertEqual(self.client.get("/api/auth/owners", headers=co_hdrs).status_code, 200)

        deact_co = self.client.post(
            f"/api/auth/owners/{co_owner_id}/deactivate",
            headers=owner_hdrs,
            json={"reason": "Partner transition"},
        )
        self.assertEqual(deact_co.status_code, 200)
        self.assertIn(self.client.get("/api/auth/me", headers=co_hdrs).status_code, (401, 403))

        # Last active Owner cannot deactivate self
        self_deact = self.client.post(
            f"/api/auth/owners/{self.owner.id}/deactivate",
            headers=owner_hdrs,
            json={"reason": "Lockout"},
        )
        self.assertEqual(self_deact.status_code, 403)

        # Audit logs contain key actions
        audit_resp = self.client.get("/api/auth/owners/audit-logs", headers=owner_hdrs)
        self.assertEqual(audit_resp.status_code, 200)
        action_types = {a["action_type"] for a in audit_resp.get_json()["audit_logs"]}
        self.assertIn("owner_invited", action_types)
        self.assertIn("owner_invitation_accepted", action_types)
        self.assertIn("owner_deactivated", action_types)


if __name__ == "__main__":
    unittest.main(verbosity=2)
