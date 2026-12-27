import unittest

from flask_jwt_extended import create_access_token
from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import AdminAuditLog, Booking, Branch, Room, RoomCategory, User


class TestBulkRoomDelete(unittest.TestCase):
    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "SECRET_KEY": "test-secret-key-for-bulk-room-delete-tests-01234567",
            }
        )
        self.client = self.app.test_client()
        with self.app.app_context():
            db.create_all()
            b1 = Branch(
                id=1,
                name="Hayathnagar",
                code="HGR-HYD-03",
                city="Hyderabad",
                state="Telangana",
                country="India",
                phone="9876543210",
                is_active=True,
            )
            cat1 = RoomCategory(branch_id=1, name="Standard", max_occupancy=4, is_active=True)
            db.session.add_all([b1, cat1])
            db.session.flush()
            r1 = Room(branch_id=1, category_id=cat1.id, room_number="101", is_ac=True, is_active=True)
            r2 = Room(branch_id=1, category_id=cat1.id, room_number="102", is_ac=True, is_active=True)
            r3 = Room(branch_id=1, category_id=cat1.id, room_number="103", is_ac=False, is_active=True)
            owner = User(
                full_name="Owner",
                email="owner@test.local",
                password_hash=generate_password_hash("StrongPass!123"),
                role="owner",
                is_active=True,
            )
            guest = User(
                full_name="Guest",
                email="guest@test.local",
                password_hash=None,
                role="customer",
                is_active=True,
            )
            db.session.add_all([r1, r2, r3, owner, guest])
            db.session.flush()

            from datetime import datetime, timedelta, timezone

            now = datetime.now(timezone.utc)
            db.session.add(
                Booking(
                    booking_reference="HGR-TEST-001",
                    branch_id=1,
                    room_id=r3.id,
                    user_id=guest.id,
                    booking_type="full_day",
                    booking_source="online",
                    status="confirmed",
                    check_in_at=now + timedelta(days=1),
                    check_out_at=now + timedelta(days=2),
                    duration_units=1,
                    unit_rate=1000,
                    total_amount=1000,
                    guest_count=2,
                )
            )
            db.session.commit()
            self.r1_id, self.r2_id, self.r3_id = r1.id, r2.id, r3.id
            self.owner_token = create_access_token(
                identity=str(owner.id),
                additional_claims={"role": owner.role, "tv": owner.token_version},
            )

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    def test_bulk_delete_removes_unlinked_skips_booked_and_logs_audit(self):
        resp = self.client.post(
            "/api/rooms/bulk-delete",
            headers={"Authorization": f"Bearer {self.owner_token}"},
            json={"room_ids": [self.r1_id, self.r2_id, self.r3_id, 999]},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["deleted_count"], 2)
        self.assertEqual(sorted(body["deleted_ids"]), sorted([self.r1_id, self.r2_id]))
        self.assertEqual(len(body["skipped_rooms"]), 1)
        self.assertEqual(body["skipped_rooms"][0]["id"], self.r3_id)
        self.assertEqual(body["not_found_ids"], [999])

        with self.app.app_context():
            self.assertIsNone(db.session.get(Room, self.r1_id))
            self.assertIsNone(db.session.get(Room, self.r2_id))
            self.assertIsNotNone(db.session.get(Room, self.r3_id))
            audit = db.session.execute(
                db.select(AdminAuditLog).where(AdminAuditLog.action == "rooms_bulk_deleted")
            ).scalar_one_or_none()
            self.assertIsNotNone(audit)

    def test_bulk_delete_returns_409_when_all_selected_rooms_have_bookings(self):
        resp = self.client.post(
            "/api/rooms/bulk-delete",
            headers={"Authorization": f"Bearer {self.owner_token}"},
            json={"room_ids": [self.r3_id]},
        )
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.get_json()["error"], "rooms_in_use")


if __name__ == "__main__":
    unittest.main()
