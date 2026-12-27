import unittest

from flask_jwt_extended import create_access_token
from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import AdminAuditLog, Branch, HotelMediaAsset, RoomCategory, User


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

    def test_public_media_manifest_excludes_inactive_and_deleted_branches(self):
        with self.app.app_context():
            b2 = db.session.get(Branch, 2)
            b2.is_active = False
            db.session.add_all(
                [
                    HotelMediaAsset(
                        slot_type="branch_photo",
                        branch_id=2,
                        title="Inactive Panjagutta Photo",
                        storage_backend="local",
                        storage_key="a" * 32 + ".jpg",
                        is_active=True,
                    ),
                    HotelMediaAsset(
                        slot_type="branch_photo",
                        branch_id=3,
                        title="Active Hayathnagar Photo",
                        storage_backend="local",
                        storage_key="b" * 32 + ".jpg",
                        is_active=True,
                    ),
                    HotelMediaAsset(
                        slot_type="gallery",
                        branch_id=None,
                        title="Company Lobby",
                        storage_backend="local",
                        storage_key="c" * 32 + ".jpg",
                        is_active=True,
                    ),
                ]
            )
            db.session.commit()

        manifest = self.client.get("/api/public/media").get_json()["media"]
        self.assertNotIn("2", manifest["branches"])
        self.assertIn("3", manifest["branches"])
        self.assertEqual(len(manifest["company_gallery"]), 1)

    def test_owner_can_update_and_delete_branch_image_names_with_rbac(self):
        with self.app.app_context():
            b3_photo = HotelMediaAsset(
                slot_type="branch_photo",
                branch_id=3,
                title="Old Hayathnagar Cover",
                alt="Old alt",
                storage_backend="local",
                storage_key="d" * 32 + ".jpg",
                is_active=True,
            )
            b3_gallery = HotelMediaAsset(
                slot_type="gallery",
                branch_id=3,
                gallery_category="interior",
                title="Lobby Old",
                alt="Lobby alt",
                storage_backend="local",
                storage_key="e" * 32 + ".jpg",
                is_active=True,
            )
            db.session.add_all([b3_photo, b3_gallery])
            db.session.commit()
            photo_uuid = b3_photo.asset_uuid
            gallery_uuid = b3_gallery.asset_uuid

        # Branch manager cannot edit branch_photo slot metadata
        mgr_blocked = self.client.patch(
            f"/api/media/{photo_uuid}",
            headers={"Authorization": f"Bearer {self.manager_token}"},
            json={"title": "Manager Hack"},
        )
        self.assertEqual(mgr_blocked.status_code, 403)

        # Owner can update branch_photo name & alt
        owner_upd = self.client.patch(
            f"/api/media/{photo_uuid}",
            headers={"Authorization": f"Bearer {self.owner_token}"},
            json={"title": "Hayathnagar Grand Entrance", "alt": "Refreshed exterior"},
        )
        self.assertEqual(owner_upd.status_code, 200)
        self.assertEqual(owner_upd.get_json()["asset"]["title"], "Hayathnagar Grand Entrance")

        # Owner can update gallery photo title & category, then delete it
        gal_upd = self.client.patch(
            f"/api/media/{gallery_uuid}",
            headers={"Authorization": f"Bearer {self.owner_token}"},
            json={"title": "Hayathnagar AC Suite", "gallery_category": "ac"},
        )
        self.assertEqual(gal_upd.status_code, 200)
        self.assertEqual(gal_upd.get_json()["asset"]["title"], "Hayathnagar AC Suite")
        self.assertEqual(gal_upd.get_json()["asset"]["category"], "ac")

        gal_del = self.client.delete(
            f"/api/media/gallery/{gallery_uuid}",
            headers={"Authorization": f"Bearer {self.owner_token}"},
        )
        self.assertEqual(gal_del.status_code, 200)

        # Owner can update a Built-in Default slot image name/title and delete/hide a default slot
        slot_meta = self.client.put(
            "/api/media/slots/ac_room/metadata",
            headers={"Authorization": f"Bearer {self.owner_token}"},
            json={
                "branch_id": 3,
                "title": "Hayathnagar Deluxe AC Room",
                "alt": "Clean deluxe AC room",
                "fallback_url": "/assets/ac-room-hayathnagar.jpg",
            },
        )
        self.assertEqual(slot_meta.status_code, 200)
        slot_asset = slot_meta.get_json()["asset"]
        self.assertEqual(slot_asset["title"], "Hayathnagar Deluxe AC Room")
        self.assertEqual(slot_asset["url"], "/assets/ac-room-hayathnagar.jpg")

        slot_hide = self.client.delete(
            "/api/media/slots/ac_room?branch_id=3&hide_default=1",
            headers={"Authorization": f"Bearer {self.owner_token}"},
        )
        self.assertEqual(slot_hide.status_code, 200)
        pub_after = self.client.get("/api/public/media").get_json()["media"]
        self.assertTrue(pub_after["branches"]["3"]["ac_room"]["hidden"])
        self.assertEqual(pub_after["branches"]["3"]["ac_room"]["url"], "")


if __name__ == "__main__":
    unittest.main()
