"""webrtcvad + энергетический порог от уровня шума + отсев щелчков и шума по спектру."""
import numpy as np


def dbfs(frame: bytes) -> float:
    samples = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
    if not samples.size:
        return -96.0
    rms = float(np.sqrt(np.mean(samples * samples)))
    return max(-96.0, 20 * np.log10(rms / 32768 + 1e-9))


def calibrate(frames) -> tuple:
    """1 секунда тишины -> (уровень шума дБ, режим VAD)."""
    noise = float(np.median([dbfs(f) for f in frames])) if frames else -60.0
    return noise, (3 if noise > -45 else 2)


def broadband(frame: bytes) -> bool:
    """Щелчки клавиш, стук, шипение: энергия размазана по спектру или сосредоточена выше 4 кГц. У голоса не так."""
    x = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
    if x.size < 64:
        return False
    power = np.abs(np.fft.rfft(x * np.hanning(x.size))) ** 2 + 1e-6
    high = float(power[int(power.size * 0.5):].sum() / power.sum())            # доля выше 4 кГц
    flat = float(np.exp(np.mean(np.log(power))) / np.mean(power))               # 1 — белый шум, 0 — тон
    return high > 0.6 or flat > 0.3


class Vad:
    def __init__(self, mode=2, sensitivity=50, backend=None):
        if backend is None:
            import webrtcvad

            backend = webrtcvad.Vad(mode)
        self.backend = backend
        self.noise = -60.0
        self.sensitivity = sensitivity

    def set_mode(self, mode):
        self.backend.set_mode(mode)

    @property
    def threshold(self):
        margin = 3 + (100 - max(0, min(100, self.sensitivity))) * 0.18
        # не выше -25 дБ, чтобы калибровка во время разговора не "оглушила" микрофон
        return max(-65.0, min(-25.0, self.noise + margin))

    def __call__(self, frame: bytes) -> bool:
        return dbfs(frame) >= self.threshold and self.backend.is_speech(frame, 16000) and not broadband(frame)
