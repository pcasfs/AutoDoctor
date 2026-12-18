"""Compares a recording with the same car's own baseline recording ("내 차 기준음").

Everything here is arithmetic on what audio.py stores with each analysis: the level in each
frequency band and the steady tones. No language model takes part, so the result is repeatable
and can drive the traffic light.

The thresholds come from tests on public recordings of real cars (scripts/evaluate_baseline.py):
two recordings of the same idling engine never differed by more than 5.3 dB, which is below POSSIBLE_DB,
and CLEAR_DB sits well above that. No pair recorded on different days was available, so one clear
change only asks for a second recording; the light turns red when the next recording shows it too.
"""
import librosa
import numpy as np

from .comparison import PREPROCESSING_VERSION

MIN_SECONDS = 5.0        # shorter recordings vary too much from one take to the next
POSSIBLE_DB = 6.0        # a band grew this much: worth a second recording
CLEAR_DB = 9.0           # a band grew this much: unusual for the same car under the same conditions
TONE_POSSIBLE_DB = 10.0  # the same two steps for a new steady tone
TONE_CLEAR_DB = 13.0
TONE_TOLERANCE = 0.06    # a tone may move this far in pitch with idle speed and still be the same tone
ACTIVE_RANGE_DB = 60.0   # bands this far below the loudest band hold no usable sound (e.g. cut by MP3/AAC)
TOP_BANDS = 4
SMOOTH_BANDS = 3
MAX_CLIPPING = 0.01
RPM_TOLERANCE = 0.15
RANK = {"SIMILAR": 0, "REDUCED": 0, "POSSIBLE_CHANGE": 1, "CLEAR_CHANGE": 2}

SOUND_WORDS = ((150, "아주 낮게 웅웅·둥둥거리는 소리"), (500, "낮게 웅~ 하는 소리"),
               (1500, "중간 높이의 윙·드르륵 소리"), (4000, "높은 끼익·치익 소리"),
               (float("inf"), "아주 높은 쉬익·삐 소리"))


def _hz(value):
    return f"{value / 1000:.1f}kHz" if value >= 1000 else f"{round(value / 10) * 10:d}Hz"


def _sound(low, high):
    middle = (low * high) ** 0.5
    return next(words for limit, words in SOUND_WORDS if middle < limit)


def _loudness(db):
    """How much louder a rise of this many dB sounds: about twice as loud per 10 dB."""
    return f"체감상 약 {2 ** (db / 10):.1f}배".replace(".0배", "배")


def _same_shape(a, b):
    return (isinstance(a, dict) and isinstance(b, dict) and a.get("bands") == b.get("bands")
            and a.get("rangeHz") == b.get("rangeHz")
            and all(len(p.get(k) or []) == a["bands"] for p in (a, b) for k in ("meanDb", "p95Db")))


def _residual(current, baseline, log_centers, active):
    """Level change per band in dB, after removing overall loudness and tilt, lightly smoothed.

    Loudness and tilt depend on phone distance and direction, so they say little about the car.
    """
    delta = np.asarray(current, float) - np.asarray(baseline, float)
    delta = np.where(active, delta - delta[active].mean(), 0.0)
    design = np.vstack([np.ones_like(log_centers), log_centers]).T
    fit = np.linalg.lstsq(design[active], delta[active], rcond=None)[0]
    delta = np.where(active, delta - design @ fit, 0.0)
    return np.convolve(delta, np.ones(SMOOTH_BANDS) / SMOOTH_BANDS, mode="same")


def _top(curve):
    return float(np.sort(curve)[-TOP_BANDS:].mean())


def _regions(curve, steady, bounds, limit):
    """Up to `limit` separate frequency regions where the curve rises most."""
    curve = curve.copy()
    found = []
    while len(found) < limit:
        peak = int(curve.argmax())
        height = float(curve[peak])
        if height < POSSIBLE_DB / 2 or (found and height < POSSIBLE_DB):
            break
        first = last = peak
        while first > 0 and curve[first - 1] >= height / 2:
            first -= 1
        while last < len(curve) - 1 and curve[last + 1] >= height / 2:
            last += 1
        low, high = float(bounds[first]), float(bounds[last + 1])
        found.append({"bandHz": [round(low), round(high)], "changeDb": round(height, 1),
                      # Loud moments grew far more than the average level: the sound comes and goes.
                      "pattern": "INTERMITTENT" if height - float(steady[first:last + 1].max()) >= 3 else "STEADY",
                      "sound": _sound(low, high)})
        curve[max(first - 1, 0):last + 2] = -np.inf
    return found


def new_tones(current, baseline):
    """Tones that stand out far more than anything near the same pitch in the baseline."""
    found = []
    for tone in current or []:
        pitch = tone["frequencyHz"]
        near = [old["prominenceDb"] for old in baseline or [] if abs(old["frequencyHz"] - pitch) <= TONE_TOLERANCE * pitch]
        rise = tone["prominenceDb"] - max(near, default=0.0)
        if rise >= TONE_POSSIBLE_DB:
            found.append({"frequencyHz": round(pitch), "riseDb": round(rise, 1), "sound": _sound(pitch, pitch)})
    return sorted(found, key=lambda tone: -tone["riseDb"])[:2]


def sound_change(current, baseline):
    """How two recordings' stored features differ: the biggest rise and fall, where they are, and new tones."""
    profile, old = current["spectralProfile"], baseline["spectralProfile"]
    edges = librosa.mel_frequencies(n_mels=profile["bands"] + 2, fmin=profile["rangeHz"][0], fmax=profile["rangeHz"][1])
    centers = edges[1:-1]
    bounds = np.sqrt(edges[:-1] * edges[1:])  # band i covers bounds[i]..bounds[i + 1]
    log_centers = np.log2(centers / 1000)
    cur_mean, base_mean = np.asarray(profile["meanDb"], float), np.asarray(old["meanDb"], float)
    empty = (cur_mean <= cur_mean.max() - ACTIVE_RANGE_DB) | (base_mean <= base_mean.max() - ACTIVE_RANGE_DB)
    # A codec's cut-off is not sharp, so the few bands beside an empty one are not compared either.
    active = ~np.convolve(empty, np.ones(7), mode="same").astype(bool)
    if active.sum() < TOP_BANDS * 3:
        return None
    mean = _residual(cur_mean, base_mean, log_centers, active)
    peak = _residual(profile["p95Db"], old["p95Db"], log_centers, active)
    louder, quieter = max(_top(mean), _top(peak)), max(_top(-mean), _top(-peak))
    # Heavy compression that removes whole bands also leaves tone-like artefacts, so tones are not compared then.
    tones = ([] if empty.any() or "tonalPeaks" not in baseline
             else new_tones(current.get("tonalPeaks"), baseline["tonalPeaks"]))
    if louder >= CLEAR_DB or (tones and tones[0]["riseDb"] >= TONE_CLEAR_DB):
        level = "CLEAR_CHANGE"
    elif louder >= POSSIBLE_DB or tones:
        level = "POSSIBLE_CHANGE"
    elif quieter >= CLEAR_DB:
        level = "REDUCED"
    else:
        level = "SIMILAR"
    return {"level": level, "scoreDb": round(louder, 1), "reducedDb": round(quieter, 1),
            "louder": _regions(np.maximum(mean, peak), mean, bounds, 2) if louder >= POSSIBLE_DB else [],
            "quieter": _regions(np.maximum(-mean, -peak), -mean, bounds, 1) if quieter >= POSSIBLE_DB else [],
            "newTones": tones,
            "curve": {"centersHz": [round(float(c)) for c in centers],
                      "changeDb": [round(float(v), 1) for v in np.where(np.abs(mean) >= np.abs(peak), mean, peak)]}}


def _conditions(context, old):
    """None when the recordings were made under different conditions, else whether both recorded them fully."""
    if context.get("operatingState") != old.get("operatingState") or context.get("location") != old.get("location"):
        return None
    for key in ("engineWarm", "electricalLoad"):
        a, b = context.get(key), old.get(key)
        if a is not None and b is not None and a != b:
            return None
    a, b = context.get("rpm"), old.get("rpm")
    if a is not None and b is not None and abs(a - b) > max(100, RPM_TOLERANCE * max(a, b)):
        return None
    return all(side.get(key) is not None for side in (context, old) for key in ("engineWarm", "rpm"))


def recording_state(context, features):
    """The driver's answer, or what the recording itself suggested when they chose "not sure"."""
    return context.get("operatingState") or features.get("inferredOperatingState")


def usable(features):
    """Whether a recording is good enough to be a baseline or to be compared with one."""
    return (isinstance(features.get("spectralProfile"), dict)
            and features.get("durationSeconds", MIN_SECONDS) >= MIN_SECONDS
            and features.get("clippingRatio", 0) <= MAX_CLIPPING)


def _overlaps(change, previous):
    """Whether two changes against the same baseline are about the same sound."""
    for region in change["louder"]:
        low, high = region["bandHz"]
        if any(other["bandHz"][0] < high and other["bandHz"][1] > low for other in previous["louder"]):
            return True
    return any(abs(tone["frequencyHz"] - other["frequencyHz"]) <= TONE_TOLERANCE * tone["frequencyHz"]
               for tone in change["newTones"] for other in previous["newTones"])


def _describe(change, repeated):
    level = change["level"]
    if level == "SIMILAR":
        return "기준음과 비교했을 때 눈에 띄게 커진 소리 대역이나 새로 생긴 음이 없어요."
    if level == "REDUCED":
        region = change["quieter"][0]
        return (f"기준음에 있던 {_hz(region['bandHz'][0])}~{_hz(region['bandHz'][1])} 대역({region['sound']})의 소리가 "
                f"약 {region['changeDb']:.0f}dB({_loudness(region['changeDb'])}) 줄었어요.")
    parts = []
    if change["louder"]:
        region = change["louder"][0]
        how = "간헐적으로 " if region["pattern"] == "INTERMITTENT" else ""
        parts.append(f"기준음보다 {_hz(region['bandHz'][0])}~{_hz(region['bandHz'][1])} 대역({region['sound']})의 소리가 "
                     f"{how}약 {region['changeDb']:.0f}dB({_loudness(region['changeDb'])}) 커졌어요.")
    if change["newTones"]:
        tone = change["newTones"][0]
        parts.append(f"기준음에 없던 일정한 높이의 음이 {_hz(tone['frequencyHz'])} 부근({tone['sound']})에서 "
                     f"주변 소리보다 약 {tone['riseDb']:.0f}dB 두드러져요.")
    if level == "POSSIBLE_CHANGE":
        parts.append("녹음 위치 차이로도 생길 수 있는 크기예요.")
    elif repeated:
        parts.append("직전 녹음에서도 같은 변화가 있었어요.")
    return " ".join(parts)


def baseline_comparison(features, context, history, baselines=None):
    """Compare this recording with the car's baseline.

    The baseline is the earliest confirmed recording under the same conditions since
    the most recent confirmed reset, if there is one.
    `history` is newest first.
    """
    context = {**context, "operatingState": recording_state(context, features)}
    if context["operatingState"] != "IDLE":
        # Unknown means the driver chose "not sure" and the sound did not settle it either.
        return {"status": "IDLE_ONLY" if context["operatingState"] else "SITUATION_UNKNOWN"}
    if not isinstance(features.get("spectralProfile"), dict):
        return {"status": "UNAVAILABLE"}
    if features["durationSeconds"] < MIN_SECONDS:
        return {"status": "RECORDING_TOO_SHORT", "minSeconds": MIN_SECONDS}
    if features.get("clippingRatio", 0) > MAX_CLIPPING:
        return {"status": "RECORDING_CLIPPED"}
    if context.get("baselineReset"):
        return {"status": "BASELINE_RESET"}
    candidates = []
    confirmed_history = baselines if baselines is not None else [item for item in history if item.get("baselineConfirmedAt")]
    for item in confirmed_history:
        result = item.get("result") or {}
        old = result.get("features") or {}
        old_context = item.get("recordingContext") or {}
        old_context = {**old_context, "operatingState": recording_state(old_context, old)}
        if item.get("status") != "COMPLETED":
            continue
        comparable = (result.get("preprocessingVersion") == PREPROCESSING_VERSION and old.get("sampleRate") == features["sampleRate"]
                      and usable(old) and _same_shape(features["spectralProfile"], old["spectralProfile"]))
        confirmed = _conditions(context, old_context) if comparable else None
        if confirmed is not None:
            candidates.append((item, old, confirmed))
        if old_context.get("baselineReset") and old_context.get("operatingState") == "IDLE":
            break  # the driver started over here (e.g. after a repair): nothing recorded earlier counts, whatever its conditions
    if not candidates:
        return {"status": "NO_BASELINE"}
    item, base, confirmed = candidates[-1]
    change = sound_change(features, base)
    if change is None:
        return {"status": "UNAVAILABLE"}
    comparable_history = []
    for prior in history:
        if prior["createdAt"] <= item["createdAt"] or prior.get("status") != "COMPLETED":
            continue
        result = prior.get("result") or {}
        old = result.get("features") or {}
        old_context = prior.get("recordingContext") or {}
        old_context = {**old_context, "operatingState": recording_state(old_context, old)}
        if (result.get("preprocessingVersion") == PREPROCESSING_VERSION
                and old.get("sampleRate") == features["sampleRate"] and usable(old)
                and _same_shape(features["spectralProfile"], old["spectralProfile"])
                and _conditions(context, old_context) is not None):
            comparable_history.append(old)
    repeated = False
    if change["level"] == "CLEAR_CHANGE" and comparable_history:
        previous = sound_change(comparable_history[0], base)
        repeated = bool(previous and previous["level"] == "CLEAR_CHANGE" and _overlaps(change, previous))
    return {"status": "COMPARED", **change, "repeated": repeated, "conditionsConfirmed": confirmed,
            "baseline": {"analysisId": item["analysisId"], "createdAt": item["createdAt"]},
            "recordingsSinceBaseline": len(comparable_history) + 1,
            "thresholdsDb": {"possible": POSSIBLE_DB, "clear": CLEAR_DB},
            "summary": _describe(change, repeated)}
