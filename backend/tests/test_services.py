import json
from unittest.mock import Mock

import httpx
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


@pytest.mark.parametrize("status", [200, 401, 429])
def test_nxtcloud_haiku_uses_separate_bearer_key_and_validates_report(monkeypatch, status):
    payload = {"status": "INSUFFICIENT_DATA", "summary": "하이쿠 보고서", "observedFeatures": [],
               "analysisLimitations": ["정상 기준 없음"], "recommendedChecks": []}

    def mock_post(url, **options):
        assert url == "https://bedrock.nxtcloud.kr/v1/chat/completions"
        assert options["headers"] == {"Authorization": "Bearer model-key"}
        assert options["follow_redirects"] is False
        request_body = options["json"]
        assert request_body["model"] == "bedrock-haiku"
        assert request_body["max_tokens"] == 2400
        assert request_body["messages"][0]["role"] == "system"
        report_input = json.loads(request_body["messages"][1]["content"])
        assert report_input["currentFeatures"]["dominantFrequencyHz"] == 440
        assert report_input["recordingSituation"] == "시동 후 차가 멈춰 있을 때"
        message = {"choices": [{"message": {"content": "```json\n" + json.dumps(payload) + "\n```"}}]}
        return httpx.Response(status, json=message, request=httpx.Request("POST", url))

    monkeypatch.setattr("app.report.httpx.post", mock_post)
    settings = Settings(_env_file=None, report_mode="nxtcloud", api_key="app-key", llm_api_key="model-key")
    features = {"durationSeconds": 2, "dominantFrequencyHz": 440, "clippingRatio": 0}
    report, provider, warning = generate_report(features, settings, operating_state="IDLE")
    if status == 200:
        assert provider == "NXTCLOUD_HAIKU"
        assert warning is None
        assert report["summary"] == "하이쿠 보고서"
        assert len(report["analysisLimitations"]) >= 3
    else:
        assert provider == "LOCAL_FALLBACK"
        assert warning == "REPORT_GENERATION_FAILED"
        assert report["status"] == "INSUFFICIENT_DATA"


def test_nxtcloud_requires_model_key():
    with pytest.raises(ValueError, match="LLM_API_KEY"):
        Settings(_env_file=None, report_mode="nxtcloud", api_key="app-key", llm_api_key="")
