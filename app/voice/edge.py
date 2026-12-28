"""Озвучка нейроголосами Microsoft Edge (бесплатно, без ключа и без лимитов, естественная речь).

Как это работает: пакет `edge-tts` открывает websocket к сервису чтения вслух в Edge и получает mp3 24 кГц;
`miniaudio` разворачивает mp3 в PCM. Каждое предложение - один короткий запрос; Engine синтезирует следующие
предложения, пока играет текущее, поэтому пауз между фразами почти нет.
Сервис неофициальный: если он станет недоступен (сеть, смена протокола), предложение произносит запасной голос
(Gemini, затем Руслан), а Edge получает паузу, чтобы не стучаться на каждой фразе.
"""
import asyncio
import logging
import re
import time

import numpy as np

from . import sounds
from .sounds import resample

log = logging.getLogger("tts.edge")

VOICES = (("ru-RU-DmitryNeural", "Дмитрий · мужской, ровный"), ("ru-RU-SvetlanaNeural", "Светлана · женский, мягкий"),
          ("ru-RU-DariyaNeural", "Дарья · женский, живой"))
DEFAULT_VOICE = "ru-RU-DmitryNeural"
SHORT_PAUSE = 8.0
LONG_PAUSE = 120.0          # не установлены пакеты: незачем пробовать каждую фразу
RATE_OK = re.compile(r"[+-]\d{1,3}%")


class EdgeUnavailable(Exception):
    """Edge сейчас не используем: пусть говорит запасной голос."""


def decode_mp3(data: bytes, rate=24000) -> np.ndarray:
    import miniaudio

    decoded = miniaudio.decode(data, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=rate)
    return np.frombuffer(decoded.samples, dtype="<i2").copy()


class EdgeVoice:
    def __init__(self, config=None):
        self.config = config
        self.blocked_until = 0.0
        self.last_error = ""
        self._deps = None

    def deps_ok(self) -> bool:
        if self._deps is None:
            try:
                import edge_tts      # noqa: F401
                import miniaudio     # noqa: F401
                self._deps = True
            except Exception as e:
                self._deps = False
                self.last_error = f"нет пакета для голоса Edge: {type(e).__name__}"
                self._block(LONG_PAUSE, self.last_error)
        return self._deps

    def available(self) -> bool:
        return time.monotonic() >= self.blocked_until and self.deps_ok()

    def _block(self, seconds: float, why: str):
        self.blocked_until = time.monotonic() + seconds
        self.last_error = why
        log.warning("озвучка Edge отключена на %d с: %s", seconds, why)

    @staticmethod
    async def _collect(text: str, voice: str, rate: str, timeout: float) -> bytes:
        import edge_tts

        chunks = []

        async def go():
            async for part in edge_tts.Communicate(text, voice, rate=rate).stream():
                if part.get("type") == "audio":
                    chunks.append(part["data"])

        await asyncio.wait_for(go(), timeout)
        return b"".join(chunks)

    def synth(self, text: str, voice: str = DEFAULT_VOICE, rate: str = "+0%", timeout=12.0) -> np.ndarray:
        """Предложение -> int16 моно на частоте sounds.RATE. EdgeUnavailable: пусть говорит запасной голос."""
        if not self.available():
            raise EdgeUnavailable(self.last_error or "Edge недоступен")
        rate = rate if RATE_OK.fullmatch(rate or "") else "+0%"
        try:
            data = asyncio.run(self._collect(text, voice, rate, timeout))
            samples = decode_mp3(data) if data else np.zeros(0, dtype=np.int16)
        except Exception as e:
            self._block(SHORT_PAUSE, f"{type(e).__name__}: {str(e)[:100]}")
            raise EdgeUnavailable(self.last_error) from e
        if not samples.size:
            self._block(SHORT_PAUSE, "Edge ответил без звука")
            raise EdgeUnavailable(self.last_error)
        self.last_error = ""
        return resample(samples, 24000, sounds.RATE)
