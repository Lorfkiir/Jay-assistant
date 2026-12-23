"""Облачное распознавание: одна фраза - один запрос, WAV 16 кГц в памяти."""
import base64
import io
import logging
import re
import wave

from core.net import ApiError, NetError
from .base import ProviderError, model_unavailable
from .catalog import SERVICES

log = logging.getLogger("stt")

GEMINI_PROMPT = ("Дословно расшифруй речь по-русски. Обращение к ассистенту — «Джей». Верни только текст. "
                 "Если речи нет, верни пустую строку.")
WHISPER_PROMPT = "Джей, открой Steam. Джей, включи громкость"
TIMEOUT = 6.0

HALLUCINATIONS = ("продолжение следует", "спасибо за просмотр", "субтитры сделал", "субтитры создавал",
                  "субтитры подготовил", "редактор субтитров", "подписывайтесь на канал", "ставьте лайки",
                  "dimatorzok", "thanks for watching")
INTERJECTIONS = {"а", "э", "ээ", "эээ", "м", "мм", "ммм", "эм", "хм", "хмм", "у", "о", "ох", "ах", "эх",
                 "угу", "кхм", "you"}


def to_wav(pcm: bytes, rate: int = 16000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return out.getvalue()


def _plain(text):
    return " ".join(re.findall(r"\w+", text.lower().replace("ё", "е")))


def clean(text: str) -> str:
    text = (text or "").strip().strip('"«»').strip()
    plain = _plain(text)
    if not plain or plain in INTERJECTIONS or plain == _plain(WHISPER_PROMPT):
        return ""
    if len(plain) < 90 and any(h in plain for h in HALLUCINATIONS):
        return ""
    if plain in ("пустая строка", "тишина", "неразборчиво"):
        return ""
    return text


def resolve_provider(config) -> str:
    chosen = config.get("stt_provider", "auto") or "auto"
    pid = config.get("provider", "gemini") if chosen == "auto" else chosen
    service = SERVICES.get(pid)
    if not service or not service.stt:
        title = service.title if service else pid
        raise ProviderError(f"{title} не умеет распознавать речь. В настройках выбери «Распознавание речи»: "
                            "Gemini или OpenAI и укажи его ключ.")
    return pid


class Recognizer:
    def __init__(self, net, config, keys, bases=None):
        self.net, self.config, self.keys = net, config, keys
        self.bases = bases or {}

    def chain(self):
        """Кого спрашивать: выбранный провайдер, затем (если есть ключ) распознавание основной нейросети."""
        first = resolve_provider(self.config)
        order = [first]
        main = self.config.get("provider", "gemini")
        if main != first and SERVICES.get(main) and SERVICES[main].stt and self.keys.get(main):
            order.append(main)
        return order

    def transcribe(self, pcm: bytes) -> str:
        order = self.chain()
        wav = to_wav(pcm)
        error = None
        for number, pid in enumerate(order):
            key = self.keys.get(pid)
            if not key:
                error = error or ProviderError(f"Нет ключа API для распознавания речи ({SERVICES[pid].title}).")
                continue
            try:
                return self._one(pid, key, wav)
            except (ApiError, NetError) as e:
                error = e
                if number + 1 < len(order):
                    log.warning("распознавание через %s не удалось (%s) — пробую %s", pid, e, order[number + 1])
        raise error

    def _one(self, pid, key, wav):
        service = SERVICES[pid]
        base = self.bases.get(pid, service.base)
        models = list(service.stt)
        index, retried = 0, False
        while True:
            try:
                call = {"gemini": self._gemini, "deepgram": self._deepgram}.get(service.kind, self._whisper)
                return clean(call(pid, base, key, models[index], wav))
            except ApiError as e:
                if model_unavailable(e) and index + 1 < len(models):
                    index += 1
                    continue
                raise
            except NetError:
                if retried:
                    raise
                retried = True
                log.warning("распознавание: повтор")

    def keep_warm(self, stop):
        """Держит соединение с сервисом распознавания тёплым: первая фраза не тратит время на TLS/VPN-рукопожатие."""
        while not stop.wait(15):
            try:
                pid = resolve_provider(self.config)
                key = self.keys.get(pid)
                service = SERVICES[pid]
                if not key or service.kind == "gemini":
                    continue
                if service.kind == "deepgram":
                    self.net.request(pid, "GET", f"{self.bases.get(pid, service.base)}/projects", timeout=4.0,
                                     headers={"Authorization": f"Token {key}"})
                else:
                    self.net.request(pid, "GET", f"{self.bases.get(pid, service.base)}/models", timeout=4.0,
                                     headers={"Authorization": f"Bearer {key}"})
            except Exception:
                pass

    def _gemini(self, pid, base, key, model, wav):
        body = {"contents": [{"role": "user", "parts": [
            {"text": GEMINI_PROMPT},
            {"inline_data": {"mime_type": "audio/wav", "data": base64.b64encode(wav).decode()}}]}],
            "generationConfig": {"temperature": 0, "maxOutputTokens": 400,
                                 "thinkingConfig": ({"thinkingBudget": 0} if "2.5" in model
                                                    else {"thinkingLevel": "minimal"})}}
        url = f"{base}/models/{model}:generateContent"
        headers = {"x-goog-api-key": key}
        try:
            response, _ = self.net.request("gemini", "POST", url, headers=headers, json=body, timeout=TIMEOUT)
        except ApiError as e:
            if e.status != 400 or "thinking" not in e.body.lower():
                raise
            del body["generationConfig"]["thinkingConfig"]
            response, _ = self.net.request("gemini", "POST", url, headers=headers, json=body, timeout=TIMEOUT)
        parts = (response.json().get("candidates") or [{}])[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts if not p.get("thought"))

    def _deepgram(self, pid, base, key, model, wav):
        params = {"model": model, "language": "ru", "smart_format": "true", "punctuate": "true", "keyterm": "Джей"}
        headers = {"Authorization": f"Token {key}", "Content-Type": "audio/wav"}
        try:
            response, _ = self.net.request(pid, "POST", f"{base}/listen", headers=headers, params=params, content=wav,
                                           timeout=TIMEOUT)
        except ApiError as e:
            if e.status != 400:
                raise
            del params["keyterm"]                          # старые модели не знают keyterm
            response, _ = self.net.request(pid, "POST", f"{base}/listen", headers=headers, params=params, content=wav,
                                           timeout=TIMEOUT)
        alts = ((response.json().get("results") or {}).get("channels") or [{}])[0].get("alternatives") or [{}]
        return alts[0].get("transcript", "")

    def _whisper(self, pid, base, key, model, wav):
        response, _ = self.net.request(
            pid, "POST", f"{base}/audio/transcriptions", timeout=TIMEOUT,
            headers={"Authorization": f"Bearer {key}"},
            files={"file": ("speech.wav", wav, "audio/wav")},
            data={"model": model, "language": "ru", "prompt": WHISPER_PROMPT, "response_format": "json",
                  "temperature": "0"})
        return response.json().get("text", "")


__all__ = ["Recognizer", "to_wav", "clean", "resolve_provider"]
