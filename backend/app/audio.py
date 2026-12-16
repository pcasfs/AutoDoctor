import subprocess

import imageio_ffmpeg
import librosa
import numpy as np
import soundfile as sf
from scipy.signal import butter, find_peaks, sosfilt, spectrogram, welch


def extract_features(source, output, settings, *, include_high_frequency=False, target=None):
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
    if rms < 1e-5:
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
    }
    if include_high_frequency or target in {"drive_belt_system", "alternator"}:
        features["highFrequency"] = high_frequency_events(y, sr)
    if target == "starter_motor":
        features["starter"] = starter_features(y, sr)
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
