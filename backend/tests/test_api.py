import io
import subprocess
import time
from uuid import uuid4

import numpy as np
import imageio_ffmpeg
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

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


def upload(client, data, content_type="audio/wav"):
    response = client.post("/uploads", json={"filename": "../../sample.wav", "contentType": content_type})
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


def test_auth_and_size_limit(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path, storage_mode="local", report_mode="local", api_key="test-key", max_upload_bytes=1024)
    with TestClient(create_app(settings)) as c:
        body = {"filename": "x.wav", "contentType": "audio/wav"}
        assert c.post("/uploads", json=body).status_code == 401
        c.headers["X-API-Key"] = "test-key"
        target = c.post("/uploads", json=body).json()["upload"]["url"]
        assert c.put(target, content=b"x" * 1025, headers={"Content-Type": "audio/wav"}).status_code == 413
        assert not list(tmp_path.rglob("*.part"))
