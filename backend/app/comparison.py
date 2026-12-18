"""Numerical comparisons are computed here, never inferred by the language model."""
import math

PREPROCESSING_VERSION = "ffmpeg-mono-pcm16-librosa-v1"
METRICS = ("rms", "dominantFrequencyHz", "spectralCentroidHz")


def compare_history(features, context, history, limit=3):
    references = []
    excluded = {}
    for item in history:
        result = item.get("result") or {}
        previous = result.get("features") or {}
        old_context = item.get("recordingContext") or {}
        reason = None
        if item["status"] != "COMPLETED":
            reason = "NOT_COMPLETED"
        elif result.get("preprocessingVersion") != PREPROCESSING_VERSION:
            reason = "PREPROCESSING_VERSION_MISMATCH"
        elif result.get("assessment", {}).get("modelVersion") is not None:
            reason = "MODEL_VERSION_MISMATCH"
        elif previous.get("sampleRate") != features["sampleRate"]:
            reason = "SAMPLE_RATE_MISMATCH"
        elif any(context.get(k) is None or old_context.get(k) is None for k in ("rpm", "engineWarm", "operatingState")):
            reason = "RECORDING_CONTEXT_INCOMPLETE"
        elif any(context.get(k) != old_context.get(k) for k in
                 ("location", "operatingState", "engineWarm", "rpm", "electricalLoad", "targetSystem")):
            reason = "RECORDING_CONTEXT_MISMATCH"
        elif any(not isinstance(previous.get(k), (int, float)) or not math.isfinite(previous[k]) for k in METRICS):
            reason = "FEATURES_MISSING"
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
            continue
        changes = {}
        for metric in METRICS:
            old, current = previous[metric], features[metric]
            changes[metric] = {"previous": old, "current": current, "delta": current - old,
                               "percentChange": (current - old) / abs(old) * 100 if abs(old) > 1e-12 else None}
        references.append({"analysisId": item["analysisId"], "createdAt": item["createdAt"],
                           "reportKey": result.get("reportKey"), "changes": changes,
                           "previousSummary": result.get("report", {}).get("summary", ""),
                           "evidenceType": "AUDIO_OBSERVATION_NOT_VERIFIED_REPAIR"})
        if len(references) >= limit:
            break
    return {"status": "COMPARABLE_HISTORY_FOUND" if references else "NO_COMPARABLE_HISTORY",
            "references": references, "excludedReasons": excluded,
            "selectionPolicy": "Same vehicle; earlier completed records; matching RPM, warm state, location, operating state, electrical load, target, preprocessing and sample rate; newest first",
            "limitations": ["일치하는 입력 조건만 비교했으며 마이크·거리·자동 음량 조정 차이는 통제되지 않았습니다.",
                            "과거 AI 요약은 확인된 고장·정비 사실이 아닙니다. 수치 변화만으로 고장이나 악화를 판단할 수 없습니다."]}
