from copy import deepcopy
import json
from pathlib import Path

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws
from fastapi.testclient import TestClient

from app.comparison import compare_history, PREPROCESSING_VERSION
from app.config import Settings
from app.dynamo import DynamoDatabase
from app.models import AnalysisRequest
from app.main import create_app
from app.report import generate_report
from app.storage import Storage
from app.worker import Worker
from test_api import wav_bytes, wait_result

CONTEXT = {"location": "엔진룸 주변", "operatingState": "IDLE", "engineWarm": True, "rpm": 800}
FEATURES = {"rms": 0.2, "dominantFrequencyHz": 440.0, "spectralCentroidHz": 500.0, "sampleRate": 16000}


def historical_item():
    return {"analysisId": "old", "createdAt": "2026-01-01T00:00:00+00:00", "status": "COMPLETED",
            "recordingContext": deepcopy(CONTEXT), "result": {"features": deepcopy(FEATURES),
            "assessment": {"modelVersion": None}, "preprocessingVersion": PREPROCESSING_VERSION,
            "report": {"summary": "미검증 AI 의견"}, "reportKey": "reports/old.json"}}


def test_numeric_comparison_and_zero_denominator():
    old = historical_item()
    old["result"]["features"]["rms"] = 0
    comparison = compare_history({**FEATURES, "dominantFrequencyHz": 660.0}, CONTEXT, [old])
    changes = comparison["references"][0]["changes"]
    assert changes["dominantFrequencyHz"]["delta"] == 220
    assert changes["dominantFrequencyHz"]["percentChange"] == 50
    assert changes["rms"]["percentChange"] is None


@pytest.mark.parametrize("mutate,reason", [
    (lambda x: x["recordingContext"].update(rpm=None), "RECORDING_CONTEXT_INCOMPLETE"),
    (lambda x: x["recordingContext"].update(rpm=1000), "RECORDING_CONTEXT_MISMATCH"),
    (lambda x: x["result"].update(preprocessingVersion="old"), "PREPROCESSING_VERSION_MISMATCH"),
    (lambda x: x["result"]["features"].update(sampleRate=48000), "SAMPLE_RATE_MISMATCH"),
    (lambda x: x.update(status="FAILED"), "NOT_COMPLETED"),
])
def test_noncomparable_records_excluded(mutate, reason):
    old = historical_item()
    mutate(old)
    comparison = compare_history(FEATURES, CONTEXT, [old])
    assert comparison["status"] == "NO_COMPARABLE_HISTORY"
    assert comparison["excludedReasons"] == {reason: 1}


@pytest.fixture
def cloud(tmp_path):
    with mock_aws():
        settings = Settings(_env_file=None, data_dir=tmp_path, database_mode="dynamodb", storage_mode="s3",
                            report_mode="local", s3_bucket="auto-doctor-test", api_key="test", aws_region="us-east-1")
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=settings.s3_bucket)
        client = boto3.client("dynamodb", region_name="us-east-1")
        template = json.loads((Path(__file__).parents[1] / "infra/storage-stack.json").read_text())
        for logical, name in (("Analyses", settings.dynamodb_table), ("Uploads", settings.dynamodb_uploads_table)):
            properties = deepcopy(template["Resources"][logical]["Properties"])
            properties["TableName"] = name
            client.create_table(**properties)
        storage = Storage(settings)
        yield settings, DynamoDatabase(settings, storage), storage


def queue_audio(db, storage, vehicle="car-001", frequency=440):
    upload = db.create_upload("audio/wav")
    storage.s3.put_object(Bucket=storage.settings.s3_bucket, Key=upload["object_key"], Body=wav_bytes(frequency=frequency), ContentType="audio/wav")
    storage.check(upload)
    request = AnalysisRequest(vehicleId=vehicle, uploadId=upload["id"], recordingContext=CONTEXT)
    return db.enqueue(request), request


def test_lambda_enqueues_work_and_reads_existing_ec2_worker_result(cloud, monkeypatch):
    import lambda_handler

    settings, db, storage = cloud
    monkeypatch.setattr(lambda_handler, "cloud_services", lambda: (db, storage, settings))

    def call(route, body):
        result = lambda_handler.handler({"version": "2.0", "routeKey": route, "body": json.dumps(body)}, None)
        return result["statusCode"], json.loads(result["body"])

    def lookup(analysis_id):
        response = lambda_handler.handler({
            "version": "2.0", "routeKey": "GET /analyses/{analysisId}",
            "pathParameters": {"analysisId": analysis_id},
        }, None)
        assert response["headers"]["Cache-Control"] == "no-store"
        return response["statusCode"], json.loads(response["body"])

    assert lookup("not-a-uuid")[0] == 422
    payload = {"vehicleId": "lambda-demo", "uploadId": "6755c3ae-5a6a-433b-a81f-caa957192e23",
               "recordingContext": {"operatingState": "IDLE", "targetSystem": "drive_belt_system"}}
    assert lookup(payload["uploadId"]) == (404, {"detail": "ANALYSIS_NOT_FOUND"})
    assert call("POST /analyses", payload) == (404, {"detail": "UPLOAD_NOT_FOUND"})
    status, issued = call("POST /uploads", {"filename": "belt.wav", "contentType": "audio/wav"})
    assert status == 201
    payload["uploadId"] = issued["uploadId"]
    assert call("POST /analyses", payload) == (502, {"detail": "STORAGE_UNAVAILABLE_OR_UPLOAD_MISSING"})
    storage.s3.put_object(Bucket=settings.s3_bucket, Key=issued["upload"]["fields"]["key"],
                          Body=wav_bytes(), ContentType="audio/wav")

    status, submitted = call("POST /analyses", payload)
    assert status == 202
    analysis_id = submitted["analysisId"]
    assert submitted["statusUrl"] == f"/analyses/{analysis_id}"
    assert call("POST /analyses", payload) == (202, submitted)
    assert call("POST /analyses", {**payload, "vehicleId": "different-car"}) == (409, {"detail": "UPLOAD_ALREADY_USED"})
    status, pending = lookup(analysis_id)
    assert status == 200
    assert pending["status"] == "QUEUED"
    assert pending["result"] is None

    worker_db = DynamoDatabase(settings, storage)
    job = worker_db.claim()
    assert job["id"] == analysis_id
    assert job["upload_id"] == issued["uploadId"]
    status, processing = lookup(analysis_id)
    assert status == 200
    assert processing["status"] == "PROCESSING"
    assert processing["result"] is None

    report_fixture = {
        "summary": "테스트용 하이쿠 요약", "observedFeatures": [],
        "analysisLimitations": ["테스트용 한계"], "recommendedChecks": [],
    }
    monkeypatch.setattr("app.worker.generate_report", lambda *args, **kwargs: (report_fixture, "NXTCLOUD_HAIKU", None))
    Worker(worker_db, storage, settings).process(job)
    status, completed = lookup(analysis_id)
    assert status == 200
    assert completed == worker_db.analysis(analysis_id)
    assert completed["status"] == "COMPLETED"
    assert completed["result"]["reportProvider"] == "NXTCLOUD_HAIKU"
    assert completed["result"]["report"]["summary"] == report_fixture["summary"]
    assert completed["result"]["report"]["analysisLimitations"] == report_fixture["analysisLimitations"]
    assert worker_db.claim() is None


def test_cloud_history_to_report_pipeline(cloud):
    settings, db, storage = cloud
    worker = Worker(db, storage, settings)
    first, request = queue_audio(db, storage)
    assert db.enqueue(request) == first
    with pytest.raises(ValueError, match="UPLOAD_ALREADY_USED"):
        db.enqueue(request.model_copy(update={"vehicleId": "different-car"}))
    worker.process(db.claim())
    first_detail = db.analysis(first)
    assert first_detail["status"] == "COMPLETED", first_detail
    assert first_detail["result"]["comparison"]["references"] == []
    second, _ = queue_audio(db, storage, frequency=660)
    worker.process(db.claim())
    detail = db.analysis(second)
    assert detail["status"] == "COMPLETED", detail
    refs = detail["result"]["comparison"]["references"]
    assert [r["analysisId"] for r in refs] == [first]
    assert refs[0]["changes"]["dominantFrequencyHz"]["delta"] == pytest.approx(220, abs=5)
    assert "과거 분석 1건" in detail["result"]["report"]["summary"]
    assert detail["result"]["assessment"]["anomalyScore"] is None
    record = db.table().get_item(Key={"analysisId": second})["Item"]
    assert record["referenceAnalysisIds"] == [first]
    assert "mfccMean" not in json.dumps(record, default=str)
    assert "result" not in record
    assert record["diagnosisStatus"] == "INSUFFICIENT_DATA"
    assert storage.s3.head_object(Bucket=settings.s3_bucket, Key=record["processedKey"])["ContentType"] == "audio/wav"
    assert storage.load_report(record["reportKey"]) == detail["result"]
    assert [i["analysisId"] for i in db.history("car-001", 1, 0)] == [second]
    assert [i["analysisId"] for i in db.history("car-001", 1, 1)] == [first]
    assert db.history("other-car", 10, 0) == []
    assert [i["analysisId"] for i in db.history("car-001", 10, 0, before=detail["createdAt"])] == [first]


def test_cloud_claim_ownership_and_expiration(cloud):
    settings, db, storage = cloud
    aid, _ = queue_audio(db, storage)
    job = db.claim()
    assert job["id"] == aid
    other = DynamoDatabase(settings, storage)
    other.recover()
    assert other.claim() is None
    with pytest.raises(ClientError):
        other.finish(aid, error="BAD", claim_token="wrong")
    db.table().update_item(Key={"analysisId": aid}, UpdateExpression="SET leaseUntil=:expired", ExpressionAttributeValues={":expired": 1})
    other.recover()
    assert db.analysis(aid)["errorCode"] == "WORKER_INTERRUPTED"
    with pytest.raises(ClientError):
        db.finish(aid, error="LATE", claim_token=job["claim_token"])


def test_api_uses_dynamodb_and_s3_without_sqlite(cloud):
    settings, db, storage = cloud
    with TestClient(create_app(settings), headers={"X-API-Key": "test"}) as client:
        assert client.get("/health").json()["databaseMode"] == "dynamodb"
        response = client.post("/uploads", json={"filename": "engine.wav", "contentType": "audio/wav"})
        assert response.status_code == 201
        uid = response.json()["uploadId"]
        key = response.json()["upload"]["fields"]["key"]
        storage.s3.put_object(Bucket=settings.s3_bucket, Key=key, Body=wav_bytes(), ContentType="audio/wav")
        response = client.post("/analyses", json={"vehicleId": "api-car", "uploadId": uid, "recordingContext": CONTEXT})
        assert response.status_code == 202
        aid = response.json()["analysisId"]
        result = wait_result(client, aid)
        assert result["status"] == "COMPLETED", result
        assert client.get("/vehicles/api-car/analyses/latest").json()["analysisId"] == aid
        assert client.get("/vehicles/api-car/analyses").json()["items"][0]["analysisId"] == aid
        assert not (settings.data_dir / "app.sqlite3").exists()


def test_bedrock_receives_calculated_history(tmp_path, monkeypatch):
    from unittest.mock import Mock
    response = {"status": "INSUFFICIENT_DATA", "summary": "비교 완료", "observedFeatures": [], "analysisLimitations": ["판정 불가"], "recommendedChecks": []}
    client = Mock()
    client.converse.return_value = {"output": {"message": {"content": [{"text": json.dumps(response)}]}}}
    monkeypatch.setattr("app.report.boto3.client", lambda *a, **kw: client)
    settings = Settings(_env_file=None, data_dir=tmp_path, report_mode="bedrock", bedrock_model_id="test", api_key="test")
    comparison = compare_history(FEATURES, CONTEXT, [historical_item()])
    report, provider, _ = generate_report({**FEATURES, "durationSeconds": 2, "clippingRatio": 0}, settings, comparison)
    assert provider == "BEDROCK"
    payload = json.loads(client.converse.call_args.kwargs["messages"][0]["content"][0]["text"])
    assert payload["historicalComparison"]["references"][0]["analysisId"] == "old"
    assert payload["historicalComparison"]["references"][0]["changes"]["rms"]["delta"] == 0
    assert any("미" in s or "고장" in s for s in report["analysisLimitations"])
