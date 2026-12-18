"""The car's own baseline ("내 차 기준음"): feature storage, comparison rules and the light they drive."""
import io

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from app import report, worker
from app.audio import extract_features, spectral_profile, tonal_peaks
from app.baseline import baseline_comparison, sound_change
from app.comparison import PREPROCESSING_VERSION
from app.config import Settings
from app.main import create_app
from app.models import AnalysisRequest
from app.worker import Worker
from test_api import upload, wait_result
from test_history import cloud  # noqa: F401  (pytest fixture)

RATE = 16000
CONTEXT = {"location": "엔진룸 주변", "operatingState": "IDLE", "engineWarm": True, "rpm": 800}


def shaped_noise(seconds, seed, low, high=None, slope=0.0):
    count = int(RATE * seconds)
    spectrum = np.fft.rfft(np.random.default_rng(seed).standard_normal(count))
    frequency = np.fft.rfftfreq(count, 1 / RATE)
    if high:
        spectrum[(frequency < low) | (frequency > high)] = 0
    else:
        spectrum /= 1 + (frequency / low) ** slope
    signal = np.fft.irfft(spectrum, n=count)
    return (signal / np.sqrt(np.mean(signal ** 2))).astype("float32")


def engine(seed=0, seconds=6, gain=0.1):
    """Engine-like noise: strong low rumble that fades toward high frequencies."""
    return gain * shaped_noise(seconds, seed, 300, slope=1.2)


def squeal(seed=9, seconds=6, gain=0.05):
    return gain * shaped_noise(seconds, seed, 2500, 3500)


def whine(hz=2300, seconds=6, gain=0.02):
    return (gain * np.sin(2 * np.pi * hz * np.arange(int(RATE * seconds)) / RATE)).astype("float32")


def features(signal):
    return {"spectralProfile": spectral_profile(signal, RATE), "tonalPeaks": tonal_peaks(signal, RATE),
            "durationSeconds": len(signal) / RATE, "sampleRate": RATE, "clippingRatio": 0.0,
            "rms": float(np.sqrt(np.mean(signal ** 2)))}


def record(name, signal, created, **context):
    return {"baselineConfirmedAt": created, "analysisId": name, "createdAt": created, "status": "COMPLETED", "recordingContext": {**CONTEXT, **context},
            "result": {"features": features(signal), "preprocessingVersion": PREPROCESSING_VERSION}}


def wav(signal):
    stream = io.BytesIO()
    sf.write(stream, signal, RATE, format="WAV", subtype="PCM_16")
    return stream.getvalue()


def test_another_take_of_the_same_sound_is_similar():
    change = sound_change(features(0.3 * engine(seed=1)), features(engine(seed=0)))
    assert change["level"] == "SIMILAR" and not change["louder"] and not change["newTones"]


def test_new_noise_in_one_band_is_located_and_its_removal_reads_as_reduced():
    clean, noisy = features(engine(seed=0)), features(engine(seed=1) + squeal())
    change = sound_change(noisy, clean)
    low, high = change["louder"][0]["bandHz"]
    assert change["level"] == "CLEAR_CHANGE" and low < 3000 < high
    assert change["louder"][0]["sound"] == "높은 끼익·치익 소리"
    assert sound_change(clean, noisy)["level"] == "REDUCED"


def test_new_steady_tone_is_reported_at_its_pitch():
    change = sound_change(features(engine(seed=1) + whine(2300)), features(engine(seed=0)))
    assert change["level"] in ("POSSIBLE_CHANGE", "CLEAR_CHANGE")
    assert abs(change["newTones"][0]["frequencyHz"] - 2300) < 0.06 * 2300


def test_low_quality_copy_without_high_frequencies_is_not_a_change():
    original = engine(seed=0)
    spectrum = np.fft.rfft(original)
    spectrum[np.fft.rfftfreq(len(original), 1 / RATE) > 4000] = 0
    narrow = np.fft.irfft(spectrum, n=len(original)).astype("float32")
    assert sound_change(features(narrow), features(engine(seed=1)))["level"] == "SIMILAR"


def test_baseline_is_the_oldest_matching_recording_and_changes_must_repeat():
    current = features(engine(seed=3) + squeal(seed=4))
    first = record("first", engine(seed=0), "2026-01-01")
    assert baseline_comparison(current, CONTEXT, [])["status"] == "NO_BASELINE"

    once = baseline_comparison(current, CONTEXT, [record("second", engine(seed=1), "2026-01-02"), first])
    assert once["baseline"]["analysisId"] == "first" and once["level"] == "CLEAR_CHANGE" and not once["repeated"]
    assert report.light_reason(current, None, once) == "CHANGE_CLEAR"
    assert report.traffic_light(current, None, once) == "WATCH"

    twice = baseline_comparison(current, CONTEXT, [record("second", engine(seed=1) + squeal(seed=5), "2026-01-02"), first])
    assert twice["repeated"] and twice["conditionsConfirmed"]
    assert report.traffic_light(current, None, twice) == "SHOP"
    assert "직전 녹음에서도" in twice["summary"]


def test_shop_needs_recorded_conditions():
    history = [record("second", engine(seed=1) + squeal(seed=5), "2026-01-02", rpm=None), record("first", engine(seed=0), "2026-01-01", rpm=None)]
    result = baseline_comparison(features(engine(seed=3) + squeal(seed=4)), {**CONTEXT, "rpm": None}, history)
    assert result["repeated"] and not result["conditionsConfirmed"]
    assert report.traffic_light({"rms": 0.1}, None, result) == "WATCH"
    assert report.CONDITIONS_HINT in report.light_actions("CHANGE_CLEAR", result, {**CONTEXT, "rpm": None})


def test_a_recording_marked_as_new_baseline_replaces_the_old_one():
    current = features(engine(seed=3))
    history = [record("third", engine(seed=2), "2026-01-03"),
               record("after-repair", engine(seed=1), "2026-01-02", baselineReset=True),
               record("before-repair", engine(seed=0) + squeal(), "2026-01-01")]
    result = baseline_comparison(current, CONTEXT, history)
    assert result["baseline"]["analysisId"] == "after-repair" and result["level"] == "SIMILAR"
    assert report.traffic_light(current, None, result) == "SAME"
    assert baseline_comparison(current, {**CONTEXT, "baselineReset": True}, history) == {"status": "BASELINE_RESET"}


def test_nothing_recorded_before_a_new_baseline_is_used_again():
    before_repair = record("before-repair", engine(seed=0) + squeal(), "2026-01-01")
    cold_reset = record("after-repair-cold", engine(seed=1), "2026-01-02", baselineReset=True, engineWarm=False)
    current = features(engine(seed=3))
    assert baseline_comparison(current, CONTEXT, [cold_reset, before_repair]) == {"status": "NO_BASELINE"}
    warm_again = record("warm-again", engine(seed=2), "2026-01-03")
    result = baseline_comparison(current, CONTEXT, [warm_again, cold_reset, before_repair])
    assert result["baseline"]["analysisId"] == "warm-again" and result["level"] == "SIMILAR"
    failed_reset = {**cold_reset, "status": "FAILED"}
    assert baseline_comparison(current, CONTEXT, [failed_reset, before_repair])["baseline"]["analysisId"] == "before-repair"


@pytest.mark.parametrize("change,status", [
    ({"engineWarm": False}, "NO_BASELINE"), ({"rpm": 1200}, "NO_BASELINE"), ({"location": "실내"}, "NO_BASELINE"),
    ({"rpm": 850}, "COMPARED"), ({"engineWarm": None}, "COMPARED"), ({"operatingState": "STARTUP"}, "IDLE_ONLY"),
])
def test_only_recordings_under_the_same_conditions_are_compared(change, status):
    result = baseline_comparison(features(engine(seed=1)), {**CONTEXT, **change}, [record("first", engine(seed=0), "2026-01-01")])
    assert result["status"] == status
    if change == {"engineWarm": None}:
        assert not result["conditionsConfirmed"]


def test_unusable_recordings_are_not_compared():
    first = record("first", engine(seed=0), "2026-01-01")
    assert baseline_comparison(features(engine(seed=1, seconds=3)), CONTEXT, [first])["status"] == "RECORDING_TOO_SHORT"
    clipped = record("clipped", engine(seed=0), "2026-01-01")
    clipped["result"]["features"]["clippingRatio"] = 0.2
    assert baseline_comparison(features(engine(seed=1)), CONTEXT, [clipped])["status"] == "NO_BASELINE"
    old_version = record("old", engine(seed=0), "2026-01-01")
    del old_version["result"]["features"]["spectralProfile"]
    assert baseline_comparison(features(engine(seed=1)), CONTEXT, [old_version])["status"] == "NO_BASELINE"


@pytest.mark.parametrize("values,baseline,reason,light", [
    ({"clippingRatio": 0.2}, {"status": "COMPARED", "level": "SIMILAR"}, "CLIPPED", "RERECORD"),
    ({"rms": 0.0002}, {"status": "NO_BASELINE"}, "TOO_QUIET", "RERECORD"),
    ({}, {"status": "NO_BASELINE"}, "BASELINE_SAVED", "BASELINE"),
    ({}, {"status": "BASELINE_RESET"}, "BASELINE_SAVED", "BASELINE"),
    ({}, {"status": "RECORDING_TOO_SHORT"}, "TOO_SHORT", "RERECORD"),
    ({}, {"status": "IDLE_ONLY"}, "NO_BASIS", "RERECORD"),
    ({}, {"status": "COMPARED", "level": "SIMILAR"}, "SAME_AS_BASELINE", "SAME"),
    ({}, {"status": "COMPARED", "level": "POSSIBLE_CHANGE"}, "CHANGE_POSSIBLE", "WATCH"),
    ({}, {"status": "COMPARED", "level": "REDUCED"}, "REDUCED", "WATCH"),
])
def test_light_follows_the_baseline(values, baseline, reason, light):
    assert report.light_reason({"rms": 0.1, "clippingRatio": 0.0, **values}, None, baseline) == reason
    assert report.LIGHT_REASONS[reason][0] == light


def test_reference_assessment_still_wins_over_a_similar_baseline():
    similar = {"status": "COMPARED", "level": "SIMILAR"}
    assert report.traffic_light({"rms": 0.1}, {"status": "ABNORMAL_SUSPECTED"}, similar) == "SHOP"
    assert report.traffic_light({"rms": 0.1}, {"status": "NORMAL_SUSPECTED"}, {"status": "NO_BASELINE"}) == "WATCH"


def test_muted_microphone_with_a_constant_offset_is_silent(tmp_path):
    source = tmp_path / "muted.wav"
    sf.write(source, np.full(RATE * 3, 0.0003, dtype="float32"), RATE, subtype="PCM_16")
    with pytest.raises(ValueError, match="AUDIO_SILENT"):
        extract_features(source, tmp_path / "out.wav", Settings(_env_file=None))


def gpt_result(status):
    return {"provider": "NXTCLOUD_GPT", "status": status, "modelVersion": "test-model",
            "reason": "Test assessment.", "observedFeatures": [], "analysisLimitations": []}


def test_api_requires_confirmation_before_using_a_baseline(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, data_dir=tmp_path, storage_mode="local", report_mode="local", api_key="")
    verdicts = iter(("ABNORMAL_SUSPECTED", "NORMAL_SUSPECTED", "INSUFFICIENT_DATA",
                     "NORMAL_SUSPECTED", "INSUFFICIENT_DATA", "ABNORMAL_SUSPECTED"))
    monkeypatch.setattr(worker, "summarize_assessment", lambda *args: gpt_result(next(verdicts)))
    with TestClient(create_app(settings)) as client:
        def analyze(signal, **context):
            body = {"vehicleId": "my-car", "uploadId": upload(client, wav(signal)),
                    "recordingContext": {**CONTEXT, "targetSystem": "ignition_idle", **context}}
            return wait_result(client, client.post("/analyses", json=body).json()["analysisId"])

        def confirm(analysis):
            return client.post(f"/analyses/{analysis['analysisId']}/baseline", json={})

        abnormal = analyze(engine(seed=3) + squeal())
        assert abnormal["result"]["comparison"]["baseline"]["status"] == "REGISTRATION_HELD"
        assert confirm(abnormal).status_code == 409

        unconfirmed = analyze(engine(seed=0))
        assert unconfirmed["result"]["comparison"]["baseline"]["status"] == "CONFIRMATION_REQUIRED"
        assert not unconfirmed["baselineConfirmedAt"]

        uncertain = analyze(engine(seed=1))
        assert uncertain["result"]["comparison"]["baseline"]["status"] == "REGISTRATION_HELD"
        assert confirm(uncertain).status_code == 409

        normal = analyze(engine(seed=2))
        saved = confirm(normal)
        assert saved.status_code == 200
        assert confirm(normal).json()["baselineConfirmedAt"] == saved.json()["baselineConfirmedAt"]

        changed = analyze(engine(seed=4) + squeal(seed=3))
        baseline = changed["result"]["comparison"]["baseline"]
        assert baseline["baseline"]["analysisId"] == normal["analysisId"]
        assert baseline["level"] == "CLEAR_CHANGE" and len(baseline["curve"]["changeDb"]) == 48

        reset = analyze(engine(seed=5) + squeal(), baselineReset=True)
        assert reset["result"]["comparison"]["baseline"]["status"] == "REGISTRATION_HELD"
        assert confirm(reset).status_code == 409


def test_cloud_history_keeps_what_the_comparison_needs(cloud, monkeypatch):  # noqa: F811
    from lambda_handler import handler

    settings, db, storage = cloud
    monkeypatch.setattr(worker, "summarize_assessment", lambda *args: gpt_result("NORMAL_SUSPECTED"))
    monkeypatch.setattr("lambda_handler.cloud_services", lambda: (db, storage, settings))

    def analyze(seed):
        item = db.create_upload("audio/wav")
        storage.s3.put_object(Bucket=settings.s3_bucket, Key=item["object_key"], Body=wav(engine(seed=seed)), ContentType="audio/wav")
        storage.check(item)
        aid = db.enqueue(AnalysisRequest(vehicleId="cloud-car", uploadId=item["id"],
                         recordingContext={**CONTEXT, "targetSystem": "ignition_idle"}))
        Worker(db, storage, settings).process(db.claim())
        return db.analysis(aid)

    initial = analyze(0)
    assert initial["result"]["comparison"]["baseline"]["status"] == "CONFIRMATION_REQUIRED"
    event = {"version": "2.0", "routeKey": "POST /analyses/{analysisId}/baseline",
             "pathParameters": {"analysisId": initial["analysisId"]}}
    assert handler(event, None)["statusCode"] == 200
    assert db.analysis(initial["analysisId"])["baselineConfirmedAt"]
    later = analyze(1)["result"]
    assert later["comparison"]["baseline"]["status"] == "COMPARED"
    assert later["report"]["trafficLight"] == "SAME"


def test_a_recording_whose_situation_was_inferred_from_the_sound_is_compared_like_an_idle_one():
    unsure = {**CONTEXT, "operatingState": None}
    first = record("first", engine(seed=0), "2026-01-01")
    current = features(engine(seed=1))
    assert baseline_comparison(current, unsure, [first]) == {"status": "SITUATION_UNKNOWN"}
    assert report.light_reason({"rms": 0.1}, None, {"status": "SITUATION_UNKNOWN"}) == "SITUATION_UNKNOWN"
    assert baseline_comparison({**current, "inferredOperatingState": "STARTUP"}, unsure, [first]) == {"status": "IDLE_ONLY"}
    assert baseline_comparison({**current, "inferredOperatingState": "IDLE"}, unsure, [first])["level"] == "SIMILAR"
    inferred = record("inferred", engine(seed=0), "2026-01-01", operatingState=None)
    assert baseline_comparison(current, CONTEXT, [inferred]) == {"status": "NO_BASELINE"}
    inferred["result"]["features"]["inferredOperatingState"] = "IDLE"
    assert baseline_comparison(current, CONTEXT, [inferred])["baseline"]["analysisId"] == "inferred"
