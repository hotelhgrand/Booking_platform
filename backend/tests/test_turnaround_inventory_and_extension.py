from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
import uuid

from flask_jwt_extended import create_access_token

from app import create_app
from app.extensions import db
from app.models import (
    AdminAuditLog,
    Booking,
    Branch,
    BranchPricingRule,
    Payment,
    Room,
    RoomCategory,
    User,
)


class TestTurnaroundInventoryAndExtension(unittest.TestCase):
    """End-to-end verification of branch turnaround buffers, inventory controls, and stay extensions."""

    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "SECRET_KEY": "test-secret-key-at-least-32-bytes-long",
                "JWT_SECRET_KEY": "test-jwt-secret-key-at-least-32-bytes-long",
            }
        )
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.branch_a = Branch(
            name="Hastinapuram",
            code="HST-01",
            city="Hyderabad",
            country="India",
            phone="+919000000001",
            is_active=True,
            cleaning_buffer_minutes=0,
        )
        self.branch_b = Branch(
            name="Panjagutta",
            code="PJG-02",
            city="Hyderabad",
            country="India",
            phone="+919000000002",
            is_active=True,
            cleaning_buffer_minutes=0,
        )
        db.session.add_all([self.branch_a, self.branch_b])
        db.session.flush()

        self.owner = User(
            full_name="Owner Admin",
            email="owner@hotelhgrand.com",
            phone="+919111111111",
            role="owner",
            branch_id=None,
            is_active=True,
        )
        self.owner.set_password("OwnerPass#123")
        self.mgr_a = User(
            full_name="Manager Hastinapuram",
            email="mgr.hst@hotelhgrand.com",
            phone="+919222222222",
            role="branch_manager",
            branch_id=self.branch_a.id,
            is_active=True,
        )
        self.mgr_a.set_password("MgrPass#123")
        self.mgr_b = User(
            full_name="Manager Panjagutta",
            email="mgr.pjg@hotelhgrand.com",
            phone="+919333333333",
            role="branch_manager",
            branch_id=self.branch_b.id,
            is_active=True,
        )
        self.mgr_b.set_password("MgrPass#123")
        self.cust_1 = User(
            full_name="Guest One",
            email="guest1@example.com",
            phone="+919444444444",
            role="customer",
            is_active=True,
        )
        self.cust_1.set_password("GuestPass#123")
        self.cust_2 = User(
            full_name="Guest Two",
            email="guest2@example.com",
            phone="+919555555555",
            role="customer",
            is_active=True,
        )
        self.cust_2.set_password("GuestPass#123")
        db.session.add_all([self.owner, self.mgr_a, self.mgr_b, self.cust_1, self.cust_2])
        db.session.flush()

        self.cat_a = RoomCategory(
            branch_id=self.branch_a.id,
            name="Standard",
            base_hourly_rate=Decimal("500.00"),
            base_full_day_rate=Decimal("1500.00"),
            max_occupancy=4,
            min_booking_hours=1,
            is_active=True,
        )
        self.cat_b = RoomCategory(
            branch_id=self.branch_b.id,
            name="Standard",
            base_hourly_rate=Decimal("600.00"),
            base_full_day_rate=Decimal("1800.00"),
            max_occupancy=4,
            min_booking_hours=1,
            is_active=True,
        )
        db.session.add_all([self.cat_a, self.cat_b])
        db.session.flush()

        self.room_a1 = Room(
            branch_id=self.branch_a.id,
            category_id=self.cat_a.id,
            room_number="101",
            status="available",
            is_active=True,
            is_ac=True,
        )
        self.room_a2 = Room(
            branch_id=self.branch_a.id,
            category_id=self.cat_a.id,
            room_number="102",
            status="available",
            is_active=True,
            is_ac=True,
        )
        self.room_b1 = Room(
            branch_id=self.branch_b.id,
            category_id=self.cat_b.id,
            room_number="201",
            status="available",
            is_active=True,
            is_ac=True,
        )
        db.session.add_all([self.room_a1, self.room_a2, self.room_b1])
        db.session.commit()

        self.client = self.app.test_client()
        self.owner_tok = create_access_token(
            identity=str(self.owner.id),
            additional_claims={"role": "owner", "token_version": 0},
        )
        self.mgr_a_tok = create_access_token(
            identity=str(self.mgr_a.id),
            additional_claims={"role": "branch_manager", "branch_id": self.branch_a.id, "token_version": 0},
        )
        self.mgr_b_tok = create_access_token(
            identity=str(self.mgr_b.id),
            additional_claims={"role": "branch_manager", "branch_id": self.branch_b.id, "token_version": 0},
        )
        self.cust1_tok = create_access_token(
            identity=str(self.cust_1.id),
            additional_claims={"role": "customer", "token_version": 0},
        )

    def tearDown(self):
        db.session.remove()
        db.engine.dispose()
        self.ctx.pop()

    @staticmethod
    def _auth(token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def test_turnaround_buffer_rbac_and_per_branch_enforcement(self):
        # Customer cannot update turnaround
        cust_res = self.client.patch(
            f"/api/branches/{self.branch_a.id}/turnaround",
            headers=self._auth(self.cust1_tok),
            json={"cleaning_buffer_minutes": 30},
        )
        self.assertEqual(cust_res.status_code, 403)

        # Branch manager A cannot view or edit Branch B turnaround
        self.assertEqual(
            self.client.get(
                f"/api/branches/turnaround?branch_id={self.branch_b.id}",
                headers=self._auth(self.mgr_a_tok),
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/branches/{self.branch_b.id}/turnaround",
                headers=self._auth(self.mgr_a_tok),
                json={"cleaning_buffer_minutes": 45},
            ).status_code,
            403,
        )

        # Branch manager A sets Branch A to 30m
        mgr_res = self.client.patch(
            f"/api/branches/{self.branch_a.id}/turnaround",
            headers=self._auth(self.mgr_a_tok),
            json={"cleaning_buffer_minutes": 30, "reason": "Sanitization SOP"},
        )
        self.assertEqual(mgr_res.status_code, 200)
        self.assertEqual(mgr_res.get_json()["branch"]["cleaning_buffer_minutes"], 30)

        # Owner updates Branch B to 60m
        owner_res = self.client.patch(
            f"/api/branches/{self.branch_b.id}/turnaround",
            headers=self._auth(self.owner_tok),
            json={"cleaning_buffer_minutes": 60, "reason": "Deep cleaning"},
        )
        self.assertEqual(owner_res.status_code, 200)
        self.assertEqual(owner_res.get_json()["branch"]["cleaning_buffer_minutes"], 60)

        # Verify booking 4:00 PM - 6:00 PM (IST -> 10:30 - 12:30 UTC) on Room A1
        base_day = (datetime.now(timezone.utc) + timedelta(days=5)).replace(
            hour=10, minute=30, second=0, microsecond=0
        )
        t_4pm = base_day
        t_6pm = base_day + timedelta(hours=2)
        t_615pm = t_6pm + timedelta(minutes=15)
        t_630pm = t_6pm + timedelta(minutes=30)

        b1 = self.client.post(
            "/api/bookings",
            headers=self._auth(self.mgr_a_tok),
            json={
                "user_id": self.cust_1.id,
                "room_id": self.room_a1.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": t_4pm.isoformat(),
                "check_out_at": t_6pm.isoformat(),
                "confirm": True,
            },
        )
        self.assertEqual(b1.status_code, 201)

        # Before 6:30 PM on Room A1 is rejected (6:00 PM and 6:15 PM)
        for bad_start in (t_6pm, t_615pm):
            bad_avail = self.client.get(
                f"/api/rooms/availability?branch_id={self.branch_a.id}&room_id={self.room_a1.id}&check_in_at={urlencode({'x': bad_start.isoformat()})[2:]}&check_out_at={urlencode({'x': (bad_start + timedelta(hours=1)).isoformat()})[2:]}",
                headers=self._auth(self.mgr_a_tok),
            ).get_json()
            self.assertEqual(bad_avail["available_count"], 0)

            bad_book = self.client.post(
                "/api/bookings",
                headers=self._auth(self.mgr_a_tok),
                json={
                    "user_id": self.cust_2.id,
                    "room_id": self.room_a1.id,
                    "booking_type": "hourly",
                    "booking_source": "offline",
                    "check_in_at": bad_start.isoformat(),
                    "check_out_at": (bad_start + timedelta(hours=1)).isoformat(),
                },
            )
            self.assertEqual(bad_book.status_code, 409)
            self.assertEqual(bad_book.get_json()["error"], "booking_conflict")

        # At 6:30 PM on Room A1 succeeds cleanly
        ok_a = self.client.post(
            "/api/bookings",
            headers=self._auth(self.mgr_a_tok),
            json={
                "user_id": self.cust_2.id,
                "room_id": self.room_a1.id,
                "booking_type": "hourly",
                "booking_source": "offline",
                "check_in_at": t_630pm.isoformat(),
                "check_out_at": (t_630pm + timedelta(hours=2)).isoformat(),
            },
        )
        self.assertEqual(ok_a.status_code, 201)

        # Meanwhile on Branch B (60-minute buffer!), booking at 6:30 PM after 4-6 PM fails, 7:00 PM succeeds
        b_b1 = self.client.post(
            "/api/bookings",
            headers=self._auth(self.mgr_b_tok),
            json={
                "user_id": self.cust_1.id,
                "room_id": self.room_b1.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": t_4pm.isoformat(),
                "check_out_at": t_6pm.isoformat(),
                "confirm": True,
            },
        )
        self.assertEqual(b_b1.status_code, 201)
        fail_b_630 = self.client.post(
            "/api/bookings",
            headers=self._auth(self.mgr_b_tok),
            json={
                "user_id": self.cust_2.id,
                "room_id": self.room_b1.id,
                "booking_type": "hourly",
                "booking_source": "offline",
                "check_in_at": t_630pm.isoformat(),
                "check_out_at": (t_630pm + timedelta(hours=2)).isoformat(),
            },
        )
        self.assertEqual(fail_b_630.status_code, 409)
        ok_b_700 = self.client.post(
            "/api/bookings",
            headers=self._auth(self.mgr_b_tok),
            json={
                "user_id": self.cust_2.id,
                "room_id": self.room_b1.id,
                "booking_type": "hourly",
                "booking_source": "offline",
                "check_in_at": (t_6pm + timedelta(minutes=60)).isoformat(),
                "check_out_at": (t_6pm + timedelta(hours=3)).isoformat(),
            },
        )
        self.assertEqual(ok_b_700.status_code, 201)

    def test_post_checkout_turnaround_enforcement_delayed_checkout_and_housekeeping(self):
        self.branch_a.cleaning_buffer_minutes = 30
        db.session.commit()

        now_utc = datetime.now(timezone.utc)
        past_ci = now_utc - timedelta(hours=2)
        scheduled_co = now_utc - timedelta(minutes=10)  # Delayed checkout scenario

        booking = Booking(
            booking_reference="HGR-TURNOVER-1",
            branch_id=self.branch_a.id,
            room_id=self.room_a1.id,
            user_id=self.cust_1.id,
            booking_type="hourly",
            booking_source="walk_in",
            status="checked_in",
            check_in_at=past_ci,
            check_out_at=scheduled_co,
            actual_check_in_at=past_ci,
            guest_count=1,
            duration_units=2,
            unit_rate=Decimal("500.00"),
            total_amount=Decimal("1000.00"),
        )
        self.room_a1.status = "occupied"
        db.session.add(booking)
        db.session.commit()

        # Check-out now -> room becomes 'cleaning' and actual_check_out_at is ~now_utc (later than scheduled_co)
        co_res = self.client.patch(
            f"/api/bookings/{booking.id}/check-out",
            headers=self._auth(self.mgr_a_tok),
        )
        self.assertEqual(co_res.status_code, 200)
        self.assertEqual(co_res.get_json()["booking"]["room"]["status"], "cleaning")

        # Attempting manual status override cleaning -> available BEFORE 30-min turnaround completes fails (409 turnaround_active)
        early_mark = self.client.patch(
            f"/api/rooms/{self.room_a1.id}/status",
            headers=self._auth(self.mgr_a_tok),
            json={"status": "available"},
        )
        self.assertEqual(early_mark.status_code, 409)
        self.assertEqual(early_mark.get_json()["error"], "turnaround_active")

        # New booking starting 15m from now (before actual_check_out_at + 30m) is rejected
        soon_ci = datetime.now(timezone.utc) + timedelta(minutes=15)
        soon_book = self.client.post(
            "/api/bookings",
            headers=self._auth(self.mgr_a_tok),
            json={
                "user_id": self.cust_2.id,
                "room_id": self.room_a1.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": soon_ci.isoformat(),
                "check_out_at": (soon_ci + timedelta(hours=1)).isoformat(),
            },
        )
        self.assertEqual(soon_book.status_code, 409)

        # Simulate elapsed turnaround (actual checkout was 35 minutes ago), then complete housekeeping
        booking_row = db.session.get(Booking, booking.id)
        booking_row.actual_check_out_at = datetime.now(timezone.utc) - timedelta(minutes=35)
        db.session.commit()

        clean_done = self.client.patch(
            f"/api/rooms/{self.room_a1.id}/status",
            headers=self._auth(self.mgr_a_tok),
            json={"status": "available", "notes": "Cleaning & turnaround verified"},
        )
        self.assertEqual(clean_done.status_code, 200)
        self.assertEqual(clean_done.get_json()["room"]["status"], "available")

        # Booking after turnaround + housekeeping completes succeeds
        future_ci = (datetime.now(timezone.utc) + timedelta(hours=1)).replace(second=0, microsecond=0)
        ok_after = self.client.post(
            "/api/bookings",
            headers=self._auth(self.mgr_a_tok),
            json={
                "user_id": self.cust_2.id,
                "room_id": self.room_a1.id,
                "booking_type": "hourly",
                "booking_source": "walk_in",
                "check_in_at": future_ci.isoformat(),
                "check_out_at": (future_ci + timedelta(hours=1)).isoformat(),
            },
        )
        self.assertEqual(ok_after.status_code, 201)

    def test_inventory_limits_maintenance_blocking_restoration_audit_and_public_sync(self):
        # 1. Manager cannot adjust Branch B inventory
        self.assertEqual(
            self.client.post(
                "/api/rooms/inventory/adjust",
                headers=self._auth(self.mgr_a_tok),
                json={
                    "branch_id": self.branch_b.id,
                    "category_id": self.cat_b.id,
                    "target_available_count": 0,
                },
            ).status_code,
            403,
        )

        # 2. Target available count cannot exceed active physical inventory (2)
        exceed_res = self.client.post(
            "/api/rooms/inventory/adjust",
            headers=self._auth(self.mgr_a_tok),
            json={
                "branch_id": self.branch_a.id,
                "category_id": self.cat_a.id,
                "target_available_count": 5,
                "reason": "Invalid overcount",
            },
        )
        self.assertEqual(exceed_res.status_code, 409)
        self.assertEqual(exceed_res.get_json()["error"], "inventory_limit_exceeded")

        # Cleaning room cannot be restored via inventory adjustment even when buffer is 0
        self.room_a1.status = "cleaning"
        db.session.commit()
        cleaning_restore_blocked = self.client.post(
            "/api/rooms/inventory/adjust",
            headers=self._auth(self.mgr_a_tok),
            json={
                "branch_id": self.branch_a.id,
                "category_id": self.cat_a.id,
                "room_ids": [self.room_a1.id],
                "action": "restore",
                "reason": "Should fail on cleaning room",
            },
        )
        self.assertEqual(cleaning_restore_blocked.status_code, 409)
        self.assertEqual(cleaning_restore_blocked.get_json()["error"], "booking_conflict")
        self.room_a1.status = "available"
        db.session.commit()

        # 3. Create upcoming confirmed booking on Room A1; Room A1 must stay protected from maintenance blocking
        ci = (datetime.now(timezone.utc) + timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0)
        co = ci + timedelta(hours=2)
        self.client.post(
            "/api/bookings",
            headers=self._auth(self.mgr_a_tok),
            json={
                "user_id": self.cust_1.id,
                "room_id": self.room_a1.id,
                "booking_type": "hourly",
                "booking_source": "offline",
                "check_in_at": ci.isoformat(),
                "check_out_at": co.isoformat(),
                "confirm": True,
            },
        )

        # Trying to reduce operational available rooms from 2 to 0 fails because Room A1 is reserved
        block_all_fail = self.client.post(
            "/api/rooms/inventory/adjust",
            headers=self._auth(self.mgr_a_tok),
            json={
                "branch_id": self.branch_a.id,
                "category_id": self.cat_a.id,
                "target_available_count": 0,
                "block_status": "maintenance",
            },
        )
        self.assertEqual(block_all_fail.status_code, 409)
        self.assertEqual(block_all_fail.get_json()["error"], "booking_conflict")

        # Reducing to 1 blocks only unreserved Room A2 for maintenance
        block_one = self.client.post(
            "/api/rooms/inventory/adjust",
            headers=self._auth(self.mgr_a_tok),
            json={
                "branch_id": self.branch_a.id,
                "category_id": self.cat_a.id,
                "target_available_count": 1,
                "block_status": "maintenance",
                "reason": "AC compressor inspection",
            },
        )
        self.assertEqual(block_one.status_code, 200)
        self.assertEqual(block_one.get_json()["new_available_count"], 1)

        # Public category availability immediately reflects only 1 operationally available room
        pub_cats = self.client.get(
            f"/api/public/categories?branch_id={self.branch_a.id}"
        ).get_json()["categories"]
        self.assertEqual(pub_cats[0]["available_rooms_count"], 1)

        # Restoring Room A2 returns available count to 2 and records audit logs
        restore_res = self.client.post(
            "/api/rooms/inventory/adjust",
            headers=self._auth(self.mgr_a_tok),
            json={
                "branch_id": self.branch_a.id,
                "category_id": self.cat_a.id,
                "room_ids": [self.room_a2.id],
                "action": "restore",
                "reason": "Repair complete",
            },
        )
        self.assertEqual(restore_res.status_code, 200)
        self.assertEqual(restore_res.get_json()["new_available_count"], 2)

        # Inventory audit trail captures previous -> new value, reason, and staff actor
        audit_res = self.client.get(
            f"/api/rooms/inventory-audit-logs?branch_id={self.branch_a.id}",
            headers=self._auth(self.mgr_a_tok),
        )
        self.assertEqual(audit_res.status_code, 200)
        logs = audit_res.get_json()["audit_logs"]
        self.assertGreaterEqual(len(logs), 2)
        self.assertTrue(any(l["reason"] == "Repair complete" and l["actor_user_id"] == self.mgr_a.id for l in logs))

    def test_full_day_extension_into_next_day_conflict_turnaround_and_payment_preservation(self):
        # Add package pricing rule (24h = 1299 INR, extra guest 300 INR) on Branch A to test package multi-day extension
        db.session.add(
            BranchPricingRule(
                branch_id=self.branch_a.id,
                category_id=self.cat_a.id,
                is_ac=True,
                duration_hours=24,
                package_price=Decimal("1299.00"),
                included_occupancy=2,
                max_occupancy=4,
                extra_person_fee=Decimal("300.00"),
                is_active=True,
            )
        )
        self.branch_a.cleaning_buffer_minutes = 30
        db.session.commit()

        day1 = (datetime.now(timezone.utc) + timedelta(days=4)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        day2 = day1 + timedelta(days=1)
        day3 = day1 + timedelta(days=2)

        # Customer 1 books Room A1 for 24h (1 full day = 1299.00), pays 1299.00, confirmed & checked in
        b1_res = self.client.post(
            "/api/bookings",
            headers=self._auth(self.mgr_a_tok),
            json={
                "user_id": self.cust_1.id,
                "room_id": self.room_a1.id,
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
        self.assertEqual(b1_res.status_code, 201)
        b1_id = b1_res.get_json()["booking"]["id"]
        self.assertEqual(
            self.client.patch(f"/api/bookings/{b1_id}/check-in", headers=self._auth(self.mgr_a_tok)).status_code,
            200,
        )

        # Customer 2 has confirmed reservation on Day 3 + 15m (violates Day 2 -> Day 3 + 30m turnaround!)
        b2_res = self.client.post(
            "/api/bookings",
            headers=self._auth(self.mgr_a_tok),
            json={
                "user_id": self.cust_2.id,
                "room_id": self.room_a1.id,
                "booking_type": "full_day",
                "booking_source": "offline",
                "check_in_at": (day3 + timedelta(minutes=15)).isoformat(),
                "check_out_at": (day3 + timedelta(days=1, minutes=15)).isoformat(),
                "confirm": True,
            },
        )
        self.assertEqual(b2_res.status_code, 201)
        b2_id = b2_res.get_json()["booking"]["id"]

        # Extending Customer 1 by +1 day into Day 3 is REJECTED due to turnaround conflict with Customer 2
        blocked_ext = self.client.patch(
            f"/api/bookings/{b1_id}/extend",
            headers=self._auth(self.mgr_a_tok),
            json={"extend_days": 1},
        )
        self.assertEqual(blocked_ext.status_code, 409)
        self.assertEqual(blocked_ext.get_json()["error"], "booking_conflict")

        # Cancel Customer 2's booking -> cancelled reservation releases inventory immediately
        self.assertEqual(
            self.client.patch(
                f"/api/bookings/{b2_id}/cancel",
                headers=self._auth(self.mgr_a_tok),
                json={"cancellation_reason": "Guest postponed"},
            ).status_code,
            200,
        )

        # Also verify a no-show booking on Room A2 doesn't block Room A2
        ns_res = self.client.post(
            "/api/bookings",
            headers=self._auth(self.mgr_a_tok),
            json={
                "user_id": self.cust_2.id,
                "room_id": self.room_a2.id,
                "booking_type": "full_day",
                "booking_source": "offline",
                "check_in_at": day2.isoformat(),
                "check_out_at": day3.isoformat(),
                "confirm": True,
            },
        )
        ns_id = ns_res.get_json()["booking"]["id"]
        self.assertEqual(
            self.client.patch(
                f"/api/bookings/{ns_id}/no-show",
                headers=self._auth(self.mgr_a_tok),
                json={"enforce_cutoff": False, "no_show_reason": "Guest did not arrive"},
            ).status_code,
            200,
        )
        a2_avail = self.client.get(
            f"/api/rooms/availability?branch_id={self.branch_a.id}&room_id={self.room_a2.id}&check_in_at={urlencode({'x': day2.isoformat()})[2:]}&check_out_at={urlencode({'x': day3.isoformat()})[2:]}",
            headers=self._auth(self.mgr_a_tok),
        ).get_json()
        self.assertEqual(a2_avail["available_count"], 1)

        # Now extending Customer 1 by +1 day succeeds on the same Room A1!
        ok_ext = self.client.patch(
            f"/api/bookings/{b1_id}/extend",
            headers=self._auth(self.mgr_a_tok),
            json={"extend_days": 1, "reason": "Guest requested +24h extension"},
        )
        self.assertEqual(ok_ext.status_code, 200)
        ext_data = ok_ext.get_json()["booking"]
        self.assertEqual(ext_data["room_id"], self.room_a1.id)
        self.assertEqual(ext_data["room"]["status"], "occupied")
        self.assertEqual(ext_data["duration_units"], 2)
        self.assertEqual(ext_data["total_amount"], 2598.0)
        self.assertEqual(ext_data["paid_amount"], 1299.0)
        self.assertEqual(ext_data["outstanding_balance"], 1299.0)

        # Original Payment row preserved intact
        payments = db.session.execute(
            db.select(Payment).where(Payment.booking_id == b1_id)
        ).scalars().all()
        self.assertEqual(len(payments), 1)
        self.assertEqual(Decimal(str(payments[0].amount)), Decimal("1299.00"))

        # Audit trail logged
        ext_audit = db.session.execute(
            db.select(AdminAuditLog).where(AdminAuditLog.action == "booking_extended")
        ).scalars().first()
        self.assertIsNotNone(ext_audit)
        self.assertEqual(ext_audit.actor_user_id, self.mgr_a.id)

    def test_concurrent_booking_requests_cannot_allocate_same_room(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            db_file = Path(tmpdir) / "concurrent_turnaround.db"
            c_app = create_app(
                {
                    "TESTING": True,
                    "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
                    "SECRET_KEY": "test-secret-key-at-least-32-bytes-long",
                    "JWT_SECRET_KEY": "test-jwt-secret-key-at-least-32-bytes-long",
                }
            )
            with c_app.app_context():
                db.create_all()
                b = Branch(
                    name="SingleRoomBranch",
                    code="SRB-1",
                    city="Hyderabad",
                    country="India",
                    phone="+919000000099",
                    is_active=True,
                    cleaning_buffer_minutes=30,
                )
                db.session.add(b)
                db.session.flush()
                cat = RoomCategory(
                    branch_id=b.id,
                    name="Deluxe",
                    base_hourly_rate=Decimal("700.00"),
                    base_full_day_rate=Decimal("2100.00"),
                    max_occupancy=3,
                    min_booking_hours=1,
                    is_active=True,
                )
                db.session.add(cat)
                db.session.flush()
                room = Room(
                    branch_id=b.id,
                    category_id=cat.id,
                    room_number="301",
                    status="available",
                    is_active=True,
                    is_ac=True,
                )
                u1 = User(
                    full_name="Race One",
                    email="race1@example.com",
                    phone="+919777777771",
                    role="customer",
                    is_active=True,
                )
                u1.set_password("RacePass#123")
                u2 = User(
                    full_name="Race Two",
                    email="race2@example.com",
                    phone="+919777777772",
                    role="customer",
                    is_active=True,
                )
                u2.set_password("RacePass#123")
                db.session.add_all([room, u1, u2])
                db.session.commit()
                b_id, cat_id, u1_id, u2_id = b.id, cat.id, u1.id, u2.id
                db.session.remove()
                db.engine.dispose()

            ci = (datetime.now(timezone.utc) + timedelta(days=3)).replace(
                hour=10, minute=0, second=0, microsecond=0
            )
            co = ci + timedelta(hours=2)
            # Second booking starts inside 30-min turnaround window
            ci_t = co + timedelta(minutes=10)
            co_t = ci_t + timedelta(hours=2)

            from app.services import availability as avail_svc

            orig_lock_room = avail_svc.lock_room_for_update
            room_row_lock = threading.Lock()
            barrier = threading.Barrier(2)
            results: list[int] = []
            lock = threading.Lock()

            def _serialized_sqlite_room_lock(rid: int):
                room_row_lock.acquire()
                return orig_lock_room(rid)

            def _worker(uid: int, w_ci: datetime, w_co: datetime):
                with c_app.app_context():
                    tok = create_access_token(
                        identity=str(uid),
                        additional_claims={"role": "customer", "token_version": 0},
                    )
                    client = c_app.test_client()
                    barrier.wait(timeout=10)
                    try:
                        res = client.post(
                            "/api/public/bookings",
                            headers={"Idempotency-Key": str(uuid.uuid4()), "Authorization": f"Bearer {tok}"},
                            json={
                                "branch_id": b_id,
                                "category_id": cat_id,
                                "is_ac": True,
                                "booking_type": "hourly",
                                "check_in_at": w_ci.isoformat(),
                                "check_out_at": w_co.isoformat(),
                                "guest_count": 1,
                                "full_name": f"Guest {uid}",
                                "email": f"raceguest{uid}@example.com",
                                "phone": f"987650010{uid}",
                                "phone_country": "IN",
                            },
                        )
                        with lock:
                            results.append(res.status_code)
                    finally:
                        db.session.remove()
                        if room_row_lock.locked():
                            room_row_lock.release()

            with patch(
                "app.services.availability.lock_room_for_update",
                side_effect=_serialized_sqlite_room_lock,
            ):
                t1 = threading.Thread(target=_worker, args=(u1_id, ci, co))
                t2 = threading.Thread(target=_worker, args=(u2_id, ci_t, co_t))
                t1.start()
                t2.start()
                t1.join(timeout=10)
                t2.join(timeout=10)

            self.assertEqual(sorted(results), [201, 409])
            with c_app.app_context():
                self.assertEqual(db.session.query(Booking).count(), 1)
                db.session.remove()
                db.engine.dispose()

    def test_concurrent_extension_and_new_booking_serialize_on_same_room(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            db_file = Path(tmpdir) / "concurrent_ext_booking.db"
            c_app = create_app(
                {
                    "TESTING": True,
                    "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
                    "SECRET_KEY": "test-secret-key-at-least-32-bytes-long",
                    "JWT_SECRET_KEY": "test-jwt-secret-key-at-least-32-bytes-long",
                }
            )
            ci = (datetime.now(timezone.utc) + timedelta(days=3)).replace(
                hour=10, minute=0, second=0, microsecond=0
            )
            co = ci + timedelta(days=1)
            next_ci = co + timedelta(hours=1)
            next_co = next_ci + timedelta(hours=2)

            with c_app.app_context():
                db.create_all()
                b = Branch(
                    name="ExtRaceBranch",
                    code="ERB-1",
                    city="Hyderabad",
                    country="India",
                    phone="+919000000088",
                    is_active=True,
                    cleaning_buffer_minutes=0,
                )
                db.session.add(b)
                db.session.flush()
                cat = RoomCategory(
                    branch_id=b.id,
                    name="Deluxe",
                    base_hourly_rate=Decimal("700.00"),
                    base_full_day_rate=Decimal("2100.00"),
                    max_occupancy=3,
                    min_booking_hours=1,
                    is_active=True,
                )
                db.session.add(cat)
                db.session.flush()
                room = Room(
                    branch_id=b.id,
                    category_id=cat.id,
                    room_number="401",
                    status="available",
                    is_active=True,
                    is_ac=True,
                )
                owner = User(
                    full_name="Race Owner",
                    email="race.owner@hotelhgrand.com",
                    phone="+919888888801",
                    role="owner",
                    is_active=True,
                )
                owner.set_password("RacePass#123")
                guest = User(
                    full_name="Race Guest",
                    email="race.guest@example.com",
                    phone="+919888888802",
                    role="customer",
                    is_active=True,
                )
                guest.set_password("RacePass#123")
                db.session.add_all([room, owner, guest])
                db.session.flush()
                existing_booking = Booking(
                    booking_reference="HGR-EXT-RACE-1",
                    branch_id=b.id,
                    room_id=room.id,
                    user_id=guest.id,
                    booking_type="full_day",
                    booking_source="walk_in",
                    status="confirmed",
                    check_in_at=ci,
                    check_out_at=co,
                    guest_count=1,
                    duration_units=1,
                    unit_rate=Decimal("2100.00"),
                    total_amount=Decimal("2100.00"),
                )
                db.session.add(existing_booking)
                db.session.commit()
                b_id, cat_id, owner_id, guest_id, existing_id = (
                    b.id,
                    cat.id,
                    owner.id,
                    guest.id,
                    existing_booking.id,
                )
                db.session.remove()
                db.engine.dispose()

            from app.services import availability as avail_svc

            orig_lock_room = avail_svc.lock_room_for_update
            room_row_lock = threading.Lock()
            barrier = threading.Barrier(2)
            ext_results: list[int] = []
            book_results: list[int] = []
            res_lock = threading.Lock()

            def _serialized_room_lock(rid: int):
                room_row_lock.acquire()
                return orig_lock_room(rid)

            def _extend_worker():
                with c_app.app_context():
                    tok = create_access_token(
                        identity=str(owner_id),
                        additional_claims={"role": "owner", "token_version": 0},
                    )
                    client = c_app.test_client()
                    barrier.wait(timeout=10)
                    try:
                        res = client.patch(
                            f"/api/bookings/{existing_id}/extend",
                            headers={"Authorization": f"Bearer {tok}"},
                            json={"extend_days": 1, "reason": "Concurrent +24h race"},
                        )
                        with res_lock:
                            ext_results.append(res.status_code)
                    finally:
                        db.session.remove()
                        if room_row_lock.locked():
                            room_row_lock.release()

            def _book_worker():
                with c_app.app_context():
                    tok = create_access_token(
                        identity=str(guest_id),
                        additional_claims={"role": "customer", "token_version": 0},
                    )
                    client = c_app.test_client()
                    barrier.wait(timeout=10)
                    try:
                        res = client.post(
                            "/api/public/bookings",
                            headers={
                                "Idempotency-Key": str(uuid.uuid4()),
                                "Authorization": f"Bearer {tok}",
                            },
                            json={
                                "branch_id": b_id,
                                "category_id": cat_id,
                                "is_ac": True,
                                "booking_type": "hourly",
                                "check_in_at": next_ci.isoformat(),
                                "check_out_at": next_co.isoformat(),
                                "guest_count": 1,
                                "full_name": "Race Guest",
                                "email": "race.guest@example.com",
                                "phone": "9888888802",
                                "phone_country": "IN",
                            },
                        )
                        with res_lock:
                            book_results.append(res.status_code)
                    finally:
                        db.session.remove()
                        if room_row_lock.locked():
                            room_row_lock.release()

            with patch(
                "app.services.availability.lock_room_for_update",
                side_effect=_serialized_room_lock,
            ):
                t1 = threading.Thread(target=_extend_worker)
                t2 = threading.Thread(target=_book_worker)
                t1.start()
                t2.start()
                t1.join(timeout=10)
                t2.join(timeout=10)

            combined = sorted(ext_results + book_results)
            self.assertIn(combined, ([200, 409], [201, 409]))
            with c_app.app_context():
                ext_row = db.session.get(Booking, existing_id)
                total_bookings = db.session.query(Booking).count()
                if combined == [200, 409]:
                    self.assertEqual(ext_row.duration_units, 2)
                    self.assertEqual(total_bookings, 1)
                else:
                    self.assertEqual(ext_row.duration_units, 1)
                    self.assertEqual(total_bookings, 2)
                db.session.remove()
                db.engine.dispose()


if __name__ == "__main__":
    unittest.main()
