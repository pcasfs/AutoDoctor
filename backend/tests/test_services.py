import json
from unittest.mock import Mock

import pytest
from botocore.stub import Stubber

from app.config import Settings
from app.db import Database
from app.models import AnalysisRequest
from app.report import generate_report
from app.storage import Storage


def test_restart_marks_interrupted_job_failed(tmp_path):
    db = Database(tmp_path / "test.db")
    uid = db.create_upload("audio/wav")["id"]
    aid = db.enqueue(AnalysisRequest(vehicleId="car-001", uploadId=uid))
    assert db.claim()["id"] == aid
    Database(tmp_path / "test.db").recover()
    assert db.analysis(aid)["errorCode"] == "WORKER_INTERRUPTED"


@pytest.mark.parametrize("response", ["not JSON", json.dumps({"status": "NORMAL"})])
def test_invalid_bedrock_response_falls_back(tmp_path, monkeypatch, response):
    client = Mock()
    client.converse.return_value = {"output": {"message": {"content": [{"text": response}]}}}
    monkeypatch.setattr("app.report.boto3.client", lambda *a, **kw: client)
    settings = Settings(_env_file=None, data_dir=tmp_path, report_mode="bedrock", bedrock_model_id="test", api_key="test")
    report, provider, warning = generate_report({"durationSeconds": 2, "dominantFrequencyHz": 440, "clippingRatio": 0}, settings)
    assert report["status"] == "INSUFFICIENT_DATA"
    assert provider == "LOCAL_FALLBACK"
    assert warning == "REPORT_GENERATION_FAILED"


def test_s3_presigned_upload_and_size_check(tmp_path, monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    settings = Settings(_env_file=None, data_dir=tmp_path, storage_mode="s3", s3_bucket="test-audio-bucket", api_key="test")
    storage = Storage(settings)
    upload = {"id": "test", "object_key": "raw/test/source", "content_type": "audio/wav"}
    target = storage.upload_target(upload)
    assert target["method"] == "POST"
    assert target["fields"]["key"] == upload["object_key"]
    with Stubber(storage.s3) as stub:
        stub.add_response("head_object", {"ContentLength": 100, "ContentType": "audio/wav"},
                          {"Bucket": settings.s3_bucket, "Key": upload["object_key"]})
        storage.check(upload)
        stub.assert_no_pending_responses()


def test_cloud_configuration_requires_key():
    with pytest.raises(ValueError):
        Settings(_env_file=None, storage_mode="s3", s3_bucket="test", api_key="")


def test_valid_bedrock_report_preserves_limitations(tmp_path, monkeypatch):
    client = Mock()
    payload = {"status": "INSUFFICIENT_DATA", "summary": "특징 추출 완료", "observedFeatures": [],
               "analysisLimitations": ["정상 기준 없음"], "recommendedChecks": []}
    client.converse.return_value = {"output": {"message": {"content": [{"text": json.dumps(payload)}]}}}
    monkeypatch.setattr("app.report.boto3.client", lambda *a, **kw: client)
    settings = Settings(_env_file=None, data_dir=tmp_path, report_mode="bedrock", bedrock_model_id="test", api_key="test")
    report, provider, warning = generate_report({"durationSeconds": 2, "dominantFrequencyHz": 440, "clippingRatio": 0}, settings)
    assert provider == "BEDROCK"
    assert warning is None
    assert len(report["analysisLimitations"]) >= 3
