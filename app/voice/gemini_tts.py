"""Озвучка через Gemini (облако, ключ пользователя): живой голос с интонациями.

Как это работает: на каждое предложение один запрос generateContent с responseModalities=AUDIO; в ответе сырое
PCM 16 бит моно (обычно 24 кГц), которое сразу отдаётся в плеер. Предложения Engine синтезирует заранее, пока играет
предыдущее, поэтому пауз между фразами почти нет; задержку остаётся только у самой первой фразы.

Названия моделей у Google меняются, поэтому используется цепочка: сначала самая быстрая (lite), если её нет или она
не умеет озвучку - следующая. Первая, что ответила звуком, запоминается до конца работы.
Если ключа нет, квота кончилась или сервис недоступен, Engine говорит запасным голосом (Руслан), а Gemini получает
паузу, чтобы не бить в закрытую дверь на каждом предложении.
"""
import base64
import logging
import re
import threading
import time

import numpy as np

from core.net import ApiError, region_blocked
from . import sounds

log = logging.getLogger("tts.gemini")

BASE = "https://generativelanguage.googleapis.com/v1beta"
MODELS = ("gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts", "gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts")
VOICES = (("Charon", "Charon · спокойный"), ("Orus", "Orus · уверенный"), ("Puck", "Puck · бодрый"),
          ("Fenrir", "Fenrir · эмоц."), ("Algenib", "Algenib · хрипловатый"), ("Kore", "Kore · женский, чёткий"),
          ("Aoede", "Aoede · женский, лёгкий"), ("Sulafat", "Sulafat · женский, тёплый"), ("Zephyr", "Zephyr · яркий"))
DEFAULT_VOICE = "Charon"
PAUSE_QUOTA = 60.0        # после лимита запросов отдыхаем минуту
PAUSE_KEY = 300.0         # после отказа по ключу - 5 минут
SHORT_PAUSE = 6.0         # после сбоя сети или ошибки сервера: пара секунд Руслана, потом снова Gemini
RATE_RE = re.compile(r"rate=(\d+)")


class GeminiUnavailable(Exception):
    """Gemini сейчас не используем (нет ключа, лимит, отказ): пусть говорит запасной голос."""


def resample(samples: np.ndarray, rate: int, target=sounds.RATE) -> np.ndarray:
    """Линейная передискретизация: плеер открывается один раз на реплику, частота у всех фраз должна совпадать."""
    if rate == target or samples.size < 2:
        return samples
    n = int(samples.size * target / rate)
    x = np.linspace(0, samples.size - 1, n)
    return np.interp(x, np.arange(samples.size), samples.astype(np.float32)).astype(np.int16)


def extract_audio(data: dict):
    """-> (samples int16, rate) или None, если в ответе звука нет (модель иногда отвечает текстом)."""
    for cand in data.get("candidates") or []:
        for part in (cand.get("content") or {}).get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                raw = base64.b64decode(inline["data"])
                m = RATE_RE.search(inline.get("mimeType") or inline.get("mime_type") or "")
                return np.frombuffer(raw[: len(raw) // 2 * 2], dtype="<i2").copy(), int(m.group(1)) if m else 24000
    return None


class GeminiVoice:
    def __init__(self, net, keys, config):
        self.net, self.keys, self.config = net, keys, config
        self.models = list(MODELS)
        self.blocked_until = 0.0
        self.last_error = ""
        self._lock = threading.Lock()

    def key(self) -> str:
        return str(self.keys.get("gemini") or "")

    def available(self) -> bool:
        return bool(self.key()) and time.monotonic() >= self.blocked_until

    def _block(self, seconds: float, why: str):
        self.blocked_until = time.monotonic() + seconds
        self.last_error = why
        log.warning("озвучка Gemini отключена на %d с: %s", seconds, why)

    def warm(self):
        """Заранее открыть соединение (TLS-рукопожатие через туннель - это сотни миллисекунд на первой фразе)."""
        if not self.key():
            return
        try:
            self.net.request("gemini_tts", "GET", f"{BASE}/models?pageSize=1", headers={"x-goog-api-key": self.key()}, timeout=6)
        except Exception:
            pass

    def _body(self, text: str, voice: str) -> dict:
        return {"contents": [{"parts": [{"text": text}]}],
                "generationConfig": {"responseModalities": ["AUDIO"],
                                     "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}}

    def synth(self, text: str, voice: str = DEFAULT_VOICE, timeout=12.0) -> np.ndarray:
        """Предложение -> int16 моно на частоте sounds.RATE. GeminiUnavailable - пусть говорит запасной голос."""
        if not self.available():
            raise GeminiUnavailable(self.last_error or "нет ключа Gemini")
        headers = {"x-goog-api-key": self.key()}
        custom = str(self.config.get("voice.gemini_model", "") or "").strip()
        for model in ([custom] if custom else []) + self.models:
            silent = 0                                               # ответов без звука подряд у этой модели
            while True:
                try:
                    response, _route = self.net.request("gemini_tts", "POST", f"{BASE}/models/{model}:generateContent",
                                                        json=self._body(text, voice), headers=headers, timeout=timeout)
                    audio = extract_audio(response.json())
                except ApiError as e:
                    body = e.body.lower()
                    if region_blocked(e.status, e.body):
                        self._block(PAUSE_KEY, "Gemini недоступен из этого региона: включи VPN-подписку в настройках")
                        raise GeminiUnavailable(self.last_error) from e
                    if "api key" in body or "api_key" in body:       # Google отвечает на неверный ключ кодом 400, не 401
                        self._block(PAUSE_KEY, "Gemini не принял ключ")
                        raise GeminiUnavailable(self.last_error) from e
                    if e.status in (400, 404) and any(x in body for x in ("not found", "is not supported for", "only supports", "invalid model", "unknown model")):
                        break                                        # такой модели для озвучки нет: следующая в цепочке
                    if e.status == 429:
                        self._block(PAUSE_QUOTA, "лимит запросов Gemini")
                    elif e.status in (401, 403):
                        self._block(PAUSE_KEY, "Gemini не принял ключ")
                    else:
                        self._block(SHORT_PAUSE, f"ошибка Gemini {e.status}")
                    raise GeminiUnavailable(self.last_error) from e
                except Exception as e:                               # сеть, таймаут, не JSON: не перебираем модели, отвечает запасной голос
                    self._block(SHORT_PAUSE, str(e)[:120] or type(e).__name__)
                    raise GeminiUnavailable(self.last_error) from e
                if audio is not None and audio[0].size:
                    with self._lock:
                        if not custom and model in self.models:
                            self.models.remove(model)
                            self.models.insert(0, model)             # запомнили рабочую модель
                    self.last_error = ""
                    return resample(*audio)
                silent += 1                                          # бывает: модель ответила текстом вместо звука; повтор один раз
                if silent >= 2:
                    self._block(SHORT_PAUSE, "Gemini отвечает без звука")
                    raise GeminiUnavailable(self.last_error)
        self._block(PAUSE_KEY, "ни одна модель озвучки не подошла")
        raise GeminiUnavailable(self.last_error)
