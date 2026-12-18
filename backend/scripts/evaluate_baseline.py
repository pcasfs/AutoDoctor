"""Measure the baseline comparison on recordings: how often it raises a false alarm, how often it notices a fault sound.

    python -m scripts.evaluate_baseline --normal "recordings/healthy_*.wav" --fault belt="recordings/belt_*.wav"

Each healthy recording of at least ten seconds is cut in half. The first half is the baseline. Compared with it:
  - the second half as it is                          (same car, same session: every result should be SIMILAR)
  - the second half as if recorded on another day     (other level, tilt, resonances and noise: should stay SIMILAR)
  - that copy with a fault recording mixed in         (12, 6 and 0 dB below the engine: should be noticed)
"""

import argparse
import glob
from collections import Counter

import librosa
import numpy as np

from app.audio import spectral_profile, tonal_peaks
from app.baseline import CLEAR_DB, MIN_SECONDS, POSSIBLE_DB, sound_change

RATE = 16000
LEVELS = ("SIMILAR", "POSSIBLE_CHANGE", "CLEAR_CHANGE", "REDUCED")


def profile(signal):
    signal = signal.astype("float32")
    return {"spectralProfile": spectral_profile(signal, RATE), "tonalPeaks": tonal_peaks(signal, RATE)}


def loudness(signal):
    return float(np.sqrt(np.mean(signal ** 2)))


def another_day(signal, rng):
    """The phone put back roughly in place: up to 6 dB level, 1 dB/octave tilt, two 3 dB resonances, noise 30 dB down."""
    octave = np.log2(np.maximum(np.fft.rfftfreq(len(signal), 1 / RATE), 50) / 1000)
    gain = rng.uniform(-1, 1) * octave
    for _ in range(2):
        gain += rng.uniform(-3, 3) * np.exp(-0.5 * ((octave - rng.uniform(-3.5, 2.5)) / 0.75) ** 2)
    out = np.fft.irfft(np.fft.rfft(signal) * 10 ** (gain / 20), n=len(signal)) * 10 ** (rng.uniform(-6, 6) / 20)
    out += rng.standard_normal(len(signal)) * loudness(out) * 10 ** (-30 / 20)
    return np.clip(out, -1, 1)


def mix(engine, fault, decibels):
    fault = np.tile(fault, int(np.ceil(len(engine) / len(fault))))[:len(engine)]
    return np.clip(engine + fault * loudness(engine) / max(loudness(fault), 1e-9) * 10 ** (decibels / 20), -1, 1)


def load(pattern):
    return [librosa.load(path, sr=RATE, mono=True)[0] for path in sorted(glob.glob(pattern))]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--normal", required=True, help="glob of healthy idle recordings")
    parser.add_argument("--fault", action="append", default=[], metavar="NAME=GLOB", help="fault recordings to mix in; repeatable")
    parser.add_argument("--repeats", type=int, default=3, help="simulated other-day copies per recording")
    parser.add_argument("--seed", type=int, default=2026)
    args = parser.parse_args()
    rng = np.random.default_rng(args.seed)
    normal = [signal for signal in load(args.normal) if len(signal) >= 2 * MIN_SECONDS * RATE]
    faults = {name: load(pattern) for name, pattern in (item.split("=", 1) for item in args.fault)}
    if not normal or not all(faults.values()):
        parser.error("no healthy recording of ten seconds or more, or a fault pattern matched no file")

    results = {}
    for signal in normal:
        half = len(signal) // 2
        baseline, second = profile(signal[:half]), signal[half:]
        results.setdefault("same session", []).append(sound_change(profile(second), baseline))
        for _ in range(args.repeats):
            other = another_day(second, rng)
            results.setdefault("other day (simulated)", []).append(sound_change(profile(other), baseline))
            for name, recordings in faults.items():
                for decibels in (-12, -6, 0):
                    mixed = mix(other, recordings[rng.integers(len(recordings))], decibels)
                    results.setdefault(f"+ {name} at {decibels:+d} dB", []).append(sound_change(profile(mixed), baseline))

    print(f"{len(normal)} healthy recordings; thresholds: possible {POSSIBLE_DB} dB, clear {CLEAR_DB} dB")
    print(f"{'case':<32}{'n':>5}" + "".join(f"{level:>17}" for level in LEVELS) + f"{'median dB':>11}{'max dB':>8}")
    for name, changes in results.items():
        levels = Counter(change["level"] for change in changes)
        scores = [change["scoreDb"] for change in changes]
        shares = "".join(f"{levels[level] / len(changes):>17.0%}" for level in LEVELS)
        print(f"{name:<32}{len(changes):>5}{shares}{np.median(scores):>11.1f}{max(scores):>8.1f}")


if __name__ == "__main__":
    main()
