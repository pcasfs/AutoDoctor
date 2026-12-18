import hashlib
import os
from unittest import TestCase
from unittest.mock import patch

from demo_authorizer import PROTECTED_ROUTES, lambda_handler


CODE = "a" * 64
CONFIG = {"DEMO_CODE_SHA256": hashlib.sha256(CODE.encode()).hexdigest(), "DEMO_CODE_EXPIRES_AT": "200"}


class DemoAuthorizerTest(TestCase):
    def check(self, *, code=CODE, route="GET /auth-check", now=100, config=CONFIG):
        headers = {"authorization": f"Bearer {code}"} if code is not None else {}
        event = {"version": "2.0", "routeKey": route, "headers": headers}
        with patch.dict(os.environ, config, clear=True), patch("demo_authorizer.time.time", return_value=now):
            return lambda_handler(event, None)["isAuthorized"]

    def test_valid_code_authorizes_the_demo_routes(self):
        self.assertEqual(PROTECTED_ROUTES, {
            "GET /auth-check", "POST /uploads", "POST /triage", "POST /analyses",
            "GET /analyses/{analysisId}", "POST /analyses/{analysisId}/baseline",
        })
        for route in PROTECTED_ROUTES:
            with self.subTest(route=route):
                self.assertTrue(self.check(route=route))

    def test_wrong_absent_and_malformed_codes_are_rejected(self):
        for code in ("b" * 64, None, "invalid", "한" * 64):
            with self.subTest(code=code):
                self.assertFalse(self.check(code=code))

    def test_expired_missing_configuration_and_unrelated_route_are_rejected(self):
        self.assertFalse(self.check(now=200))
        self.assertFalse(self.check(config={}))
        self.assertFalse(self.check(route="GET /health"))
