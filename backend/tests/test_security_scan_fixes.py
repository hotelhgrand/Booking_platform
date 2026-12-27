import base64
import hashlib
import hmac
import json
import pathlib
import secrets
import unittest

from app import create_app
from app.extensions import db
from app.services.email_service import (
    SmtpConfigurationValidationError,
    _derive_smtp_keys,
    decrypt_smtp_secret,
    encrypt_smtp_secret,
    validate_and_save_smtp_settings,
)


def _legacy_v1_encrypt(plaintext: str, secret: str) -> str:
    """Reproduce the legacy v1$ format (1,000 PBKDF2 iterations) to test backward compatibility."""
    nonce = secrets.token_bytes(16)
    master = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), b"hotelhgrand-smtp-enc-v1", 1000, dklen=64)
    enc_key, mac_key = master[:32], master[32:]
    raw = plaintext.encode("utf-8")
    keystream = bytearray()
    counter = 0
    while len(keystream) < len(raw):
        keystream.extend(hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest())
        counter += 1
    cipher = bytes(a ^ b for a, b in zip(raw, keystream[: len(raw)]))
    tag = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
    return "v1$" + base64.urlsafe_b64encode(nonce + tag + cipher).decode("ascii")


class TestSecurityScanFixes(unittest.TestCase):
    def setUp(self):
        self.secret = "unit-test-secret-key-for-security-scan-fixes-0123456789"
        self.app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "SECRET_KEY": self.secret,
            }
        )
        self.client = self.app.test_client()
        with self.app.app_context():
            db.create_all()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    def test_v01_smtp_blocks_loopback_private_and_metadata_hosts(self):
        with self.app.app_context():
            for bad_host in ("localhost", "127.0.0.1", "169.254.169.254", "10.0.0.5", "192.168.1.10", "metadata.google.internal"):
                with self.assertRaises(SmtpConfigurationValidationError, msg=f"Should reject {bad_host}"):
                    validate_and_save_smtp_settings(
                        {
                            "host": bad_host,
                            "port": 587,
                            "security_mode": "starttls",
                            "from_email": "ops@hotelhgrand.in",
                        }
                    )

    def test_v01_smtp_blocks_plaintext_and_unusual_ports_in_production(self):
        with self.app.app_context():
            self.app.config["APP_ENV"] = "production"
            with self.assertRaises(SmtpConfigurationValidationError):
                validate_and_save_smtp_settings(
                    {
                        "host": "smtp-relay.brevo.com",
                        "port": 587,
                        "security_mode": "none",
                        "from_email": "ops@hotelhgrand.in",
                    }
                )
            with self.assertRaises(SmtpConfigurationValidationError):
                validate_and_save_smtp_settings(
                    {
                        "host": "smtp-relay.brevo.com",
                        "port": 8080,
                        "security_mode": "starttls",
                        "from_email": "ops@hotelhgrand.in",
                    }
                )

    def test_v03_smtp_encryption_uses_v2_and_decrypts_legacy_v1(self):
        with self.app.app_context():
            encrypted_v2 = encrypt_smtp_secret("MySmtpPass!123")
            self.assertIsNotNone(encrypted_v2)
            self.assertTrue(encrypted_v2.startswith("v2$"))
            self.assertEqual(decrypt_smtp_secret(encrypted_v2), "MySmtpPass!123")

            legacy_v1 = _legacy_v1_encrypt("LegacyPass#456", self.secret)
            self.assertEqual(decrypt_smtp_secret(legacy_v1), "LegacyPass#456")

            self.app.config["SMTP_ENCRYPTION_KEY"] = None
            self.app.config["SECRET_KEY"] = ""
            with self.assertRaises(RuntimeError):
                _derive_smtp_keys(b"hotelhgrand-smtp-enc-v2")

    def test_v04_owner_invite_validate_accepts_post_json_body(self):
        resp = self.client.post("/api/auth/owner-invitations/validate", json={"token": "nonexistent-token"})
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.get_json().get("error"), "invalid_invitation_token")

    def test_v07_vercel_json_sets_edge_security_headers(self):
        vercel_path = pathlib.Path(__file__).resolve().parent.parent.parent / "vercel.json"
        cfg = json.loads(vercel_path.read_text(encoding="utf-8"))
        headers_entries = cfg.get("headers", [])
        self.assertTrue(headers_entries)
        header_keys = {h["key"] for h in headers_entries[0]["headers"]}
        for required in (
            "X-Content-Type-Options",
            "X-Frame-Options",
            "Referrer-Policy",
            "Permissions-Policy",
            "Strict-Transport-Security",
        ):
            self.assertIn(required, header_keys)


if __name__ == "__main__":
    unittest.main()
