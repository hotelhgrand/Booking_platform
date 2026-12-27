import datetime
import io
import json
import logging
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

from flask_migrate import downgrade, stamp, upgrade
from sqlalchemy import inspect as sa_inspect, text

from app import create_app
from app.extensions import db
from app.models import Branch, Expense, HotelMediaAsset, User
from app.services import expense_receipts, hotel_media_service, supabase_storage_service


def _make_valid_png(width: int = 360, height: int = 240) -> bytes:
    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw_row = b"\x00" + (b"\x14\x2d\x4e" * width)
    idat = zlib.compress(raw_row * height)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", idat)
        + _chunk(b"IEND", b"")
    )


class TestSupabaseStorageIntegration(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self._tmpdir.name)
        self._db_path = base / "supabase_storage_test.db"

        self.objects: dict[tuple[str, str], dict] = {}
        self.app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": f"sqlite:///{self._db_path.as_posix()}",
                "SQLALCHEMY_ENGINE_OPTIONS": {
                    "connect_args": {"check_same_thread": False, "timeout": 15}
                },
                "SECRET_KEY": "test-secret-key-at-least-32-bytes-long",
                "JWT_SECRET_KEY": "test-jwt-secret-key-at-least-32-bytes-long",
                "SUPABASE_URL": "https://testproj.supabase.co",
                "SUPABASE_SERVICE_ROLE_KEY": "sb_secret_unit_test_do_not_expose",
                "SUPABASE_MEDIA_BUCKET": "hotel-media",
                "SUPABASE_RECEIPTS_BUCKET": "expense-receipts",
                "SUPABASE_STORAGE_UPLOAD_HANDLER": self._fake_upload,
                "SUPABASE_STORAGE_DOWNLOAD_HANDLER": self._fake_download,
                "SUPABASE_STORAGE_DELETE_HANDLER": self._fake_delete,
            }
        )
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        self.client = self.app.test_client()

        self.owner = User(
            full_name="Srikanth Owner",
            email="owner@hotelhgrand.in",
            role="owner",
            branch_id=None,
            is_active=True,
        )
        self.owner.set_password("OwnerPass#2026")
        db.session.add(self.owner)

        self.branch1 = Branch(
            name="Hastinapuram",
            code="HGR-HYD-01",
            address="Road 1",
            city="Hyderabad",
            state="Telangana",
            country="India",
            phone="+91-40-41000001",
            is_active=True,
        )
        self.branch2 = Branch(
            name="Panjagutta",
            code="HGR-HYD-02",
            address="Road 2",
            city="Hyderabad",
            state="Telangana",
            country="India",
            phone="+91-40-41000002",
            is_active=True,
        )
        db.session.add_all([self.branch1, self.branch2])
        db.session.flush()

        self.mgr1 = User(
            full_name="Hastinapuram Manager",
            email="mgr1@hotelhgrand.in",
            role="branch_manager",
            branch_id=self.branch1.id,
            is_active=True,
        )
        self.mgr1.set_password("ManagerPass#2026")
        db.session.add(self.mgr1)
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.engine.dispose()
        self.ctx.pop()
        self._tmpdir.cleanup()

    def _fake_upload(
        self,
        *,
        bucket: str,
        object_path: str,
        raw_bytes: bytes,
        content_type: str,
        public: bool,
        **kwargs,
    ) -> dict:
        key = (bucket, object_path)
        self.objects[key] = {"bytes": bytes(raw_bytes), "content_type": content_type, "public": public}
        return {
            "bucket": bucket,
            "storage_key": object_path,
            "secure_url": (
                f"https://testproj.supabase.co/storage/v1/object/public/{bucket}/{object_path}"
                if public
                else None
            ),
            "size_bytes": len(raw_bytes),
        }

    def _fake_download(self, *, bucket: str, object_path: str) -> bytes:
        entry = self.objects.get((bucket, object_path))
        if entry is None:
            raise supabase_storage_service.SupabaseStorageError("Object not found (404)")
        return entry["bytes"]

    def _fake_delete(self, *, bucket: str, object_path: str) -> None:
        self.objects.pop((bucket, object_path), None)

    def _headers(self, email: str, password: str) -> dict[str, str]:
        resp = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        return {"Authorization": f"Bearer {resp.get_json()['access_token']}"}

    def test_hotel_media_upload_public_display_replace_delete_and_rbac(self):
        owner_hdrs = self._headers("owner@hotelhgrand.in", "OwnerPass#2026")
        mgr1_hdrs = self._headers("mgr1@hotelhgrand.in", "ManagerPass#2026")
        png = _make_valid_png()

        # 1. Manager can upload room image for assigned branch, blocked from logo & other branch
        logo_denied = self.client.post(
            "/api/media/upload",
            headers=mgr1_hdrs,
            data={"slot_type": "logo", "file": (io.BytesIO(png), "logo.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(logo_denied.status_code, 403)

        cross_branch_denied = self.client.post(
            "/api/media/upload",
            headers=mgr1_hdrs,
            data={"slot_type": "ac_room", "branch_id": str(self.branch2.id), "file": (io.BytesIO(png), "r.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(cross_branch_denied.status_code, 403)

        mgr_up = self.client.post(
            "/api/media/upload",
            headers=mgr1_hdrs,
            data={"slot_type": "ac_room", "branch_id": str(self.branch1.id), "title": "Branch 1 AC", "file": (io.BytesIO(png), "ac1.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(mgr_up.status_code, 201, mgr_up.get_data(as_text=True))
        first_asset = mgr_up.get_json()["asset"]
        self.assertEqual(first_asset["storage_backend"], "supabase")
        self.assertTrue(first_asset["storage_key"].startswith(f"rooms/{self.branch1.id}/ac/"))
        self.assertEqual(
            first_asset["url"],
            f"https://testproj.supabase.co/storage/v1/object/public/hotel-media/{first_asset['storage_key']}",
        )
        self.assertNotIn("sb_secret_unit_test_do_not_expose", json.dumps(mgr_up.get_json()))

        # 2. Public media endpoint returns Supabase URLs and exposes no service-role secret
        pub_resp = self.client.get("/api/public/media")
        self.assertEqual(pub_resp.status_code, 200)
        pub_json = pub_resp.get_json()
        self.assertNotIn("sb_secret_unit_test_do_not_expose", json.dumps(pub_json))
        self.assertEqual(
            pub_json["media"]["branches"][str(self.branch1.id)]["ac_room"]["url"],
            first_asset["url"],
        )

        # 3. Replacing slot deletes old Supabase object only after DB commit
        rep_resp = self.client.post(
            "/api/media/upload",
            headers=owner_hdrs,
            data={"slot_type": "ac_room", "branch_id": str(self.branch1.id), "title": "Updated AC", "file": (io.BytesIO(png), "ac2.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(rep_resp.status_code, 201)
        second_asset = rep_resp.get_json()["asset"]
        self.assertNotIn(("hotel-media", first_asset["storage_key"]), self.objects)
        self.assertIn(("hotel-media", second_asset["storage_key"]), self.objects)

        # 4. Upload failure preserves existing object and DB row
        def fail_upload(**kwargs):
            raise supabase_storage_service.SupabaseStorageError("Simulated storage outage")

        self.app.config["SUPABASE_STORAGE_UPLOAD_HANDLER"] = fail_upload
        fail_resp = self.client.post(
            "/api/media/upload",
            headers=owner_hdrs,
            data={"slot_type": "ac_room", "branch_id": str(self.branch1.id), "file": (io.BytesIO(png), "fail.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(fail_resp.status_code, 502)
        self.assertIn(("hotel-media", second_asset["storage_key"]), self.objects)

        # 5. Deletion deactivates DB record and removes object from Supabase bucket
        self.app.config["SUPABASE_STORAGE_UPLOAD_HANDLER"] = self._fake_upload
        del_resp = self.client.delete(
            f"/api/media/slots/ac_room?branch_id={self.branch1.id}",
            headers=owner_hdrs,
        )
        self.assertEqual(del_resp.status_code, 200)
        self.assertNotIn(("hotel-media", second_asset["storage_key"]), self.objects)

        # 6. Gallery upload & delete via Supabase Storage (including Manager cross-branch denial)
        gal_up = self.client.post(
            "/api/media/upload",
            headers=mgr1_hdrs,
            data={
                "slot_type": "gallery",
                "branch_id": str(self.branch1.id),
                "category": "ac",
                "title": "Lobby View",
                "file": (io.BytesIO(png), "gallery.png"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(gal_up.status_code, 201)
        gal_asset = gal_up.get_json()["asset"]
        self.assertIn(("hotel-media", gal_asset["storage_key"]), self.objects)

        gal_del = self.client.delete(
            f"/api/media/gallery/{gal_asset['id']}",
            headers=mgr1_hdrs,
        )
        self.assertEqual(gal_del.status_code, 200)
        self.assertNotIn(("hotel-media", gal_asset["storage_key"]), self.objects)

    def test_private_expense_receipt_upload_owner_view_manager_denied_and_delete(self):
        owner_hdrs = self._headers("owner@hotelhgrand.in", "OwnerPass#2026")
        mgr1_hdrs = self._headers("mgr1@hotelhgrand.in", "ManagerPass#2026")
        pdf_bytes = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"

        create_resp = self.client.post(
            "/api/expenses",
            headers=owner_hdrs,
            data={
                "expense_name": "Supabase Receipt Test",
                "category": "Electricity & Utilities",
                "expense_type": "branch",
                "branch_id": str(self.branch1.id),
                "amount": "1250.00",
                "expense_date": datetime.date.today().isoformat(),
                "receipt": (io.BytesIO(pdf_bytes), "utility_bill.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(create_resp.status_code, 201, create_resp.get_data(as_text=True))
        exp = create_resp.get_json()["expense"]
        exp_id = exp["id"]

        db_exp = db.session.get(Expense, exp_id)
        assert db_exp is not None and db_exp.receipt_storage_key is not None
        self.assertTrue(db_exp.receipt_storage_key.startswith("sb:"))
        obj_path = f"receipts/{db_exp.receipt_storage_key[3:]}"
        self.assertIn(("expense-receipts", obj_path), self.objects)
        self.assertFalse(self.objects[("expense-receipts", obj_path)]["public"])
        self.assertNotIn("sb_secret_unit_test_do_not_expose", json.dumps(create_resp.get_json()))

        # Anonymous and Branch Manager cannot download private receipt
        self.assertEqual(self.client.get(f"/api/expenses/{exp_id}/receipt").status_code, 401)
        self.assertEqual(
            self.client.get(f"/api/expenses/{exp_id}/receipt", headers=mgr1_hdrs).status_code,
            403,
        )

        # Owner can download private receipt bytes cleanly with no-store & nosniff headers
        dl_resp = self.client.get(f"/api/expenses/{exp_id}/receipt", headers=owner_hdrs)
        self.assertEqual(dl_resp.status_code, 200)
        self.assertEqual(dl_resp.data, pdf_bytes)
        self.assertEqual(dl_resp.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertIn("no-store", dl_resp.headers.get("Cache-Control", ""))

        # Removing receipt clears DB fields and deletes private Supabase object
        rm_resp = self.client.delete(f"/api/expenses/{exp_id}/receipt", headers=owner_hdrs)
        self.assertEqual(rm_resp.status_code, 200)
        self.assertNotIn(("expense-receipts", obj_path), self.objects)

    def test_owner_settings_excludes_cloudinary_and_migrations_preserve_inactive_records(self):
        owner_hdrs = self._headers("owner@hotelhgrand.in", "OwnerPass#2026")
        settings_resp = self.client.get("/api/auth/owner/settings", headers=owner_hdrs)
        self.assertEqual(settings_resp.status_code, 200)
        self.assertNotIn("cloudinary", settings_resp.get_json()["settings"])
        self.assertEqual(
            self.client.put("/api/auth/owner/settings/cloudinary", headers=owner_hdrs, json={}).status_code,
            404,
        )

        migrations_dir = str(Path(__file__).resolve().parent.parent / "migrations")
        mig_path = Path(self._tmpdir.name) / "disposable_storage_final_mig.db"
        mig_app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": f"sqlite:///{mig_path.as_posix()}",
                "SECRET_KEY": "test-secret-key-at-least-32-bytes-long",
                "JWT_SECRET_KEY": "test-jwt-secret-key-at-least-32-bytes-long",
            }
        )
        prior_logger_disabled = {
            name: getattr(logger_obj, "disabled", False)
            for name, logger_obj in logging.root.manager.loggerDict.items()
            if isinstance(logger_obj, logging.Logger)
        }
        with mig_app.app_context():
            try:
                upgrade(directory=migrations_dir, revision="494ca5c7e1c0")
                stamp(directory=migrations_dir, revision="5330f61f8a2f")
                upgrade(directory=migrations_dir, revision="d1e4b9c7a2f0")
                self.assertTrue(sa_inspect(db.engine).has_table("cloudinary_settings"))

                # Seed 1 active Supabase row and 1 inactive legacy Cloudinary row (like production id=15)
                db.session.execute(
                    text(
                        "INSERT INTO hotel_media_assets "
                        "(asset_uuid, slot_type, title, alt, original_filename, public_id, secure_url, resource_type, mime_type, format, size_bytes, storage_backend, storage_key, is_active, is_cover, sort_order, created_at, updated_at) "
                        "VALUES "
                        "('uuid-active-1', 'logo', 'Logo', 'Logo', 'logo.jpg', 'old/pid', 'https://testproj.supabase.co/storage/v1/object/public/hotel-media/logo/uuid-active-1.jpg', 'image', 'image/jpeg', 'jpg', 100, 'supabase', 'logo/uuid-active-1.jpg', 1, 0, 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP), "
                        "('uuid-inactive-15', 'gallery', 'Smoke', 'Smoke', 'smoke.png', 'old/smoke', 'https://res.cloudinary.com/demo/image/upload/v1/smoke.png', 'image', 'image/png', 'png', 50, 'cloudinary', NULL, 0, 0, 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                    )
                )
                db.session.commit()

                upgrade(directory=migrations_dir, revision="e8a3c1d9f4b2")
                self.assertFalse(sa_inspect(db.engine).has_table("cloudinary_settings"))
                row15 = db.session.execute(
                    text("SELECT storage_backend, public_id, secure_url, is_active FROM hotel_media_assets WHERE asset_uuid = 'uuid-inactive-15'")
                ).mappings().first()
                assert row15 is not None
                self.assertFalse(bool(row15["is_active"]))
                self.assertEqual(row15["storage_backend"], "local")
                self.assertIsNone(row15["public_id"])
                self.assertIsNone(row15["secure_url"])

                downgrade(directory=migrations_dir, revision="d1e4b9c7a2f0")
                self.assertTrue(sa_inspect(db.engine).has_table("cloudinary_settings"))

                upgrade(directory=migrations_dir, revision="e8a3c1d9f4b2")
                self.assertEqual(
                    db.session.execute(text("SELECT version_num FROM alembic_version")).scalar_one(),
                    "e8a3c1d9f4b2",
                )
            finally:
                for name, was_disabled in prior_logger_disabled.items():
                    logger_obj = logging.root.manager.loggerDict.get(name)
                    if isinstance(logger_obj, logging.Logger):
                        logger_obj.disabled = was_disabled
                db.session.remove()
                db.engine.dispose()


if __name__ == "__main__":
    unittest.main(verbosity=2)
