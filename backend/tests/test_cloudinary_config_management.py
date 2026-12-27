import concurrent.futures
import io
import json
import logging
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import uuid
import zlib

from flask_migrate import downgrade, stamp, upgrade
from sqlalchemy import inspect as sa_inspect, text

from app import create_app
from app.extensions import db
from app.models import (
    AdminAuditLog,
    Branch,
    CloudinarySettingsRecord,
    HotelMediaAsset,
    User,
)
from app.services import cloudinary_config_service as ccs
from app.services import expense_receipts, hotel_media_service


def _make_valid_png(width: int = 320, height: int = 240) -> bytes:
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


class _InMemoryVaultStore:
    """Thread-safe mock of Supabase Vault for SQLite unit and concurrency tests."""

    def __init__(self) -> None:
        self.secrets: dict[str, str] = {}
        self.store_calls = 0
        self.read_calls = 0
        self.fail_reads = False

    def store(self, api_secret: str, *, existing_secret_id: str | None = None) -> str:
        self.store_calls += 1
        sid = existing_secret_id or str(uuid.uuid4())
        self.secrets[sid] = api_secret
        return sid

    def read(self, secret_id: str) -> str:
        self.read_calls += 1
        if self.fail_reads:
            raise ccs.CloudinaryVaultError("Simulated Vault decryption failure")
        val = self.secrets.get(secret_id)
        if not val:
            raise ccs.CloudinaryVaultError("Vault secret missing")
        return val


class TestCloudinaryConfigManagement(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self._tmpdir.name)
        self._db_path = base / "cloudinary_config_test.db"

        self.app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": f"sqlite:///{self._db_path.as_posix()}",
                "SQLALCHEMY_ENGINE_OPTIONS": {
                    "connect_args": {"check_same_thread": False, "timeout": 15}
                },
                "SECRET_KEY": "test-secret-key-at-least-32-bytes-long",
                "JWT_SECRET_KEY": "test-jwt-secret-key-at-least-32-bytes-long",
                "OWNER_SETTINGS_RATE_LIMIT_ENABLED": False,
                "CLOUDINARY_CLOUD_NAME": "env_cloud_default",
                "CLOUDINARY_API_KEY": "env_key_12345",
                "CLOUDINARY_API_SECRET": "env_super_secret_xyz",
                "CLOUDINARY_CONFIG_CACHE_TTL_SECONDS": 60.0,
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

        self.branch = Branch(
            name="Hastinapuram",
            code="HGR-HYD-01",
            address="Main Road",
            city="Hyderabad",
            state="Telangana",
            country="India",
            phone="+91-40-41000001",
            is_active=True,
        )
        db.session.add(self.branch)
        db.session.flush()

        self.manager = User(
            full_name="Branch Manager",
            email="manager@hotelhgrand.in",
            role="branch_manager",
            branch_id=self.branch.id,
            is_active=True,
        )
        self.manager.set_password("ManagerPass#2026")
        db.session.add(self.manager)
        db.session.commit()

        self.vault = _InMemoryVaultStore()

    def tearDown(self):
        ccs.invalidate_cloudinary_config_cache(self.app)
        db.session.remove()
        db.engine.dispose()
        self.ctx.pop()
        self._tmpdir.cleanup()

    def _login(self, email: str, password: str) -> str:
        resp = self.client.post(
            "/api/auth/login",
            json={"email": email, "password": password},
        )
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        return resp.get_json()["access_token"]

    def _owner_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._login('owner@hotelhgrand.in', 'OwnerPass#2026')}"}

    def _manager_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._login('manager@hotelhgrand.in', 'ManagerPass#2026')}"}

    def test_env_fallback_when_no_supabase_config_exists(self):
        status = ccs.get_safe_cloudinary_status()
        self.assertTrue(status["configured"])
        self.assertEqual(status["source"], "environment")
        self.assertEqual(status["cloud_name"], "env_cloud_default")
        self.assertEqual(status["api_key"], "env_key_12345")
        self.assertTrue(status["api_secret_configured"])
        self.assertFalse(status["vault_backed"])
        self.assertNotIn("api_secret", status)
        self.assertNotIn("env_super_secret_xyz", json.dumps(status))

        creds = ccs.get_cloudinary_credentials()
        self.assertEqual(
            creds,
            {
                "cloud_name": "env_cloud_default",
                "api_key": "env_key_12345",
                "api_secret": "env_super_secret_xyz",
            },
        )

    def test_rbac_denies_branch_manager_all_cloudinary_settings_endpoints(self):
        mgr_headers = self._manager_headers()

        get_resp = self.client.get("/api/auth/owner/settings", headers=mgr_headers)
        self.assertEqual(get_resp.status_code, 403)

        put_resp = self.client.put(
            "/api/auth/owner/settings/cloudinary",
            headers=mgr_headers,
            json={
                "cloud_name": "cloud-new",
                "api_key": "key_12345",
                "api_secret": "secret_12345",
            },
        )
        self.assertEqual(put_resp.status_code, 403)

        test_resp = self.client.post(
            "/api/auth/owner/settings/cloudinary/test",
            headers=mgr_headers,
            json={},
        )
        self.assertEqual(test_resp.status_code, 403)

    def test_owner_save_stores_vault_secret_masks_secret_and_overrides_env(self):
        owner_headers = self._owner_headers()
        verified_calls: list[tuple[str, str, str]] = []

        def fake_validate(cloud_name: str, api_key: str, api_secret: str):
            verified_calls.append((cloud_name, api_key, api_secret))
            return {"status": "ok"}

        with (
            patch.object(ccs, "store_cloudinary_secret_in_vault", side_effect=self.vault.store),
            patch.object(ccs, "read_cloudinary_secret_from_vault", side_effect=self.vault.read),
            patch.object(ccs, "verify_cloudinary_credentials", side_effect=fake_validate),
        ):
            put_resp = self.client.put(
                "/api/auth/owner/settings/cloudinary",
                headers=owner_headers,
                json={
                    "cloud_name": "vault_cloud_prod",
                    "api_key": "vault_key_99999",
                    "api_secret": "vault_secret_top_hidden_1",
                },
            )
            self.assertEqual(put_resp.status_code, 200, put_resp.get_data(as_text=True))
            payload = put_resp.get_json()
            self.assertNotIn("vault_secret_top_hidden_1", json.dumps(payload))
            self.assertEqual(payload["cloudinary"]["source"], "supabase_vault")
            self.assertTrue(payload["cloudinary"]["configured"])
            self.assertTrue(payload["cloudinary"]["vault_backed"])
            self.assertTrue(payload["cloudinary"]["api_secret_configured"])
            self.assertEqual(payload["cloudinary"]["last_test_status"], "verified")
            self.assertIsNotNone(payload["cloudinary"]["last_tested_at"])
            self.assertNotIn("api_secret", payload["cloudinary"])
            self.assertEqual(
                verified_calls,
                [("vault_cloud_prod", "vault_key_99999", "vault_secret_top_hidden_1")],
            )

            # Confirm DB table has no plaintext secret column and stores only vault_secret_id
            table_cols = {
                c["name"] for c in sa_inspect(db.engine).get_columns("cloudinary_settings")
            }
            self.assertIn("vault_secret_id", table_cols)
            self.assertNotIn("api_secret", table_cols)
            self.assertNotIn("encrypted_api_secret", table_cols)

            row = db.session.execute(db.select(CloudinarySettingsRecord)).scalar_one()
            self.assertEqual(row.cloud_name, "vault_cloud_prod")
            self.assertEqual(row.api_key, "vault_key_99999")
            self.assertIn(row.vault_secret_id, self.vault.secrets)
            self.assertEqual(self.vault.secrets[row.vault_secret_id], "vault_secret_top_hidden_1")

            # Confirm GET /api/auth/owner/settings never leaks secret
            get_resp = self.client.get("/api/auth/owner/settings", headers=owner_headers)
            self.assertEqual(get_resp.status_code, 200)
            self.assertNotIn("vault_secret_top_hidden_1", get_resp.get_data(as_text=True))

            # Confirm runtime credentials come from Supabase Vault, NOT .env
            resolved = ccs.get_cloudinary_credentials()
            self.assertEqual(
                resolved,
                {
                    "cloud_name": "vault_cloud_prod",
                    "api_key": "vault_key_99999",
                    "api_secret": "vault_secret_top_hidden_1",
                },
            )

    def test_failed_validation_preserves_previous_working_config_and_masks_secret_in_errors(self):
        owner_headers = self._owner_headers()

        def validate_step1(cloud_name: str, api_key: str, api_secret: str):
            return {"status": "ok"}

        with (
            patch.object(ccs, "store_cloudinary_secret_in_vault", side_effect=self.vault.store),
            patch.object(ccs, "read_cloudinary_secret_from_vault", side_effect=self.vault.read),
            patch.object(ccs, "verify_cloudinary_credentials", side_effect=validate_step1),
        ):
            r1 = self.client.put(
                "/api/auth/owner/settings/cloudinary",
                headers=owner_headers,
                json={
                    "cloud_name": "working_cloud",
                    "api_key": "working_key_123",
                    "api_secret": "working_secret_abc",
                },
            )
            self.assertEqual(r1.status_code, 200)

        def fail_on_bad_secret(cloud_name: str, api_key: str, api_secret: str):
            # Even if upstream throws raw secret inside exception message, backend must mask/reject safely.
            raise ccs.CloudinaryConnectionError(
                ccs._sanitize_error_message(
                    f"401 Unauthorized for secret={api_secret}",
                    secret=api_secret,
                )
            )

        with (
            patch.object(ccs, "store_cloudinary_secret_in_vault", side_effect=self.vault.store),
            patch.object(ccs, "read_cloudinary_secret_from_vault", side_effect=self.vault.read),
            patch.object(ccs, "verify_cloudinary_credentials", side_effect=fail_on_bad_secret),
        ):
            bad_put = self.client.put(
                "/api/auth/owner/settings/cloudinary",
                headers=owner_headers,
                json={
                    "cloud_name": "broken_cloud",
                    "api_key": "broken_key_999",
                    "api_secret": "rejected_secret_leak_check",
                },
            )
            self.assertEqual(bad_put.status_code, 502)
            self.assertNotIn("rejected_secret_leak_check", bad_put.get_data(as_text=True))

            # Previous working config must remain intact!
            current_creds = ccs.get_cloudinary_credentials()
            self.assertEqual(
                current_creds,
                {
                    "cloud_name": "working_cloud",
                    "api_key": "working_key_123",
                    "api_secret": "working_secret_abc",
                },
            )

            # Testing bad draft values via /test must also leave active record intact & verified
            bad_test = self.client.post(
                "/api/auth/owner/settings/cloudinary/test",
                headers=owner_headers,
                json={
                    "cloud_name": "draft_bad_cloud",
                    "api_key": "draft_bad_key",
                    "api_secret": "draft_bad_secret_check",
                },
            )
            self.assertEqual(bad_test.status_code, 502)
            self.assertNotIn("draft_bad_secret_check", bad_test.get_data(as_text=True))

            row = db.session.execute(db.select(CloudinarySettingsRecord)).scalar_one()
            self.assertEqual(row.cloud_name, "working_cloud")
            self.assertEqual(row.last_test_status, "verified")

        audit_text = json.dumps(
            [
                {"action": a.action, "reason": a.reason}
                for a in db.session.execute(db.select(AdminAuditLog)).scalars().all()
            ]
        )
        self.assertNotIn("working_secret_abc", audit_text)
        self.assertNotIn("rejected_secret_leak_check", audit_text)
        self.assertNotIn("draft_bad_secret_check", audit_text)

    def test_broken_supabase_vault_does_not_silently_fallback_to_env(self):
        owner_headers = self._owner_headers()

        with (
            patch.object(ccs, "store_cloudinary_secret_in_vault", side_effect=self.vault.store),
            patch.object(ccs, "read_cloudinary_secret_from_vault", side_effect=self.vault.read),
            patch.object(ccs, "verify_cloudinary_credentials", return_value={"status": "ok"}),
        ):
            r1 = self.client.put(
                "/api/auth/owner/settings/cloudinary",
                headers=owner_headers,
                json={
                    "cloud_name": "vault_cloud",
                    "api_key": "vault_key_456",
                    "api_secret": "vault_secret_456",
                },
            )
            self.assertEqual(r1.status_code, 200)

        # Simulate Vault failure/corruption AFTER config was previously saved
        ccs.invalidate_cloudinary_config_cache(self.app)
        self.vault.fail_reads = True

        with patch.object(ccs, "read_cloudinary_secret_from_vault", side_effect=self.vault.read):
            status = ccs.get_safe_cloudinary_status()
            self.assertFalse(status["configured"])
            self.assertEqual(status["source"], "supabase_vault_error")
            self.assertIn("Simulated Vault decryption failure", status["error"] or "")

            with self.assertRaises(ccs.CloudinaryConfigurationError):
                ccs.get_cloudinary_credentials()

            # Media upload must explicitly fail with 503 rather than falling back to .env or local disk!
            media_resp = self.client.post(
                "/api/media/upload",
                headers=owner_headers,
                data={
                    "slot_type": "logo",
                    "title": "Logo",
                    "file": (io.BytesIO(_make_valid_png()), "logo.png"),
                },
                content_type="multipart/form-data",
            )
            self.assertEqual(media_resp.status_code, 503)
            self.assertEqual(media_resp.get_json()["error"], "media_storage_misconfigured")

    def test_cache_ttl_invalidation_and_live_rotation_without_restart(self):
        owner_headers = self._owner_headers()

        with (
            patch.object(ccs, "store_cloudinary_secret_in_vault", side_effect=self.vault.store),
            patch.object(ccs, "read_cloudinary_secret_from_vault", side_effect=self.vault.read),
            patch.object(ccs, "verify_cloudinary_credentials", return_value={"status": "ok"}),
        ):
            r1 = self.client.put(
                "/api/auth/owner/settings/cloudinary",
                headers=owner_headers,
                json={
                    "cloud_name": "cloud_v1",
                    "api_key": "key_v1_000",
                    "api_secret": "secret_v1",
                },
            )
            self.assertEqual(r1.status_code, 200)

            reads_before = self.vault.read_calls
            c1 = ccs.get_cloudinary_credentials()
            c2 = ccs.get_cloudinary_credentials()
            self.assertEqual(c1["cloud_name"], "cloud_v1")
            self.assertEqual(c2["api_secret"], "secret_v1")
            # Second call was served from cache (no extra Vault read)
            self.assertEqual(self.vault.read_calls, reads_before)

            # Rotate credentials WITHOUT app restart
            r2 = self.client.put(
                "/api/auth/owner/settings/cloudinary",
                headers=owner_headers,
                json={
                    "cloud_name": "cloud_v2",
                    "api_key": "key_v2_000",
                    "api_secret": "secret_v2",
                },
            )
            self.assertEqual(r2.status_code, 200)

            # Immediate cache invalidation makes rotated creds active on next call
            rotated = ccs.get_cloudinary_credentials()
            self.assertEqual(
                rotated,
                {
                    "cloud_name": "cloud_v2",
                    "api_key": "key_v2_000",
                    "api_secret": "secret_v2",
                },
            )

    def test_concurrent_updates_preserve_consistency(self):
        owner_id = int(self.owner.id)
        with (
            patch.object(ccs, "store_cloudinary_secret_in_vault", side_effect=self.vault.store),
            patch.object(ccs, "read_cloudinary_secret_from_vault", side_effect=self.vault.read),
            patch.object(ccs, "verify_cloudinary_credentials", return_value={"status": "ok"}),
        ):
            def _worker(idx: int) -> str:
                with self.app.app_context():
                    res = ccs.validate_and_save_cloudinary_settings(
                        {
                            "cloud_name": f"concurrent_cloud_{idx}",
                            "api_key": f"concurrent_key_{idx}",
                            "api_secret": f"concurrent_secret_{idx}",
                        },
                        actor_user_id=owner_id,
                    )
                    db.session.remove()
                    return res["cloud_name"]

            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(_worker, range(1, 5)))

            self.assertEqual(len(results), 4)
            rows = db.session.execute(db.select(CloudinarySettingsRecord)).scalars().all()
            self.assertEqual(len(rows), 1)
            active = ccs.get_cloudinary_credentials(force_refresh=True)
            self.assertEqual(active["cloud_name"], rows[0].cloud_name)
            self.assertEqual(active["api_key"], rows[0].api_key)
            self.assertEqual(active["api_secret"], self.vault.secrets[rows[0].vault_secret_id])

    def test_media_and_expense_receipts_use_dynamic_vault_creds_and_preserve_hooks(self):
        owner_headers = self._owner_headers()
        uploaded_calls: list[dict] = []
        destroyed_calls: list[dict] = []

        with (
            patch.object(ccs, "store_cloudinary_secret_in_vault", side_effect=self.vault.store),
            patch.object(ccs, "read_cloudinary_secret_from_vault", side_effect=self.vault.read),
            patch.object(ccs, "verify_cloudinary_credentials", return_value={"status": "ok"}),
        ):
            put_resp = self.client.put(
                "/api/auth/owner/settings/cloudinary",
                headers=owner_headers,
                json={
                    "cloud_name": "dynamic_hotel_cloud",
                    "api_key": "dynamic_api_key",
                    "api_secret": "dynamic_api_secret",
                },
            )
            self.assertEqual(put_resp.status_code, 200)

            import cloudinary.uploader
            import cloudinary.utils

            def fake_upload(stream, **kwargs):
                uploaded_calls.append(kwargs)
                pid = f"{kwargs.get('folder', 'hotelhgrand')}/{kwargs.get('public_id', 'asset')}"
                return {
                    "public_id": pid,
                    "secure_url": f"https://res.cloudinary.com/{kwargs['cloud_name']}/image/upload/v1700001/{pid}.png",
                    "resource_type": kwargs.get("resource_type", "image"),
                    "format": "png",
                    "width": 320,
                    "height": 240,
                    "bytes": 128,
                }

            def fake_destroy(public_id, **kwargs):
                destroyed_calls.append({"public_id": public_id, **kwargs})
                return {"result": "ok"}

            with (
                patch.object(cloudinary.uploader, "upload", side_effect=fake_upload),
                patch.object(cloudinary.uploader, "destroy", side_effect=fake_destroy),
            ):
                media_up = self.client.post(
                    "/api/media/upload",
                    headers=owner_headers,
                    data={
                        "slot_type": "branch_photo",
                        "branch_id": str(self.branch.id),
                        "title": "Hastinapuram Exterior",
                        "file": (io.BytesIO(_make_valid_png()), "branch.png"),
                    },
                    content_type="multipart/form-data",
                )
                self.assertEqual(media_up.status_code, 201, media_up.get_data(as_text=True))
                asset = media_up.get_json()["asset"]
                self.assertEqual(asset["storage_backend"], "cloudinary")
                self.assertIn("res.cloudinary.com/dynamic_hotel_cloud/image/upload/", asset["url"])
                self.assertIn("f_auto,q_auto", asset["thumbnail_url"])
                self.assertEqual(uploaded_calls[-1]["cloud_name"], "dynamic_hotel_cloud")
                self.assertEqual(uploaded_calls[-1]["api_secret"], "dynamic_api_secret")

                # Expense receipt upload + retrieval + deletion via Vault creds without global config mutation
                self.app.config["EXPENSE_RECEIPT_STORAGE"] = "cloudinary"
                pdf_bytes = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"

                class FakeFileStorage:
                    filename = "invoice.pdf"
                    stream = io.BytesIO(pdf_bytes)

                meta, err = expense_receipts.save_receipt_file(FakeFileStorage())
                self.assertIsNone(err)
                assert meta is not None
                self.assertTrue(meta["receipt_storage_key"].startswith("cld:"))
                self.assertEqual(uploaded_calls[-1]["cloud_name"], "dynamic_hotel_cloud")
                self.assertEqual(uploaded_calls[-1]["api_secret"], "dynamic_api_secret")

                with (
                    patch.object(
                        cloudinary.utils,
                        "private_download_url",
                        return_value="https://api.cloudinary.com/v1_1/dynamic_hotel_cloud/raw/download?sig=test",
                    ) as mock_dl,
                    patch.object(expense_receipts.urllib.request, "urlopen") as mock_urlopen,
                ):
                    mock_urlopen.return_value.__enter__.return_value.read.return_value = pdf_bytes
                    fetched, ext = expense_receipts.fetch_receipt_bytes(meta["receipt_storage_key"])
                    self.assertEqual(fetched, pdf_bytes)
                    self.assertEqual(ext, ".pdf")
                    self.assertEqual(mock_dl.call_args.kwargs["cloud_name"], "dynamic_hotel_cloud")
                    self.assertEqual(mock_dl.call_args.kwargs["api_secret"], "dynamic_api_secret")

                expense_receipts.delete_receipt_file(meta["receipt_storage_key"])
                self.assertEqual(destroyed_calls[-1]["cloud_name"], "dynamic_hotel_cloud")
                self.assertEqual(destroyed_calls[-1]["api_secret"], "dynamic_api_secret")

            # Existing custom upload/destroy test hooks remain intact
            hook_uploads: list[str] = []
            self.app.config["CLOUDINARY_UPLOAD_HANDLER"] = (
                lambda **kw: hook_uploads.append(kw["public_id"])
                or {
                    "public_id": kw["public_id"],
                    "secure_url": f"https://res.cloudinary.com/hook_cloud/image/upload/v1/{kw['public_id']}.png",
                }
            )
            hook_resp = self.client.post(
                "/api/media/upload",
                headers=owner_headers,
                data={
                    "slot_type": "logo",
                    "title": "Hook Logo",
                    "file": (io.BytesIO(_make_valid_png()), "hook.png"),
                },
                content_type="multipart/form-data",
            )
            self.assertEqual(hook_resp.status_code, 201)
            self.assertEqual(len(hook_uploads), 1)
            self.assertIsNotNone(
                db.session.execute(
                    db.select(HotelMediaAsset).where(HotelMediaAsset.title == "Hook Logo")
                ).scalar_one_or_none()
            )

    def test_postgres_sql_requires_vault_when_unmocked_and_migration_upgrade_downgrade(self):
        # Unmocked Vault helper must refuse non-PostgreSQL DB instead of storing insecure secrets
        with self.assertRaises(ccs.CloudinaryVaultError):
            ccs.store_cloudinary_secret_in_vault("should-not-write-to-sqlite")

        migrations_dir = str(Path(__file__).resolve().parent.parent / "migrations")
        mig_path = Path(self._tmpdir.name) / "disposable_cloudinary_mig.db"
        mig_app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": f"sqlite:///{mig_path.as_posix()}",
                "SECRET_KEY": "test-secret-key-at-least-32-bytes-long",
                "JWT_SECRET_KEY": "test-jwt-secret-key-at-least-32-bytes-long",
            }
        )
        # Preserve logger.disabled states because migrations/env.py calls logging.config.fileConfig(..., disable_existing_loggers=True).
        prior_logger_disabled = {
            name: getattr(logger_obj, "disabled", False)
            for name, logger_obj in logging.root.manager.loggerDict.items()
            if isinstance(logger_obj, logging.Logger)
        }
        with mig_app.app_context():
            try:
                upgrade(directory=migrations_dir, revision="494ca5c7e1c0")
                stamp(directory=migrations_dir, revision="5330f61f8a2f")
                upgrade(directory=migrations_dir, revision="a8c4e9b21d30")
                self.assertFalse(sa_inspect(db.engine).has_table("cloudinary_settings"))

                upgrade(directory=migrations_dir, revision="c9e2f4a8b1d0")
                self.assertTrue(sa_inspect(db.engine).has_table("cloudinary_settings"))
                cols = {c["name"] for c in sa_inspect(db.engine).get_columns("cloudinary_settings")}
                for expected in (
                    "id",
                    "cloud_name",
                    "api_key",
                    "vault_secret_id",
                    "is_active",
                    "last_tested_at",
                    "last_test_status",
                    "last_test_error",
                    "updated_by_user_id",
                ):
                    self.assertIn(expected, cols)

                downgrade(directory=migrations_dir, revision="a8c4e9b21d30")
                self.assertFalse(sa_inspect(db.engine).has_table("cloudinary_settings"))

                upgrade(directory=migrations_dir, revision="c9e2f4a8b1d0")
                self.assertEqual(
                    db.session.execute(text("SELECT version_num FROM alembic_version")).scalar_one(),
                    "c9e2f4a8b1d0",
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
