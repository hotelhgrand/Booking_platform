import json
import os
import unittest
from unittest.mock import patch

from app import create_app
from app.services.email_service import _resolve_smtp_settings_file
from app.services.expense_receipts import (
    _should_use_cloudinary_receipts,
    is_cloudinary_receipt_key,
)
from app.services.rate_limiter import RateLimiterError, UpstashRedisSlidingWindowLimiter


class _FakeHttpResponse:
    def __init__(self, body: dict):
        self._raw = json.dumps(body).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestVercelServerlessReadiness(unittest.TestCase):
    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "SECRET_KEY": "test-secret-key-for-vercel-serverless-unit-tests",
                "CRON_SECRET": "super-secret-cron-token-12345",
            }
        )
        self.client = self.app.test_client()

    def test_internal_cron_fails_closed_when_secret_missing(self):
        self.app.config["CRON_SECRET"] = ""
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CRON_SECRET", None)
            resp = self.client.post("/api/internal/cron/cancel-expired-unpaid")
        self.assertEqual(resp.status_code, 503)

    def test_internal_cron_rejects_missing_or_wrong_bearer_token(self):
        resp_missing = self.client.post("/api/internal/cron/cancel-expired-unpaid")
        self.assertEqual(resp_missing.status_code, 401)

        resp_wrong = self.client.post(
            "/api/internal/cron/cancel-expired-unpaid",
            headers={"Authorization": "Bearer wrong-token"},
        )
        self.assertEqual(resp_wrong.status_code, 401)

    def test_internal_cron_executes_sweep_with_valid_secret(self):
        fake_summary = {
            "dry_run": True,
            "grace_minutes": 30,
            "cutoff_at": "2026-12-26T16:00:00+00:00",
            "evaluated_count": 0,
            "cancelled_count": 0,
            "skipped_paid_count": 0,
            "skipped_state_count": 0,
        }
        with patch(
            "app.routes.internal_cron.cancel_expired_unpaid_bookings",
            return_value=fake_summary,
        ) as mock_sweep:
            resp = self.client.post(
                "/api/internal/cron/cancel-expired-unpaid?dry_run=true",
                headers={"Authorization": "Bearer super-secret-cron-token-12345"},
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
        self.assertEqual(resp.get_json(), fake_summary)
        mock_sweep.assert_called_once_with(dry_run=True)

    def test_smtp_settings_file_disabled_on_vercel(self):
        with self.app.app_context():
            self.app.config["TESTING"] = False
            self.app.config["SMTP_SETTINGS_PATH"] = None
            with patch.dict(os.environ, {"VERCEL": "1"}):
                self.assertIsNone(_resolve_smtp_settings_file())

    def test_cloudinary_receipt_mode_and_key_detection(self):
        self.assertTrue(is_cloudinary_receipt_key("cld:" + "a" * 32 + ".pdf"))
        self.assertTrue(is_cloudinary_receipt_key("cld:" + "b" * 32 + ".jpg"))
        self.assertFalse(is_cloudinary_receipt_key("a" * 32 + ".pdf"))
        self.assertFalse(is_cloudinary_receipt_key("cld:../evil.pdf"))

        with self.app.app_context():
            self.app.config["CLOUDINARY_CLOUD_NAME"] = "demo"
            self.app.config["CLOUDINARY_API_KEY"] = "key"
            self.app.config["CLOUDINARY_API_SECRET"] = "secret"
            self.app.config["EXPENSE_RECEIPT_STORAGE"] = ""
            with patch.dict(os.environ, {"VERCEL": "1"}):
                self.assertTrue(_should_use_cloudinary_receipts())

    def test_upstash_redis_limiter_check_and_record(self):
        calls = []

        def fake_urlopen(req, timeout=None):
            calls.append((req.full_url, req.get_header("Authorization"), json.loads(req.data.decode("utf-8"))))
            return _FakeHttpResponse({"result": [1, 0]})

        limiter = UpstashRedisSlidingWindowLimiter(
            rest_url="https://example.upstash.io/",
            rest_token="tok-123",
            key_prefix="hhg:test:",
            urlopen_fn=fake_urlopen,
        )
        allowed, retry_after = limiter.check_and_record([("ip:1.2.3.4", 10, 60)])
        self.assertTrue(allowed)
        self.assertEqual(retry_after, 0)
        self.assertEqual(calls[0][0], "https://example.upstash.io")
        self.assertEqual(calls[0][1], "Bearer tok-123")
        self.assertEqual(calls[0][2][0], "EVAL")

    def test_upstash_redis_limiter_blocks_and_raises_on_error(self):
        limiter = UpstashRedisSlidingWindowLimiter(
            rest_url="https://example.upstash.io",
            rest_token="tok-123",
            urlopen_fn=lambda req, timeout=None: _FakeHttpResponse({"result": [0, 42]}),
        )
        allowed, retry_after = limiter.check_and_record([("ip:1.2.3.4", 10, 60)])
        self.assertFalse(allowed)
        self.assertEqual(retry_after, 42)

        bad_limiter = UpstashRedisSlidingWindowLimiter(
            rest_url="https://example.upstash.io",
            rest_token="tok-123",
            urlopen_fn=lambda req, timeout=None: _FakeHttpResponse({"error": "ERR boom"}),
        )
        with self.assertRaises(RateLimiterError):
            bad_limiter.check_and_record([("ip:1.2.3.4", 10, 60)])


if __name__ == "__main__":
    unittest.main()
