import json
import logging
import unittest

from app import create_app
from app.observability import StructuredJsonFormatter


class TestObservability(unittest.TestCase):
    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "SECRET_KEY": "test-secret-key-for-observability-unit-tests-only",
            }
        )
        self.client = self.app.test_client()

    def test_generates_request_id_header_when_missing(self):
        resp = self.client.get("/api/health")
        self.assertEqual(resp.status_code, 200)
        req_id = resp.headers.get("X-Request-ID")
        self.assertIsNotNone(req_id)
        self.assertGreaterEqual(len(req_id), 8)

    def test_propagates_valid_incoming_request_id(self):
        resp = self.client.get("/api/health", headers={"X-Request-ID": "req-abc12345_XYZ"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("X-Request-ID"), "req-abc12345_XYZ")

    def test_replaces_invalid_incoming_request_id(self):
        resp = self.client.get("/api/health", headers={"X-Request-ID": "bad value!@#"})
        self.assertEqual(resp.status_code, 200)
        req_id = resp.headers.get("X-Request-ID")
        self.assertIsNotNone(req_id)
        self.assertNotIn("bad", req_id)

    def test_structured_json_formatter_redacts_sensitive_fields(self):
        formatter = StructuredJsonFormatter()
        record = logging.LogRecord(
            name="test.logger",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="auth_event",
            args=(),
            exc_info=None,
        )
        record.structured_fields = {
            "event": "login",
            "password": "super-secret-password",
            "nested": {
                "access_token": "jwt.token.here",
                "x-guest-token": "guest-tok",
                "status_code": 200,
            },
        }
        parsed = json.loads(formatter.format(record))
        self.assertEqual(parsed["event"], "login")
        self.assertEqual(parsed["password"], "[REDACTED]")
        self.assertEqual(parsed["nested"]["access_token"], "[REDACTED]")
        self.assertEqual(parsed["nested"]["x-guest-token"], "[REDACTED]")
        self.assertEqual(parsed["nested"]["status_code"], 200)


if __name__ == "__main__":
    unittest.main()
