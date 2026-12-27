import base64
import hashlib
import json
import math
import time
import unittest
from unittest.mock import patch

from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import AdminAuditLog, Branch, Room, RoomCategory, User
from app.services.supabase_auth_service import (
    _P256_G,
    _P256_N,
    SupabaseAuthAccountDisabledError,
    SupabaseAuthEmailNotConfirmedError,
    SupabaseAuthInvalidCredentialsError,
    SupabaseAuthUnavailableError,
    _p256_point_mul,
    clear_supabase_jwks_cache,
    supabase_password_sign_in_session,
    supabase_verify_jwt,
)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _sign_es256_test_jwt(
    payload: dict,
    *,
    priv_d: int,
    kid: str = "test-es256-kid",
    alg: str = "ES256",
) -> str:
    header_b64 = _b64url_encode(
        json.dumps({"alg": alg, "typ": "JWT", "kid": kid}, separators=(",", ":")).encode("utf-8")
    )
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    z = int.from_bytes(hashlib.sha256(signing_input).digest(), "big")
    k = 0x123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDE11
    pt = _p256_point_mul(k, _P256_G)
    assert pt is not None
    r = pt[0] % _P256_N
    s = (pow(k, -1, _P256_N) * (z + r * priv_d)) % _P256_N
    sig_b64 = _b64url_encode(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"{header_b64}.{payload_b64}.{sig_b64}"


class _FakeUrllibResp:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self._data = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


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
            b1 = Branch(
                name="Hayathnagar",
                code="HGR-HYD-03",
                city="Hyderabad",
                country="India",
                phone="+91-40-40000003",
                is_active=True,
            )
            db.session.add(b1)
            db.session.flush()
            owner = User(
                full_name="Test Owner",
                email="owner@hotelhgrand.in",
                password_hash=generate_password_hash("LocalHashIgnoredWhenSupabaseEnabled!1"),
                role="owner",
                supabase_user_id="11111111-1111-4111-8111-111111111111",
                is_active=True,
                token_version=1,
            )
            mgr = User(
                full_name="Branch Manager",
                email="mgr@hotelhgrand.in",
                password_hash=generate_password_hash("LocalMgrIgnored!1"),
                role="branch_manager",
                branch_id=b1.id,
                supabase_user_id="22222222-2222-4222-8222-222222222222",
                is_active=True,
                token_version=1,
            )
            db.session.add_all([owner, mgr])
            db.session.commit()
            self.branch_id = b1.id
            self.owner_id = owner.id
            self.mgr_id = mgr.id
            clear_supabase_jwks_cache()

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
            return_value={
                "id": "11111111-1111-4111-8111-111111111111",
                "email": "owner@hotelhgrand.in",
            },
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
        self.assertFalse(body["user"]["must_change_password"])
        mock_sign_in.assert_called_once_with("owner@hotelhgrand.in", "SupabasePassword!123")

    def test_es256_jwt_verification_rejects_tampering_alg_none_and_claim_mismatch(self):
        priv_d = 0x519B423D715F8B581F4FA8EE59F4771A5B44C8130B4E3EACCA54A56DDA72B464
        pub_pt = _p256_point_mul(priv_d, _P256_G)
        assert pub_pt is not None
        jwks_payload = {
            "keys": [
                {
                    "kid": "test-es256-kid",
                    "kty": "EC",
                    "crv": "P-256",
                    "alg": "ES256",
                    "x": _b64url_encode(pub_pt[0].to_bytes(32, "big")),
                    "y": _b64url_encode(pub_pt[1].to_bytes(32, "big")),
                }
            ]
        }
        now = int(time.time())
        valid_claims = {
            "iss": "https://example.supabase.co/auth/v1",
            "aud": "authenticated",
            "sub": "22222222-2222-4222-8222-222222222222",
            "email": "mgr@hotelhgrand.in",
            "role": "owner",  # Attempted privilege claim inside JWT must be ignored by DB RBAC
            "iat": now,
            "exp": now + 300,
        }
        valid_jwt = _sign_es256_test_jwt(valid_claims, priv_d=priv_d)

        with self.app.app_context():
            verified = supabase_verify_jwt(
                valid_jwt,
                urlopen_fn=lambda req, timeout=8: _FakeUrllibResp(jwks_payload),
            )
            self.assertEqual(verified["sub"], "22222222-2222-4222-8222-222222222222")

            # Tampered signature
            bad_sig_jwt = valid_jwt[:-4] + ("AAAA" if not valid_jwt.endswith("AAAA") else "BBBB")
            with self.assertRaises(SupabaseAuthInvalidCredentialsError):
                supabase_verify_jwt(bad_sig_jwt, urlopen_fn=lambda req, timeout=8: _FakeUrllibResp(jwks_payload))

            # alg=none rejection
            alg_none_jwt = _sign_es256_test_jwt(valid_claims, priv_d=priv_d, alg="none")
            with self.assertRaises(SupabaseAuthInvalidCredentialsError):
                supabase_verify_jwt(alg_none_jwt, urlopen_fn=lambda req, timeout=8: _FakeUrllibResp(jwks_payload))

            # Expired token
            expired_jwt = _sign_es256_test_jwt({**valid_claims, "exp": now - 120}, priv_d=priv_d)
            with self.assertRaises(SupabaseAuthInvalidCredentialsError):
                supabase_verify_jwt(expired_jwt, urlopen_fn=lambda req, timeout=8: _FakeUrllibResp(jwks_payload))

            # Wrong issuer
            wrong_iss_jwt = _sign_es256_test_jwt({**valid_claims, "iss": "https://evil.example/auth/v1"}, priv_d=priv_d)
            with self.assertRaises(SupabaseAuthInvalidCredentialsError):
                supabase_verify_jwt(wrong_iss_jwt, urlopen_fn=lambda req, timeout=8: _FakeUrllibResp(jwks_payload))

        # Direct Supabase ES256 Bearer token works for /api/auth/me and obeys DB role (branch_manager != owner)
        with patch("app.services.supabase_auth_service._fetch_supabase_jwks", return_value=jwks_payload["keys"]):
            me_res = self.client.get(
                "/api/auth/me",
                headers={"Authorization": f"Bearer {valid_jwt}"},
            )
            self.assertEqual(me_res.status_code, 200, me_res.get_json())
            self.assertEqual(me_res.get_json()["user"]["role"], "branch_manager")

            # Owner-only endpoint MUST reject even though JWT payload claimed role='owner'
            owner_only = self.client.get(
                "/api/auth/branch-managers",
                headers={"Authorization": f"Bearer {valid_jwt}"},
            )
            self.assertEqual(owner_only.status_code, 403)

    def test_settings_change_password_and_owner_reset_sync_supabase_and_audit(self):
        with self.app.app_context():
            self.app.config["SUPABASE_SERVICE_ROLE_KEY"] = "service-role-test-key"

        # 1. Manager changes own password via Settings -> Security (/api/auth/change-password)
        with patch(
            "app.routes.auth.supabase_password_sign_in",
            return_value={"id": "22222222-2222-4222-8222-222222222222", "email": "mgr@hotelhgrand.in"},
        ):
            mgr_login = self.client.post(
                "/api/auth/login",
                json={"email": "mgr@hotelhgrand.in", "password": "OldMgrPassword!1"},
            )
        mgr_tok = mgr_login.get_json()["access_token"]

        with (
            patch(
                "app.routes.auth.supabase_password_sign_in_session",
                return_value=({"id": "22222222-2222-4222-8222-222222222222", "email": "mgr@hotelhgrand.in"}, "supa-live-tok"),
            ),
            patch("app.routes.auth.supabase_update_user_password") as mock_self_pw,
        ):
            chg = self.client.post(
                "/api/auth/change-password",
                headers={"Authorization": f"Bearer {mgr_tok}"},
                json={
                    "current_password": "OldMgrPassword!1",
                    "new_password": "MgrUpdatedPass!99",
                    "confirm_password": "MgrUpdatedPass!99",
                },
            )
        self.assertEqual(chg.status_code, 200, chg.get_json())
        mock_self_pw.assert_called_once_with("supa-live-tok", "MgrUpdatedPass!99")

        # 2. Owner resets manager password with explicit new_password + audit + Supabase Admin API sync
        with patch(
            "app.routes.auth.supabase_password_sign_in",
            return_value={"id": "11111111-1111-4111-8111-111111111111", "email": "owner@hotelhgrand.in"},
        ):
            owner_login = self.client.post(
                "/api/auth/login",
                json={"email": "owner@hotelhgrand.in", "password": "OwnerPassword!1"},
            )
        owner_tok = owner_login.get_json()["access_token"]

        with (
            patch("app.routes.auth.supabase_admin_update_user_password") as mock_admin_pw,
            patch("app.routes.auth.supabase_admin_revoke_user_sessions") as mock_admin_revoke,
        ):
            reset_res = self.client.post(
                f"/api/auth/branch-managers/{self.mgr_id}/reset-password",
                headers={"Authorization": f"Bearer {owner_tok}"},
                json={
                    "new_password": "OwnerAssigned!77",
                    "confirm_password": "OwnerAssigned!77",
                },
            )
        self.assertEqual(reset_res.status_code, 200, reset_res.get_json())
        body = reset_res.get_json()
        self.assertNotIn("temporary_password", body)
        self.assertTrue(body["supabase_synced"])
        self.assertFalse(body["branch_manager"]["must_change_password"])
        mock_admin_pw.assert_called_once_with("22222222-2222-4222-8222-222222222222", "OwnerAssigned!77")
        mock_admin_revoke.assert_called_once_with("22222222-2222-4222-8222-222222222222")

        with self.app.app_context():
            audit = db.session.execute(
                db.select(AdminAuditLog).where(AdminAuditLog.action == "branch_manager_password_reset")
            ).scalar_one_or_none()
            self.assertIsNotNone(audit)
            self.assertEqual(str(audit.target_id), str(self.mgr_id))
            self.assertNotIn("OwnerAssigned!77", json.dumps(audit.details or {}))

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

    def test_gotrue_error_classification_and_receptionist_branch_login_matrix(self):
        with self.app.app_context():
            b3 = db.session.get(Branch, self.branch_id)
            b4 = Branch(
                name="LB Nagar",
                code="HGR-HYD-04",
                city="Hyderabad",
                country="India",
                phone="+91-40-40000004",
                is_active=True,
            )
            db.session.add(b4)
            db.session.flush()
            c3 = RoomCategory(branch_id=b3.id, name="Standard", max_occupancy=4, is_active=True)
            c4 = RoomCategory(branch_id=b4.id, name="Standard", max_occupancy=4, is_active=True)
            db.session.add_all([c3, c4])
            db.session.flush()
            r3 = Room(branch_id=b3.id, category_id=c3.id, room_number="301", is_ac=True, is_active=True)
            r4 = Room(branch_id=b4.id, category_id=c4.id, room_number="401", is_ac=True, is_active=True)

            hayath_mgr = User(
                full_name="Hayathnagar Branch Manager",
                email="hayathnagar@hotelhgrand.in",
                password_hash=generate_password_hash("LocalMgrHash!1"),
                role="branch_manager",
                branch_id=b3.id,
                supabase_user_id="984d3814-cd54-4ee3-b031-514dd577067e",
                is_active=True,
                must_change_password=True,
                token_version=1,
            )
            inactive_mgr = User(
                full_name="Inactive Receptionist",
                email="disabled.mgr@hotelhgrand.in",
                password_hash=generate_password_hash("LocalDisabledHash!1"),
                role="branch_manager",
                branch_id=b3.id,
                supabase_user_id="33333333-3333-4333-8333-333333333333",
                is_active=False,
                token_version=1,
            )
            customer_user = User(
                full_name="Guest Customer",
                email="guest.customer@example.com",
                password_hash=generate_password_hash("LocalCustHash!1"),
                role="customer",
                supabase_user_id="44444444-4444-4444-8444-444444444444",
                is_active=True,
                token_version=1,
            )
            db.session.add_all([r3, r4, hayath_mgr, inactive_mgr, customer_user])
            db.session.commit()
            b3_id, b4_id = b3.id, b4.id

        # 0. Verify GoTrue REST error codes map cleanly to specific exceptions
        with self.app.app_context():
            with self.assertRaises(SupabaseAuthEmailNotConfirmedError):
                supabase_password_sign_in_session(
                    "hayathnagar@hotelhgrand.in",
                    "pw",
                    urlopen_fn=lambda req, timeout=8: _FakeUrllibResp(
                        {"error_code": "email_not_confirmed", "msg": "Email not confirmed"}, status=400
                    ),
                )
            with self.assertRaises(SupabaseAuthAccountDisabledError):
                supabase_password_sign_in_session(
                    "hayathnagar@hotelhgrand.in",
                    "pw",
                    urlopen_fn=lambda req, timeout=8: _FakeUrllibResp(
                        {"error_code": "user_banned", "msg": "User is banned"}, status=400
                    ),
                )
            with self.assertRaises(SupabaseAuthInvalidCredentialsError):
                supabase_password_sign_in_session(
                    "hayathnagar@hotelhgrand.com",
                    "pw",
                    urlopen_fn=lambda req, timeout=8: _FakeUrllibResp(
                        {"error_code": "invalid_credentials", "msg": "Invalid login credentials"}, status=400
                    ),
                )

        # 1. Valid receptionist login (.in) + branch payload + branch-scoped access + /me + logout revocation
        with patch(
            "app.routes.auth.supabase_password_sign_in",
            return_value={
                "id": "984d3814-cd54-4ee3-b031-514dd577067e",
                "email": "hayathnagar@hotelhgrand.in",
            },
        ):
            ok_res = self.client.post(
                "/api/auth/login",
                json={
                    "email": "hayathnagar@hotelhgrand.in",
                    "password": "CorrectPassword!123",
                    "expected_role": "branch_manager",
                },
            )
        self.assertEqual(ok_res.status_code, 200, ok_res.get_json())
        ok_body = ok_res.get_json()
        self.assertEqual(ok_body["user"]["role"], "branch_manager")
        self.assertEqual(ok_body["user"]["branch"]["id"], b3_id)
        self.assertEqual(ok_body["user"]["branch"]["name"], "Hayathnagar")
        tok = ok_body["access_token"]
        rtok = ok_body["refresh_token"]

        # Correct branch allowed; cross-branch denied
        self.assertEqual(
            self.client.get(f"/api/rooms?branch_id={b3_id}", headers={"Authorization": f"Bearer {tok}"}).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(f"/api/rooms?branch_id={b4_id}", headers={"Authorization": f"Bearer {tok}"}).status_code,
            403,
        )

        # /me works, then /logout revokes session immediately
        self.assertEqual(
            self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"}).status_code,
            200,
        )
        logout_res = self.client.post(
            "/api/auth/logout",
            headers={"Authorization": f"Bearer {tok}"},
            json={"refresh_token": rtok},
        )
        self.assertEqual(logout_res.status_code, 200)
        self.assertEqual(
            self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"}).status_code,
            401,
        )

        # 2 & 3. Wrong password or wrong domain (.com unknown email) returns 401 invalid_credentials
        with patch(
            "app.routes.auth.supabase_password_sign_in",
            side_effect=SupabaseAuthInvalidCredentialsError("Invalid email or password."),
        ):
            bad_domain = self.client.post(
                "/api/auth/login",
                json={
                    "email": "hayathnagar@hotelhgrand.com",
                    "password": "AnyPassword!1",
                    "expected_role": "branch_manager",
                },
            )
            self.assertEqual(bad_domain.status_code, 401)
            self.assertEqual(bad_domain.get_json()["error"], "invalid_credentials")

        # 4. Unconfirmed account & disabled account errors surfaced cleanly
        with patch(
            "app.routes.auth.supabase_password_sign_in",
            side_effect=SupabaseAuthEmailNotConfirmedError("Account email is not confirmed."),
        ):
            unconf = self.client.post(
                "/api/auth/login",
                json={"email": "hayathnagar@hotelhgrand.in", "password": "pw", "expected_role": "branch_manager"},
            )
            self.assertEqual(unconf.status_code, 403)
            self.assertEqual(unconf.get_json()["error"], "account_not_confirmed")

        with patch(
            "app.routes.auth.supabase_password_sign_in",
            return_value={"id": "33333333-3333-4333-8333-333333333333", "email": "disabled.mgr@hotelhgrand.in"},
        ):
            inact = self.client.post(
                "/api/auth/login",
                json={"email": "disabled.mgr@hotelhgrand.in", "password": "pw", "expected_role": "branch_manager"},
            )
            self.assertEqual(inact.status_code, 403)
            self.assertEqual(inact.get_json()["error"], "account_inactive")

        # 5. Valid Supabase user missing public.users profile returns 403 staff_profile_missing
        with patch(
            "app.routes.auth.supabase_password_sign_in",
            return_value={"id": "55555555-5555-4555-8555-555555555555", "email": "noprofile@hotelhgrand.in"},
        ):
            no_prof = self.client.post(
                "/api/auth/login",
                json={"email": "noprofile@hotelhgrand.in", "password": "pw", "expected_role": "branch_manager"},
            )
            self.assertEqual(no_prof.status_code, 403)
            self.assertEqual(no_prof.get_json()["error"], "staff_profile_missing")

        # 6. Incorrect role (owner or customer on receptionist portal) returns 403 forbidden_role
        with patch(
            "app.routes.auth.supabase_password_sign_in",
            return_value={"id": "11111111-1111-4111-8111-111111111111", "email": "owner@hotelhgrand.in"},
        ):
            wrong_role = self.client.post(
                "/api/auth/login",
                json={"email": "owner@hotelhgrand.in", "password": "pw", "expected_role": "branch_manager"},
            )
            self.assertEqual(wrong_role.status_code, 403)
            self.assertEqual(wrong_role.get_json()["error"], "forbidden_role")

        with patch(
            "app.routes.auth.supabase_password_sign_in",
            return_value={"id": "44444444-4444-4444-8444-444444444444", "email": "guest.customer@example.com"},
        ):
            cust_role = self.client.post(
                "/api/auth/login",
                json={"email": "guest.customer@example.com", "password": "pw", "expected_role": "branch_manager"},
            )
            self.assertEqual(cust_role.status_code, 403)
            self.assertEqual(cust_role.get_json()["error"], "forbidden_role")

        # 7. Supabase outage returns 503 auth_provider_unavailable
        with patch(
            "app.routes.auth.supabase_password_sign_in",
            side_effect=SupabaseAuthUnavailableError("Authentication service unavailable"),
        ):
            down_res = self.client.post(
                "/api/auth/login",
                json={"email": "hayathnagar@hotelhgrand.in", "password": "pw", "expected_role": "branch_manager"},
            )
            self.assertEqual(down_res.status_code, 503)
            self.assertEqual(down_res.get_json()["error"], "auth_provider_unavailable")

        # 8. Owner login remains functional
        with patch(
            "app.routes.auth.supabase_password_sign_in",
            return_value={"id": "11111111-1111-4111-8111-111111111111", "email": "owner@hotelhgrand.in"},
        ):
            owner_res = self.client.post(
                "/api/auth/login",
                json={"email": "owner@hotelhgrand.in", "password": "pw", "expected_role": "owner"},
            )
            self.assertEqual(owner_res.status_code, 200)
            self.assertEqual(owner_res.get_json()["user"]["role"], "owner")


if __name__ == "__main__":
    unittest.main()
