import subprocess

import imageio_ffmpeg
import librosa
import numpy as np
import soundfile as sf
from scipy.ndimage import median_filter
from scipy.signal import butter, find_peaks, sosfilt, spectrogram, welch


def extract_features(source, output, settings, *, include_high_frequency=False, target=None, infer_situation=False):
    # Bound decoding to max duration + 1 second; reject long input rather than silently truncate.
    try:
        subprocess.run([
            imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-hide_banner", "-loglevel", "error",
            "-protocol_whitelist", "file,pipe", "-format_whitelist", "mov,wav,mp3,matroska,webm,ogg,flac",
            "-i", str(source), "-map", "0:a:0", "-vn",
            "-t", str(settings.max_duration_seconds + 1), "-ac", "1", "-ar", str(settings.sample_rate),
            "-c:a", "pcm_s16le", "-y", str(output),
        ], check=True, capture_output=True, timeout=45)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ValueError("AUDIO_DECODE_FAILED") from exc
    y, sr = sf.read(output, dtype="float32")
    duration = len(y) / sr
    if duration < 1:
        raise ValueError("AUDIO_TOO_SHORT")
    if duration > settings.max_duration_seconds:
        raise ValueError("AUDIO_TOO_LONG")
    if not np.isfinite(y).all():
        raise ValueError("INVALID_AUDIO")
    rms = float(np.sqrt(np.mean(y ** 2)))
    # A muted or disconnected microphone still leaves a small constant offset, so judge silence without it.
    if float(np.std(y)) < SILENCE_RMS:
        raise ValueError("AUDIO_SILENT")
    frequencies, power = welch(y, fs=sr, nperseg=min(4096, len(y)))
    mfcc = librosa.feature.mfcc(y=y, sr=sr, n_mfcc=20)
    clipping = float(np.mean(np.abs(y) >= 0.999))
    features = {
        "durationSeconds": round(duration, 3), "sampleRate": sr,
        "rms": rms, "peakAmplitude": float(np.max(np.abs(y))),
        "dominantFrequencyHz": float(frequencies[np.argmax(power)]),
        "spectralCentroidHz": float(np.mean(librosa.feature.spectral_centroid(y=y, sr=sr))),
        "zeroCrossingRate": float(np.mean(librosa.feature.zero_crossing_rate(y))),
        "mfccMean": np.mean(mfcc, axis=1).tolist(),
        "mfccStd": np.std(mfcc, axis=1).tolist(), "clippingRatio": clipping,
        "spectralProfile": spectral_profile(y, sr), "tonalPeaks": tonal_peaks(y, sr),
    }
    starter = starter_features(y, sr) if infer_situation or target == "starter_motor" else None
    high_frequency = None
    if infer_situation:
        inference = infer_recording_situation(y, sr, starter, clipping)
        if inference["operatingState"] == "STARTUP":
            target = "starter_motor"
        elif inference["operatingState"] == "IDLE":
            high_frequency = high_frequency_events(y, sr)
            if any(event["durationSeconds"] >= 0.5 for event in high_frequency["events"]):
                target = "drive_belt_system"
                inference["reason"] += " 이어지는 높은 소리가 있어 겉벨트 참고음과 비교해요."
            else:
                inference["reason"] += " 비교할 계통을 고를 단서가 부족해요."
        inference["targetSystem"] = target
        features["situationInference"] = inference
    if high_frequency is not None or include_high_frequency or target in {"drive_belt_system", "alternator"}:
        features["highFrequency"] = high_frequency if high_frequency is not None else high_frequency_events(y, sr)
    if target == "starter_motor":
        features["starter"] = starter
    elif target == "timing_chain":
        features["impacts"] = impact_features(y, sr)
    elif target == "ignition_idle":
        low_band = sosfilt(butter(4, [40, 500], fs=sr, btype="bandpass", output="sos"), y)
        envelope = rms_envelope(low_band, sr)
        features["idlePulses"] = pulse_metrics(envelope)
    elif target == "alternator":
        edges = (0, 500, 1500, 3500, sr / 2)
        bands = []
        total = float(power.sum())
        for lower, upper in zip(edges, edges[1:]):
            in_band = (frequencies >= lower) & ((frequencies < upper) if upper < edges[-1] else (frequencies <= upper))
            ratio = float(power[in_band].sum()) / total if total else 0.0
            bands.append({"bandHz": [lower, upper], "powerRatio": round(ratio, 5)})
        features["spectrum"] = {"bands": bands}
    return features


SILENCE_RMS = 1e-4  # about -80 dBFS: nothing but the recorder's own noise
PROFILE_BANDS = 48
PROFILE_RANGE_HZ = (50.0, 8000.0)


def spectral_profile(y, sample_rate):
    """Sound level in each frequency band, kept with every analysis.

    A later recording of the same car is compared with this profile band by band
    (see baseline.py), so it stores the typical level and the level of the loudest moments.
    """
    low, high = PROFILE_RANGE_HZ[0], min(PROFILE_RANGE_HZ[1], sample_rate / 2)
    mel = librosa.feature.melspectrogram(y=y, sr=sample_rate, n_fft=1024, hop_length=512,
                                         n_mels=PROFILE_BANDS, fmin=low, fmax=high, power=2.0)

    def decibels(power):
        return np.round(10 * np.log10(np.maximum(power, 1e-12)), 2).tolist()

    return {"bands": PROFILE_BANDS, "rangeHz": [low, high],
            "meanDb": decibels(mel.mean(axis=1)), "p95Db": decibels(np.percentile(mel, 95, axis=1))}


TONE_RANGE_HZ = (300.0, 7500.0)  # below this, engine firing harmonics move with RPM
TONE_WINDOW_HZ = 300.0
TONE_MIN_DB = 4.0
TONE_LIMIT = 40


def tonal_peaks(y, sample_rate):
    """Steady tones (a whine or whistle) that stand out from the surrounding spectrum, strongest first.

    A band profile hides a narrow tone inside the band's total level, so tones are kept separately.
    """
    frequencies, power = welch(y, fs=sample_rate, nperseg=min(2048, len(y)))
    level = 10 * np.log10(np.maximum(power, 1e-14))
    width = int(TONE_WINDOW_HZ / (frequencies[1] - frequencies[0])) | 1
    prominence = level - median_filter(level, size=width, mode="nearest")
    peaks, _ = find_peaks(prominence, height=TONE_MIN_DB)
    high = min(TONE_RANGE_HZ[1], sample_rate / 2)
    peaks = sorted((i for i in peaks if TONE_RANGE_HZ[0] <= frequencies[i] <= high), key=lambda i: -prominence[i])
    return [{"frequencyHz": round(float(frequencies[i]), 1), "prominenceDb": round(float(prominence[i]), 1)}
            for i in peaks[:TONE_LIMIT]]


def high_frequency_events(y, sample_rate):
    # Candidate acoustic events for comparison, not a vehicle-specific fault rule.
    window = round(sample_rate * 0.032)
    hop = window // 2
    band_min = 1500
    band_max = min(6000, sample_rate // 2)
    min_ratio = 0.25
    min_frames = 3
    max_events = 20
    frequencies, _, power = spectrogram(y, fs=sample_rate, window="hann", nperseg=window,
                                        noverlap=window - hop, scaling="spectrum")
    in_band = (frequencies >= band_min) & (frequencies <= band_max)
    band_power = power[in_band]
    total = power.sum(axis=0)
    high = band_power.sum(axis=0)
    # Ignore quiet frames below 1% of the recording's 90th-percentile frame energy.
    active = (high >= total * min_ratio) & (total > np.percentile(total, 90) * 0.01)
    boundaries = np.flatnonzero(np.diff(active, prepend=False, append=False)).reshape(-1, 2)
    events = []
    count = 0
    for first, stop in boundaries:
        if stop - first < min_frames:
            continue
        count += 1
        if len(events) >= max_events:
            continue
        start = first * hop / sample_rate
        end = ((stop - 1) * hop + window) / sample_rate
        peak_bin = band_power[:, first:stop].sum(axis=1).argmax()
        events.append({
            "startSeconds": round(start, 3),
            "durationSeconds": round(end - start, 3),
            "peakFrequencyHz": round(float(frequencies[in_band][peak_bin]), 1),
        })
    return {"bandHz": [band_min, band_max], "eventCount": count, "events": events}


ENVELOPE_STEP = 0.01


def rms_envelope(y, sample_rate):
    hop = round(sample_rate * ENVELOPE_STEP)
    window = hop * 2
    sums = np.insert(np.cumsum(np.square(y, dtype=np.float64)), 0, 0)
    energy = (sums[window::hop] - sums[:-window:hop]) / window
    return np.sqrt(np.maximum(energy, 0))


def pulse_metrics(envelope):
    low, high = np.percentile(envelope, [10, 90])
    peaks, _ = find_peaks(envelope, prominence=max((high - low) * 0.3, 1e-5), distance=4)
    intervals = np.diff(peaks) * ENVELOPE_STEP
    amplitudes = envelope[peaks]
    return {
        "pulseCount": len(peaks),
        "medianIntervalSeconds": round(float(np.median(intervals)), 3) if len(intervals) else None,
        "intervalVariation": round(float(np.std(intervals) / np.mean(intervals)), 4) if len(intervals) >= 2 else None,
        "amplitudeVariation": round(float(np.std(amplitudes) / np.mean(amplitudes)), 4) if len(amplitudes) >= 3 else None,
    }


def starter_features(y, sample_rate):
    envelope = rms_envelope(y, sample_rate)
    noise, typical_peak = np.percentile(envelope, [10, 95])
    active_level = max(noise * 2, typical_peak * 0.15, 1e-5)
    # A fitted excerpt can begin during the event. In that case onset is an estimate within the clip.
    if active_level >= typical_peak:
        active_level = typical_peak * 0.5
    active = np.flatnonzero(envelope >= active_level)
    start = int(active[0]) if len(active) else None
    transition = None
    segment = envelope
    if start is not None:
        segment = envelope[start:active[-1] + 1]
        for frame in range(start + 25, int(active[-1]) - 30):
            before = np.median(envelope[frame - 20:frame])
            after = envelope[frame:frame + 30]
            ratio = np.median(after) / max(before, 1e-8)
            if np.mean(after >= active_level) >= 0.9 and (ratio >= 1.8 or ratio <= 0.55):
                transition = frame
                segment = envelope[start:frame]
                break
    return {
        "onsetSeconds": round(start * ENVELOPE_STEP, 3) if start is not None else None,
        "transitionCandidateSeconds": round(transition * ENVELOPE_STEP, 3) if transition is not None else None,
        "preTransitionDurationSeconds": round((transition - start) * ENVELOPE_STEP, 3) if transition is not None else None,
        **pulse_metrics(segment),
    }


def infer_recording_situation(y, sample_rate, starter, clipping):
    # Initial acoustic rules for routing a comparison. Ambiguous recordings stay unclassified.
    window = sample_rate // 2
    if len(y) < 6 * window or clipping > 0.01:
        return {"operatingState": None, "reason": "녹음이 짧거나 소리가 찌그러져 시동과 공회전을 구분하기 어려워요."}

    windows = y[:len(y) // window * window].reshape(-1, window)
    frequency, power = welch(windows, fs=sample_rate, nperseg=window, axis=-1)
    low = (frequency >= 20) & (frequency <= 350)
    tones = frequency[low][power[:, low].argmax(axis=1)]
    low_power = power[:, low].sum(axis=1)
    total_power = np.maximum(power.sum(axis=1), 1e-12)
    levels = np.sqrt(np.mean(windows**2, axis=1))
    harmonics = np.abs(frequency[None, :] - 2 * tones[:, None]) <= 6
    harmonic_present = (power * harmonics).sum(axis=1) >= low_power * 0.025
    # Ignore the first second or so when checking for a steady engine sound after startup.
    tail = slice(2, None)
    steady_tone = float(np.median(tones[tail]))
    nearby_tone = np.abs(tones - steady_tone) <= max(10, steady_tone * 0.18)
    engine_windows = (low_power / total_power >= 0.15) & nearby_tone
    tail_level = float(np.median(levels[tail]))
    sustained_tail = (engine_windows[tail].mean() >= 0.75 and (engine_windows & harmonic_present)[tail].mean() >= 0.5
                      and tail_level > 1e-4)
    onset = starter["onsetSeconds"]
    transition = starter["transitionCandidateSeconds"]
    early_level = float(np.median(levels[:2]))
    early_transition = transition is not None and 0.4 <= transition <= 1.5
    early_change = (early_level >= 1.8 * tail_level or early_level <= 0.5 * tail_level
                    or abs(float(np.median(tones[:2])) - steady_tone) > max(16, steady_tone * 0.25)
                    or early_transition)
    if sustained_tail and onset is not None and onset <= 0.6 and starter["pulseCount"] >= 3 and early_change:
        return {"operatingState": "STARTUP", "reason": "초반에 짧은 반복음이 나타난 뒤 일정한 엔진음으로 바뀌는 패턴을 찾았어요."}

    quiet, loud = np.percentile(levels, [10, 90])
    if (engine_windows.mean() >= 0.8 and engine_windows[:2].all() and (engine_windows & harmonic_present).mean() >= 0.5
            and not early_transition
            and quiet > 1e-4 and loud <= 2 * quiet):
        return {"operatingState": "IDLE", "reason": "시동 전환 없이 비슷한 높이의 엔진음이 처음부터 일정하게 이어졌어요."}
    return {"operatingState": None, "reason": "시동 전환이나 일정한 공회전 소리가 충분히 뚜렷하지 않아요."}


def impact_features(y, sample_rate):
    envelope = rms_envelope(y, sample_rate)
    db = 20 * np.log10(np.maximum(envelope, 1e-6))
    attacks = np.diff(db, prepend=db[0])
    peaks, _ = find_peaks(attacks, height=6, prominence=5, distance=8)
    intervals = np.diff(peaks) * ENVELOPE_STEP
    return {
        "eventCount": len(peaks),
        "eventTimesSeconds": [round(float(frame * ENVELOPE_STEP), 3) for frame in peaks[:20]],
        "medianIntervalSeconds": round(float(np.median(intervals)), 3) if len(intervals) else None,
    }
