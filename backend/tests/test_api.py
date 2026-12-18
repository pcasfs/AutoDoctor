import io
import json
import subprocess
import time
from types import SimpleNamespace
from uuid import uuid4

import numpy as np
import imageio_ffmpeg
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from app.assessment import (AssessmentReferences, FEATURE_VERSIONS, SampleContext,
                            assessment_reference_sets, comparison_audio, select_reference_set)
from app.audio import extract_features
from app.config import Settings
from app.main import create_app


def wav_bytes(seconds=2, frequency=440, silent=False):
    rate = 16000
    t = np.arange(int(rate * seconds)) / rate
    y = np.zeros_like(t) if silent else 0.2 * np.sin(2 * np.pi * frequency * t)
    stream = io.BytesIO()
    sf.write(stream, y, rate, format="WAV", subtype="PCM_16")
    return stream.getvalue()


@pytest.fixture
def client(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path, storage_mode="local", report_mode="local", api_key="", max_duration_seconds=3)
    with TestClient(create_app(settings)) as client:
        yield client


def upload(client, data, content_type="audio/wav", filename="../../sample.wav"):
    response = client.post("/uploads", json={"filename": filename, "contentType": content_type})
    assert response.status_code == 201
    target = response.json()
    response = client.put(target["upload"]["url"], content=data, headers={"Content-Type": content_type})
    assert response.status_code == 200
    return target["uploadId"]


def wait_result(client, aid):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        response = client.get(f"/analyses/{aid}")
        assert response.status_code == 200
        result = response.json()
        if result["status"] in {"COMPLETED", "FAILED"}:
            return result
        time.sleep(0.05)
    pytest.fail("Analysis did not finish")


def test_real_audio_pipeline_and_idempotency(client):
    uid = upload(client, wav_bytes())
    request = {"vehicleId": "car-001", "uploadId": uid, "recordingContext": {"rpm": 800}}
    response = client.post("/analyses", json=request)
    assert response.status_code == 202
    aid = response.json()["analysisId"]
    assert client.post("/analyses", json=request).json()["analysisId"] == aid
    assert client.post("/analyses", json={**request, "vehicleId": "car-002"}).status_code == 409
    result = wait_result(client, aid)
    assert result["status"] == "COMPLETED", result
    features = result["result"]["features"]
    assert features["dominantFrequencyHz"] == pytest.approx(440, abs=5)
    assert features["rms"] == pytest.approx(0.2 / np.sqrt(2), abs=0.001)
    assert len(features["mfccMean"]) == 20
    assert result["result"]["assessment"]["status"] == "INSUFFICIENT_DATA"
    assert result["result"]["reportProvider"] == "LOCAL_TEMPLATE"
    history = client.get("/vehicles/car-001/analyses").json()["items"]
    assert len(history) == 1
    assert history[0]["analysisId"] == aid


def test_unknown_recording_situation_returns_features_without_part_assessment(client):
    uid = upload(client, wav_bytes())
    response = client.post("/analyses", json={"vehicleId": "car-001", "uploadId": uid,
                                             "recordingContext": {"operatingState": None}})
    assert response.status_code == 202
    result = wait_result(client, response.json()["analysisId"])
    assert result["status"] == "COMPLETED"
    assert result["recordingContext"]["operatingState"] is None
    assert result["recordingContext"]["targetSystem"] is None
    assert result["result"]["assessment"]["modelVersion"] is None
    assert result["result"]["situationInference"]["operatingState"] is None
    assert result["result"]["features"]["dominantFrequencyHz"] == pytest.approx(440, abs=5)


@pytest.mark.parametrize(("is_startup", "state", "target"), [
    (True, "STARTUP", "starter_motor"), (False, "IDLE", "drive_belt_system"),
])
def test_acoustic_situation_routes_unknown_recording(tmp_path, is_startup, state, target):
    rate = 16000
    t = np.arange(4 * rate) / rate
    samples = 0.08 * np.sin(2 * np.pi * 50 * t) + 0.05 * np.sin(2 * np.pi * 100 * t)
    if is_startup:
        first = t < 1
        samples[first] = (0.12 + 0.08 * np.sin(2 * np.pi * 9 * t[first])) * np.sin(2 * np.pi * 105 * t[first])
    else:
        samples += 0.12 * np.sin(2 * np.pi * 2100 * t)
    wave = io.BytesIO()
    sf.write(wave, samples, rate, format="WAV", subtype="PCM_16")
    settings = Settings(_env_file=None, data_dir=tmp_path, assessment_mode="off", report_mode="local")
    with TestClient(create_app(settings)) as client:
        uid = upload(client, wave.getvalue())
        response = client.post("/analyses", json={"vehicleId": "car", "uploadId": uid,
                                                 "recordingContext": {"operatingState": None}})
        assert response.status_code == 202
        completed = wait_result(client, response.json()["analysisId"])
    assert completed["status"] == "COMPLETED", completed
    assert completed["recordingContext"]["operatingState"] is None
    result = completed["result"]
    assert result["situationInference"]["operatingState"] == state
    assert result["assessment"]["targetSystem"] == target


def test_mock_assessment_measures_high_frequency_and_reaches_report(tmp_path):
    rate = 16000
    t = np.arange(2 * rate) / rate
    samples = 0.1 * np.sin(2 * np.pi * 220 * t)
    for start in (0.4, 1.1):
        mask = (t >= start) & (t < start + 0.15)
        samples[mask] += 0.25 * np.sin(2 * np.pi * 2500 * t[mask])
    normal_path, abnormal_path = tmp_path / "normal.wav", tmp_path / "abnormal.wav"
    normal_path.write_bytes(wav_bytes(frequency=220))
    sf.write(abnormal_path, samples, rate)
    options = SimpleNamespace(sample_rate=rate, max_duration_seconds=3)
    context = SampleContext()
    normal = comparison_audio(extract_features(normal_path, tmp_path / "normalized.wav", options,
                                               include_high_frequency=True), context)
    abnormal = comparison_audio(extract_features(abnormal_path, tmp_path / "normalized.wav", options,
                                                 include_high_frequency=True), context)
    assert normal.features.highFrequency.eventCount == 0
    events = abnormal.features.highFrequency.events
    assert [event.startSeconds for event in events] == pytest.approx([0.4, 1.1], abs=0.04)
    assert [event.peakFrequencyHz for event in events] == pytest.approx([2500, 2500], abs=32)

    references = tmp_path / "references.json"
    references.write_text(AssessmentReferences(normalReference=normal, abnormalReference=abnormal)
                          .model_dump_json(), encoding="utf-8")
    settings = Settings(_env_file=None, data_dir=tmp_path / "data", assessment_mode="mock",
                        assessment_reference_file=references, sample_rate=rate, report_mode="local",
                        storage_mode="local", database_mode="sqlite", api_key="")
    with TestClient(create_app(settings)) as client:
        uid = upload(client, abnormal_path.read_bytes())
        aid = client.post("/analyses", json={"vehicleId": "car-001", "uploadId": uid}).json()["analysisId"]
        response = wait_result(client, aid)
        assert response["status"] == "COMPLETED", response
        result = response["result"]
        assert result["assessment"]["status"] == "INSUFFICIENT_DATA"
        assert result["assessment"]["provider"] == "MOCK"
        assert result["assessment"]["referenceDataGaps"] == ["operatingState", "location"]
        assert any("검사음 2개, 정상 참고음 0개, 이상 참고음 2개" in line
                   for line in result["report"]["observedFeatures"])


@pytest.mark.parametrize("target,state,feature_key", [
    ("drive_belt_system", "IDLE", "highFrequency"),
    ("starter_motor", "STARTUP", "starter"),
    ("timing_chain", "STARTUP", "impacts"),
    ("ignition_idle", "IDLE", "idlePulses"),
    ("alternator", "IDLE", "spectrum"),
])
def test_selected_target_reaches_result_without_model(client, target, state, feature_key):
    uid = upload(client, wav_bytes())
    context = {"targetSystem": target, "operatingState": state}
    response = client.post("/analyses", json={"vehicleId": "car-001", "uploadId": uid, "recordingContext": context})
    assert response.status_code == 202, response.text
    response = wait_result(client, response.json()["analysisId"])
    assert response["status"] == "COMPLETED", response
    result = response["result"]
    assert feature_key in result["features"]
    assert result["assessment"]["targetSystem"] == target
    assert result["assessment"]["provider"] == "FEATURES_ONLY"
    assert result["assessment"]["referenceComparisonPrepared"] is False


def test_starter_requires_startup_recording(client):
    uid = upload(client, wav_bytes())
    response = client.post("/analyses", json={"vehicleId": "car-001", "uploadId": uid,
                                            "recordingContext": {"targetSystem": "starter_motor", "operatingState": "IDLE"}})
    assert response.status_code == 422


@pytest.mark.parametrize("target,state,gpt_reply,use_pool", [
    ("drive_belt_system", "IDLE", "NORMAL_SUSPECTED", True),
    ("starter_motor", "STARTUP", "ABNORMAL_SUSPECTED", True),
    ("timing_chain", "STARTUP", "INSUFFICIENT_DATA", True),
    ("timing_chain", "IDLE", "NORMAL_SUSPECTED", True),
    ("ignition_idle", "IDLE", "ABNORMAL_SUSPECTED", True),
    ("alternator", "IDLE", "NORMAL_SUSPECTED", True),
    ("alternator", "IDLE", None, False),
])
def test_model_assessment_and_report_handoff(tmp_path, monkeypatch, target, state, gpt_reply, use_pool):
    calls = []

    def chat(settings, payload, *, model, **kwargs):
        calls.append(model)
        body = json.loads(payload)
        if model == "bedrock-gpt-6.1-sol":
            assert body["targetSystem"] == target
            assert set(body) == {"targetSystem", "featureVersion", "preprocessingVersion",
                                 "normalReference", "abnormalReference", "test"}
            for role in ("normalReference", "abnormalReference"):
                assert body[role]["recordingContext"]["operatingState"] == state
                if use_pool:
                    assert body[role]["recordingContext"]["rpm"] == 800
            if gpt_reply is None:
                return '{"status": "invalid"}'
            return json.dumps({"status": gpt_reply, "reason": "비교 근거", "limitation": "녹음 조건 한계"})
        raise AssertionError(model)

    def report_post(key, body, timeout):
        calls.append(body["model"])
        assert key == "model-key"
        report_input = json.loads(body["messages"][1]["content"])
        if gpt_reply is None:
            assert "referenceAssessment" not in report_input
        else:
            assert report_input["referenceAssessment"]["reason"] == "비교 근거"
        return json.dumps({"summary": "맞춤 보고서", "observedFeatures": [], "analysisLimitations": ["보고서 한계"],
                           "recommendedChecks": [], "driverExplanation": "설명", "mechanicNote": "메모",
                           "nextActions": []})

    monkeypatch.setattr("app.assessment.nxtcloud_chat_text", chat)
    monkeypatch.setattr("app.claude_ai._gateway_post", report_post)
    reference_dir = tmp_path / "refs"
    reference_dir.mkdir()
    source = tmp_path / "tone.wav"
    audio = wav_bytes()
    source.write_bytes(audio)
    settings = Settings(_env_file=None, data_dir=tmp_path / "data", assessment_mode="nxtcloud",
                        assessment_reference_dir=reference_dir, report_mode="nxtcloud",
                        llm_api_key="model-key", api_key="backend-key")
    features = extract_features(source, tmp_path / "normalized.wav", settings, target=target)
    sample = comparison_audio(features, SampleContext(operatingState=state))
    refs = AssessmentReferences(targetSystem=target, featureVersion=FEATURE_VERSIONS[target],
                                normalReference=sample, abnormalReference=sample)
    (reference_dir / f"{target}.json").write_text(refs.model_dump_json(), encoding="utf-8")
    context = {"targetSystem": target, "operatingState": state}
    if use_pool:
        pool = reference_dir / target
        pool.mkdir()
        candidates = [("SET-01", state, 1400), ("SET-02", state, 800)]
        if target == "timing_chain":
            other_state = "STARTUP" if state == "IDLE" else "IDLE"
            candidates.append(("SET-00", other_state, 820))
        for set_id, operating_state, rpm in candidates:
            candidate = comparison_audio(features, SampleContext(operatingState=operating_state, rpm=rpm))
            pair = AssessmentReferences(targetSystem=target, featureVersion=FEATURE_VERSIONS[target],
                                        normalReference=candidate, abnormalReference=candidate)
            (pool / f"{set_id}.json").write_text(pair.model_dump_json(), encoding="utf-8")
        context["rpm"] = 820
        if target == "timing_chain":
            sets = assessment_reference_sets(settings)[target]
            assert select_reference_set(sample, sets[:1])[0] is None

            (pool / "mixed-states.json").write_text(pair.model_copy(
                update={"normalReference": sample}).model_dump_json(), encoding="utf-8")
            with pytest.raises(ValueError, match="same confirmed operating state"):
                assessment_reference_sets(settings)
            (pool / "mixed-states.json").unlink()

    with TestClient(create_app(settings), headers={"X-API-Key": "backend-key"}) as client:
        uid = upload(client, audio)
        response = client.post("/analyses", json={"vehicleId": "car-001", "uploadId": uid, "recordingContext": context})
        assert response.status_code == 202, response.text
        completed = wait_result(client, response.json()["analysisId"])
        assert completed["status"] == "COMPLETED", completed
    result = completed["result"]
    assert calls == ["bedrock-gpt-6.1-sol", "bedrock-gpt-6.1-sol"]
    assert result["features"]["durationSeconds"] == 2.0
    if state == "IDLE":
        assert result["comparison"]["baseline"]["status"] == "RECORDING_TOO_SHORT"
    assert result["reportProvider"] == "NXTCLOUD_GPT" and result["report"]["mechanicNote"] == "메모"
    assert result["assessment"]["status"] == (gpt_reply or "INSUFFICIENT_DATA")
    assert result["assessment"]["provider"] == ("NXTCLOUD_GPT" if gpt_reply else "LOCAL_FALLBACK")
    selection = result["assessment"]["referenceSelection"]
    if use_pool:
        assert selection["setId"] == "SET-02"
        assert any("20rpm" in reason for reason in selection["reasons"])
    else:
        assert selection["setId"] == target
    assert result["warnings"] == ([] if gpt_reply else ["ASSESSMENT_GENERATION_FAILED"])


@pytest.mark.parametrize("data,error", [
    (b"this is not audio", "AUDIO_DECODE_FAILED"),
    (wav_bytes(silent=True), "AUDIO_SILENT"),
    (wav_bytes(seconds=0.2), "AUDIO_TOO_SHORT"),
    (wav_bytes(seconds=4), "AUDIO_TOO_LONG"),
])
def test_bad_audio_reaches_failed_state(client, data, error):
    uid = upload(client, data)
    aid = client.post("/analyses", json={"vehicleId": "car-001", "uploadId": uid}).json()["analysisId"]
    result = wait_result(client, aid)
    assert result["status"] == "FAILED"
    assert result["errorCode"] == error


def test_missing_upload_and_metadata_validation(client):
    assert client.post("/analyses", json={"vehicleId": "car-001", "uploadId": str(uuid4())}).status_code == 404
    assert client.post("/analyses", json={"vehicleId": "../car", "uploadId": str(uuid4())}).status_code == 422
    response = client.post("/uploads", json={"filename": "x.wav", "contentType": "audio/wav"})
    uid = response.json()["uploadId"]
    assert client.post("/analyses", json={"vehicleId": "car-001", "uploadId": uid}).status_code == 409
    assert client.put(f"/uploads/{uid}/content", content=b"x", headers={"Content-Type": "text/plain"}).status_code == 415
    assert client.put(f"/uploads/{uid}/content", content=b"", headers={"Content-Type": "audio/wav"}).status_code == 422


def test_upload_cannot_be_replaced(client):
    uid = upload(client, wav_bytes())
    response = client.put(f"/uploads/{uid}/content", content=wav_bytes(frequency=880), headers={"Content-Type": "audio/wav"})
    assert response.status_code == 409


def test_m4a_input_is_decoded(client, tmp_path):
    source = tmp_path / "tone.wav"
    source.write_bytes(wav_bytes())
    m4a = tmp_path / "tone.m4a"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-i", str(source), "-c:a", "aac", str(m4a)], check=True, capture_output=True, timeout=30)
    uid = upload(client, m4a.read_bytes(), "audio/mp4")
    aid = client.post("/analyses", json={"vehicleId": "car-m4a", "uploadId": uid}).json()["analysisId"]
    result = wait_result(client, aid)
    assert result["status"] == "COMPLETED", result
    assert result["result"]["features"]["dominantFrequencyHz"] == pytest.approx(440, abs=5)


@pytest.mark.parametrize("has_audio", [True, False])
def test_mp4_uses_audio_track(client, tmp_path, has_audio):
    source = tmp_path / "tone.wav"
    source.write_bytes(wav_bytes())
    mp4 = tmp_path / "video.mp4"
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
               "color=size=32x32:rate=10:duration=2"]
    if has_audio:
        command.extend(["-i", str(source), "-c:a", "aac"])
    command.extend(["-c:v", "mpeg4", str(mp4)])
    subprocess.run(command, check=True, capture_output=True, timeout=30)
    uid = upload(client, mp4.read_bytes(), "video/mp4", filename="video.mp4")
    aid = client.post("/analyses", json={"vehicleId": "car-mp4", "uploadId": uid}).json()["analysisId"]
    result = wait_result(client, aid)
    if has_audio:
        assert result["status"] == "COMPLETED", result
        assert result["result"]["features"]["dominantFrequencyHz"] == pytest.approx(440, abs=5)
    else:
        assert result["status"] == "FAILED"
        assert result["errorCode"] == "AUDIO_DECODE_FAILED"


def test_auth_and_size_limit(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path, storage_mode="local", report_mode="local", api_key="test-key", max_upload_bytes=1024)
    with TestClient(create_app(settings)) as c:
        body = {"filename": "x.wav", "contentType": "audio/wav"}
        assert c.post("/uploads", json=body).status_code == 401
        c.headers["X-API-Key"] = "test-key"
        target = c.post("/uploads", json=body).json()["upload"]["url"]
        assert c.put(target, content=b"x" * 1025, headers={"Content-Type": "audio/wav"}).status_code == 413
        assert not list(tmp_path.rglob("*.part"))
