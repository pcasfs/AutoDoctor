import base64
import json
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError

import lambda_handler


def upload_event(body):
    return {"version": "2.0", "routeKey": "POST /uploads", "body": body, "isBase64Encoded": False}


@pytest.mark.parametrize(("filename", "media_type"), [("belt.wav", "audio/wav"), ("video.mp4", "video/mp4")])
def test_valid_upload_keeps_the_existing_response_shape(monkeypatch, filename, media_type):
    post = {"method": "POST", "url": "https://example.test", "fields": {"key": "raw/test/source"},
            "expiresIn": 900}
    upload = {"id": "test", "object_key": "raw/test/source"}
    db = SimpleNamespace(create_upload=lambda content_type: upload if content_type == media_type else None)
    storage = SimpleNamespace(upload_target=lambda item: post if item == upload else None)
    monkeypatch.setattr(lambda_handler, "cloud_services",
                        lambda: (db, storage, SimpleNamespace(max_upload_bytes=20 * 1024 * 1024)))

    body = json.dumps({"filename": filename, "contentType": media_type}).encode()
    encoded = base64.b64encode(body).decode()
    result = lambda_handler.handler({**upload_event(encoded), "isBase64Encoded": True}, None)

    assert result["statusCode"] == 201
    assert result["headers"]["Cache-Control"] == "no-store"
    assert json.loads(result["body"]) == {"uploadId": "test", "maxBytes": 20 * 1024 * 1024, "upload": post}


def test_bad_upload_never_creates_a_record(monkeypatch):
    def unexpected_services():
        raise AssertionError("Invalid request should not reach AWS")

    monkeypatch.setattr(lambda_handler, "cloud_services", unexpected_services)
    for body in ("{", '{"filename":"","contentType":"video/mp4"}',
                 '{"filename":"belt.wav","contentType":"audio/wav","key":"custom"}'):
        assert lambda_handler.handler(upload_event(body), None)["statusCode"] == 422
    invalid_proxy = {**upload_event("%%%"), "isBase64Encoded": True}
    assert lambda_handler.handler(invalid_proxy, None)["statusCode"] == 422
    assert lambda_handler.handler({"version": "2.0", "routeKey": "GET /health"}, None)["statusCode"] == 404


def test_aws_write_failure_uses_the_existing_error_shape(monkeypatch, caplog):
    def unavailable(_content_type):
        raise ClientError({"Error": {"Code": "AccessDenied", "Message": "private details"}}, "PutItem")

    monkeypatch.setattr(lambda_handler, "cloud_services",
                        lambda: (SimpleNamespace(create_upload=unavailable), None, SimpleNamespace(max_upload_bytes=1024)))
    result = lambda_handler.handler(upload_event('{"filename":"belt.wav","contentType":"audio/wav"}'), None)

    assert result["statusCode"] == 503
    assert json.loads(result["body"]) == {"detail": "CLOUD_STORAGE_UNAVAILABLE"}
    assert "operation=PutItem code=AccessDenied" in caplog.text
    assert "private details" not in caplog.text
