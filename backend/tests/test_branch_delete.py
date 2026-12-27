import unittest

from flask_jwt_extended import create_access_token
from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import AdminAuditLog, Branch, RoomCategory, User


class TestBranchDelete(unittest.TestCase):
    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "SECRET_KEY": "test-secret-key-for-branch-delete-tests-0123456789",
            }
        )
        self.client = self.app.test_client()
        with self.app.app_context():
            db.create_all()
            # Seed 4 core branches + 1 expansion branch (id=5) + 1 branch with a category (id=6)
            for idx, (name, code) in enumerate(
                [
                    ("Hastinapuram", "HGR-HYD-01"),
                    ("Panjagutta", "HGR-HYD-02"),
                    ("Hayathnagar", "HGR-HYD-03"),
                    ("LB Nagar", "HGR-HYD-04"),
                    ("Kukatpally Expansion", "HGR-HYD-05"),
                    ("Gachibowli Linked", "HGR-HYD-06"),
                ],
                start=1,
            ):
                db.session.add(
                    Branch(
                        id=idx,
                        name=name,
                        code=code,
                        city="Hyderabad",
                        state="Telangana",
                        country="India",
                        phone="9876543210",
                        is_active=True,
                    )
                )
            db.session.add(
                RoomCategory(
                    branch_id=6,
                    name="Standard",
                    max_occupancy=4,
                    is_active=True,
                )
            )
            owner = User(
                full_name="Test Owner",
                email="owner@test.local",
                password_hash=generate_password_hash("StrongPass!123"),
                role="owner",
                is_active=True,
            )
            manager = User(
                full_name="Test Manager",
                email="mgr@test.local",
                password_hash=generate_password_hash("StrongPass!123"),
                role="branch_manager",
                branch_id=3,
                is_active=True,
            )
            db.session.add_all([owner, manager])
            db.session.commit()
            self.owner_token = create_access_token(
                identity=str(owner.id),
                additional_claims={"role": owner.role, "tv": owner.token_version},
            )
            self.manager_token = create_access_token(
                identity=str(manager.id),
                additional_claims={"role": manager.role, "tv": manager.token_version},
            )

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    def test_delete_requires_owner_role(self):
        self.assertEqual(self.client.delete("/api/branches/5").status_code, 401)
        resp = self.client.delete(
            "/api/branches/5",
            headers={"Authorization": f"Bearer {self.manager_token}"},
        )
        self.assertEqual(resp.status_code, 403)

    def test_delete_blocks_protected_core_branch(self):
        for core_id in (3, 4):
            resp = self.client.delete(
                f"/api/branches/{core_id}",
                headers={"Authorization": f"Bearer {self.owner_token}"},
            )
            self.assertEqual(resp.status_code, 409)
            self.assertEqual(resp.get_json().get("error"), "core_branch_protected")

    def test_non_core_branch_1_is_no_longer_protected(self):
        resp = self.client.delete(
            "/api/branches/1",
            headers={"Authorization": f"Bearer {self.owner_token}"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json().get("deleted_branch_id"), 1)

    def test_delete_blocks_branch_with_linked_records(self):
        resp = self.client.delete(
            "/api/branches/6",
            headers={"Authorization": f"Bearer {self.owner_token}"},
        )
        self.assertEqual(resp.status_code, 409)
        body = resp.get_json()
        self.assertEqual(body.get("error"), "branch_deletion_blocked")
        self.assertEqual(body["blockers"]["room_categories"], 1)

    def test_delete_removes_empty_expansion_branch_and_records_audit(self):
        resp = self.client.delete(
            "/api/branches/5",
            headers={"Authorization": f"Bearer {self.owner_token}"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json().get("deleted_branch_id"), 5)
        with self.app.app_context():
            self.assertIsNone(db.session.get(Branch, 5))
            audit = db.session.execute(
                db.select(AdminAuditLog).where(AdminAuditLog.action == "branch_deleted")
            ).scalar_one_or_none()
            self.assertIsNotNone(audit)
            self.assertEqual(audit.target_id, "5")

    def test_delete_returns_404_for_missing_branch(self):
        resp = self.client.delete(
            "/api/branches/999",
            headers={"Authorization": f"Bearer {self.owner_token}"},
        )
        self.assertEqual(resp.status_code, 404)


if __name__ == "__main__":
    unittest.main()
