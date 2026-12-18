import hashlib
import hmac
import os
import re
import time


PROTECTED_ROUTES = {
    "GET /auth-check",
    "POST /uploads",
    "POST /triage",
    "POST /analyses",
    "GET /analyses/{analysisId}",
    "POST /analyses/{analysisId}/baseline",
}
CODE_PATTERN = re.compile(r"[a-f0-9]{64}")


def lambda_handler(event, _context):
    if event.get("routeKey") not in PROTECTED_ROUTES:
        return {"isAuthorized": False}

    expected_digest = os.getenv("DEMO_CODE_SHA256", "")
    try:
        expires_at = int(os.getenv("DEMO_CODE_EXPIRES_AT", ""))
    except ValueError:
        return {"isAuthorized": False}
    if expires_at <= time.time() or not CODE_PATTERN.fullmatch(expected_digest):
        return {"isAuthorized": False}

    headers = event.get("headers") or {}
    authorization = headers.get("authorization") or headers.get("Authorization", "")
    scheme, _, code = authorization.partition(" ")
    if scheme.lower() != "bearer" or not CODE_PATTERN.fullmatch(code):
        return {"isAuthorized": False}

    actual_digest = hashlib.sha256(code.encode("ascii")).hexdigest()
    return {"isAuthorized": hmac.compare_digest(actual_digest, expected_digest)}
