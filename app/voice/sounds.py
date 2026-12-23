"""Короткие сигналы (не речь)."""
import io
import wave

import numpy as np

from core import paths

RATE = 24000


def tone(freqs, ms=120, volume=0.22):
    n = RATE * ms // 1000
    part = n // len(freqs)
    chunks = []
    for f in freqs:
        t = np.arange(part) / RATE
        env = np.minimum(1, np.minimum(np.arange(part), np.arange(part)[::-1]) / (RATE * 0.008))
        chunks.append(np.sin(2 * np.pi * f * t) * env)
    return (np.concatenate(chunks) * volume * 32767).astype(np.int16)


def wav_bytes(samples, rate=RATE) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())
    return out.getvalue()


def read_wav(path):
    with wave.open(str(path), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16), w.getframerate()


def generate(folder=None):
    folder = folder or paths.CACHE
    folder.mkdir(parents=True, exist_ok=True)
    for name, freqs in (("listen", (880, 1320)), ("error", (440, 330))):
        target = folder / f"{name}.wav"
        if not target.exists():
            target.write_bytes(wav_bytes(tone(freqs)))
    return folder


def resample(samples: np.ndarray, src: int, dst: int) -> np.ndarray:
    if src == dst or samples.size == 0:
        return samples
    n = int(samples.size * dst / src)
    x = np.linspace(0, samples.size - 1, n)
    return np.interp(x, np.arange(samples.size), samples.astype(np.float32)).astype(np.int16)
