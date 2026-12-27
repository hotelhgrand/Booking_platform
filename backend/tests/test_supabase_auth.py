import unittest
from unittest.mock import patch

from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import AdminAuditLog, User
from app.services.supabase_auth_service import SupabaseAuthInvalidCredentialsError


class TestSupabaseStaffAuth(unittest.TestCase):
    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "SECRET_KEY": "test-secret-key-for-supabase-auth-tests-0123456789",
                "SUPABASE_AUTH_ENABLED": True,
                "SUPABASE_URL": "https://example.supabase.co",
                "SUPABASE_ANON_KEY": "anon-test-key",
                "FRONTEND_URL": "https://app.hotelhgrand.in",
            }
        )
        self.client = self.app.test_client()
        with self.app.app_context():
            db.create_all()
            owner = User(
                full_name="Test Owner",
                email="owner@hotelhgrand.in",
                password_hash=generate_password_hash("LocalHashIgnoredWhenSupabaseEnabled!1"),
                role="owner",
                is_active=True,
                token_version=1,
            )
            db.session.add(owner)
            db.session.commit()
            self.owner_id = owner.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    def test_auth_config_reports_supabase_enabled(self):
        resp = self.client.get("/api/auth/config")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()["supabase_auth_enabled"])

    def test_login_uses_supabase_auth_and_issues_flask_jwt(self):
        with patch(
            "app.routes.auth.supabase_password_sign_in",
            return_value={"id": "sb-uuid-1", "email": "owner@hotelhgrand.in"},
        ) as mock_sign_in:
            resp = self.client.post(
                "/api/auth/login",
                json={
                    "email": "owner@hotelhgrand.in",
                    "password": "SupabasePassword!123",
                    "expected_role": "owner",
                },
            )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertIn("access_token", body)
        self.assertIn("refresh_token", body)
        self.assertEqual(body["user"]["role"], "owner")
        mock_sign_in.assert_called_once_with("owner@hotelhgrand.in", "SupabasePassword!123")

    def test_login_rejects_when_supabase_rejects_credentials(self):
        with patch(
            "app.routes.auth.supabase_password_sign_in",
            side_effect=SupabaseAuthInvalidCredentialsError("Invalid email or password."),
        ):
            resp = self.client.post(
                "/api/auth/login",
                json={"email": "owner@hotelhgrand.in", "password": "wrong"},
            )
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.get_json()["error"], "invalid_credentials")

    def test_forgot_password_triggers_recovery_without_enumeration(self):
        with patch("app.routes.auth.supabase_send_password_recovery") as mock_recover:
            resp = self.client.post(
                "/api/auth/forgot-password",
                json={"email": "owner@hotelhgrand.in"},
            )
        self.assertEqual(resp.status_code, 200)
        mock_recover.assert_called_once_with(
            "owner@hotelhgrand.in",
            redirect_to="https://app.hotelhgrand.in/reset-password",
        )

    def test_reset_password_updates_supabase_and_revokes_local_sessions(self):
        with (
            patch(
                "app.routes.auth.supabase_verify_access_token",
                return_value={"id": "sb-uuid-1", "email": "owner@hotelhgrand.in"},
            ),
            patch("app.routes.auth.supabase_update_user_password") as mock_update,
        ):
            resp = self.client.post(
                "/api/auth/reset-password",
                json={
                    "access_token": "recovery-tok-123",
                    "new_password": "NewStrongPassword!99",
                    "confirm_password": "NewStrongPassword!99",
                },
            )
        self.assertEqual(resp.status_code, 200)
        mock_update.assert_called_once_with("recovery-tok-123", "NewStrongPassword!99")
        with self.app.app_context():
            owner = db.session.get(User, self.owner_id)
            self.assertEqual(owner.token_version, 2)
            audit = db.session.execute(
                db.select(AdminAuditLog).where(AdminAuditLog.action == "staff_password_reset_supabase")
            ).scalar_one_or_none()
            self.assertIsNotNone(audit)

    def test_forgot_password_skips_supabase_call_for_unknown_email(self):
        with patch("app.routes.auth.supabase_send_password_recovery") as mock_recover:
            resp = self.client.post(
                "/api/auth/forgot-password",
                json={"email": "attacker@example.com"},
            )
        self.assertEqual(resp.status_code, 200)
        mock_recover.assert_not_called()

    def test_reset_password_rejects_unauthorized_email_before_updating_supabase(self):
        with (
            patch(
                "app.routes.auth.supabase_verify_access_token",
                return_value={"id": "sb-uuid-attacker", "email": "attacker@example.com"},
            ),
            patch("app.routes.auth.supabase_update_user_password") as mock_update,
        ):
            resp = self.client.post(
                "/api/auth/reset-password",
                json={
                    "access_token": "recovery-tok-attacker",
                    "new_password": "NewStrongPassword!99",
                    "confirm_password": "NewStrongPassword!99",
                },
            )
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.get_json()["error"], "invalid_recovery_token")
        mock_update.assert_not_called()


if __name__ == "__main__":
    unittest.main()
