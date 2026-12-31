import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from flask_jwt_extended import create_access_token
from sqlalchemy import event

from app import create_app
from app.extensions import db
from app.models import Booking, Branch, Payment, Room, RoomCategory, User


IST = timezone(timedelta(hours=5, minutes=30))


class TestOperationsSummaryPerformance(unittest.TestCase):
    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "SECRET_KEY": "test-secret-key-0123456789abcdef0123456789",
            }
        )
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        self.client = self.app.test_client()

        self.branch_a = Branch(
            name="Hayathnagar",
            code="HGR-HYD-03",
            city="Hyderabad",
            state="Telangana",
            country="India",
            phone="8374973439",
            is_active=True,
        )
        self.branch_b = Branch(
            name="LB Nagar",
            code="HGR-HYD-04",
            city="Hyderabad",
            state="Telangana",
            country="India",
            phone="9963868833",
            is_active=True,
        )
        self.branch_empty = Branch(
            name="Empty Branch",
            code="HGR-HYD-99",
            city="Hyderabad",
            state="Telangana",
            country="India",
            phone="9000000000",
            is_active=True,
        )
        db.session.add_all([self.branch_a, self.branch_b, self.branch_empty])
        db.session.flush()

        self.owner = User(
            full_name="Owner Admin",
            email="owner@test.com",
            phone="+919876500001",
            role="owner",
            password_hash="hashed",
            is_active=True,
        )
        self.manager_a = User(
            full_name="Manager A",
            email="mgra@test.com",
            phone="+919876500002",
            role="branch_manager",
            branch_id=self.branch_a.id,
            password_hash="hashed",
            is_active=True,
        )
        self.customer = User(
            full_name="Guest One",
            email="guest@test.com",
            phone="+919876500003",
            role="customer",
            password_hash=None,
            is_active=True,
        )
        db.session.add_all([self.owner, self.manager_a, self.customer])
        db.session.flush()

        self.cat_a = RoomCategory(
            branch_id=self.branch_a.id,
            name="Standard",
            base_hourly_rate=Decimal("350.00"),
            base_full_day_rate=Decimal("1200.00"),
            max_occupancy=2,
            is_active=True,
        )
        self.cat_b = RoomCategory(
            branch_id=self.branch_b.id,
            name="Standard",
            base_hourly_rate=Decimal("400.00"),
            base_full_day_rate=Decimal("1400.00"),
            max_occupancy=2,
            is_active=True,
        )
        db.session.add_all([self.cat_a, self.cat_b])
        db.session.flush()

        self.room_a = Room(
            branch_id=self.branch_a.id,
            category_id=self.cat_a.id,
            room_number="101",
            is_ac=True,
            is_active=True,
            status="available",
        )
        self.room_b = Room(
            branch_id=self.branch_b.id,
            category_id=self.cat_b.id,
            room_number="201",
            is_ac=True,
            is_active=True,
            status="available",
        )
        db.session.add_all([self.room_a, self.room_b])
        db.session.flush()

        now_ist = datetime.now(IST)
        self.today_key = now_ist.date().isoformat()
        day_start_utc = datetime(
            now_ist.year, now_ist.month, now_ist.day, 0, 0, 0, tzinfo=IST
        ).astimezone(timezone.utc)
        now_utc = datetime.now(timezone.utc)

        # Create 105 historical checked_out bookings in branch_a so queues beyond 100 are verified
        historical = []
        for idx in range(105):
            ci = now_utc + timedelta(days=idx + 5)
            historical.append(
                Booking(
                    booking_reference=f"HGR-HIST-{idx:03d}",
                    branch_id=self.branch_a.id,
                    room_id=self.room_a.id,
                    user_id=self.customer.id,
                    booking_type="hourly",
                    booking_source="online",
                    status="checked_out",
                    check_in_at=ci,
                    check_out_at=ci + timedelta(hours=2),
                    guest_count=1,
                    duration_units=2,
                    unit_rate=Decimal("350.00"),
                    total_amount=Decimal("700.00"),
                )
            )
        db.session.add_all(historical)

        # Actionable bookings across branch_a and branch_b
        self.b_pending_today = Booking(
            booking_reference="HGR-PEND-A",
            branch_id=self.branch_a.id,
            room_id=self.room_a.id,
            user_id=self.customer.id,
            booking_type="hourly",
            booking_source="online",
            status="pending",
            check_in_at=day_start_utc + timedelta(hours=10),
            check_out_at=day_start_utc + timedelta(hours=12),
            guest_count=2,
            duration_units=2,
            unit_rate=Decimal("350.00"),
            total_amount=Decimal("700.00"),
        )
        self.b_confirmed_today = Booking(
            booking_reference="HGR-CONF-A",
            branch_id=self.branch_a.id,
            room_id=self.room_a.id,
            user_id=self.customer.id,
            booking_type="hourly",
            booking_source="online",
            status="confirmed",
            check_in_at=now_utc - timedelta(hours=1),
            check_out_at=now_utc + timedelta(hours=2),
            guest_count=1,
            duration_units=3,
            unit_rate=Decimal("350.00"),
            total_amount=Decimal("1050.00"),
        )
        self.b_checked_in_b = Booking(
            booking_reference="HGR-IN-B",
            branch_id=self.branch_b.id,
            room_id=self.room_b.id,
            user_id=self.customer.id,
            booking_type="hourly",
            booking_source="walk_in",
            status="checked_in",
            check_in_at=now_utc - timedelta(hours=3),
            check_out_at=now_utc - timedelta(minutes=30),
            guest_count=1,
            duration_units=2,
            unit_rate=Decimal("400.00"),
            total_amount=Decimal("800.00"),
        )
        db.session.add_all([self.b_pending_today, self.b_confirmed_today, self.b_checked_in_b])
        db.session.flush()

        p_a = Payment(
            booking_id=self.b_confirmed_today.id,
            branch_id=self.branch_a.id,
            user_id=self.customer.id,
            amount=Decimal("1050.00"),
            refunded_amount=Decimal("150.00"),
            currency="INR",
            payment_method="upi",
            status="partially_refunded",
        )
        p_b = Payment(
            booking_id=self.b_checked_in_b.id,
            branch_id=self.branch_b.id,
            user_id=self.customer.id,
            amount=Decimal("800.00"),
            currency="INR",
            payment_method="cash",
            status="completed",
        )
        db.session.add_all([p_a, p_b])
        db.session.commit()

        self.owner_headers = {
            "Authorization": f"Bearer {create_access_token(identity=str(self.owner.id), additional_claims={'role': 'owner'})}"
        }
        self.mgr_a_headers = {
            "Authorization": f"Bearer {create_access_token(identity=str(self.manager_a.id), additional_claims={'role': 'branch_manager', 'branch_id': self.branch_a.id})}"
        }

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def test_owner_operations_summary_includes_queues_beyond_100_and_all_branch_metrics(self):
        resp = self.client.get(
            f"/api/bookings/operations-summary?date={self.today_key}",
            headers=self.owner_headers,
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()

        self.assertEqual(data["kpis"]["checked_in"], 1)
        self.assertEqual(data["kpis"]["pending_today"], 1)
        self.assertEqual(data["kpis"]["confirmed_today"], 1)
        self.assertEqual(data["queue_counts"]["pending"], 1)
        self.assertEqual(data["queue_counts"]["departures"], 1)

        pending_refs = [item["booking"]["booking_reference"] for item in data["queues"]["pending"]]
        self.assertEqual(pending_refs, ["HGR-PEND-A"])

        dep_items = data["queues"]["departures"]
        self.assertEqual(len(dep_items), 1)
        self.assertEqual(dep_items[0]["booking"]["booking_reference"], "HGR-IN-B")
        self.assertTrue(dep_items[0]["is_overdue_departure"])

        # Grouped owner metrics include all active branches, including empty branch
        bm = data["branch_metrics"]
        self.assertEqual(bm[str(self.branch_a.id)]["total_bookings"], 107)
        self.assertEqual(bm[str(self.branch_a.id)]["payment_summary"]["gross_collected_amount"], 1050.0)
        self.assertEqual(bm[str(self.branch_a.id)]["payment_summary"]["total_refunded_amount"], 150.0)
        self.assertEqual(bm[str(self.branch_a.id)]["payment_summary"]["net_collected_amount"], 900.0)
        self.assertEqual(bm[str(self.branch_b.id)]["total_bookings"], 1)
        self.assertEqual(bm[str(self.branch_b.id)]["payment_summary"]["net_collected_amount"], 800.0)
        self.assertEqual(bm[str(self.branch_empty.id)]["total_bookings"], 0)
        self.assertEqual(bm[str(self.branch_empty.id)]["payment_summary"]["net_collected_amount"], 0.0)

    def test_branch_manager_isolation_and_no_owner_branch_metrics(self):
        # Attempting to read branch_b as manager_a must be forbidden
        forbidden = self.client.get(
            f"/api/bookings/operations-summary?branch_id={self.branch_b.id}",
            headers=self.mgr_a_headers,
        )
        self.assertEqual(forbidden.status_code, 403)

        resp = self.client.get(
            f"/api/bookings/operations-summary?date={self.today_key}&include_branch_metrics=true",
            headers=self.mgr_a_headers,
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["branch_id"], self.branch_a.id)
        self.assertEqual(data["branch_metrics"], {})
        self.assertEqual(data["kpis"]["checked_in"], 0)
        self.assertEqual(data["kpis"]["pending_today"], 1)
        self.assertEqual(data["queue_counts"]["departures"], 0)

    def test_bookings_list_uses_joinedload_and_skips_expiration_sweep(self):
        queries = []

        def _capture(_conn, _cur, stmt, _params, _ctx, _many):
            queries.append(stmt)

        event.listen(db.engine, "before_cursor_execute", _capture)
        try:
            resp = self.client.get(
                "/api/bookings?page=1&limit=15",
                headers=self.owner_headers,
            )
        finally:
            event.remove(db.engine, "before_cursor_execute", _capture)

        self.assertEqual(resp.status_code, 200)
        # token_blocklist + count + main SELECT (with JOINs) + payments selectinload = 4
        self.assertLessEqual(len(queries), 5, f"Unexpected query count: {len(queries)}")
        self.assertEqual(resp.get_json()["pagination"]["total"], 108)

    def test_payment_summary_sql_aggregation_matches_exact_totals(self):
        resp = self.client.get(
            f"/api/payments/summary?start_date={self.today_key}&end_date={self.today_key}",
            headers=self.owner_headers,
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["gross_collected_amount"], 1850.0)
        self.assertEqual(data["total_refunded_amount"], 150.0)
        self.assertEqual(data["net_collected_amount"], 1700.0)
        self.assertEqual(data["total_payments"], 2)


if __name__ == "__main__":
    unittest.main()
