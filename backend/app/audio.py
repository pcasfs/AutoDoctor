import subprocess

import imageio_ffmpeg
import librosa
import numpy as np
import soundfile as sf
from scipy.signal import welch


def extract_features(source, output, settings):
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
    return features
