"""Список нейросетей. models: первая - по умолчанию, остальные - запасные."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Service:
    id: str
    title: str
    kind: str                 # gemini | openai | deepgram
    base: str
    models: tuple
    hint: str
    stt: tuple = ()           # модели распознавания речи
    small: bool = False       # малый лимит: сокращённый набор инструментов
    extra: tuple = ()         # дополнительные поля запроса (ключ, значение)
    fast: tuple = ()          # цепочка моделей для режима «быстро» (если пусто, как models)
    chat: bool = True         # False — сервис только для распознавания речи

    def chain(self, mode: str):
        return self.fast if mode == "fast" and self.fast else self.models


SERVICES = {s.id: s for s in (
    Service("gemini", "Gemini", "gemini", "https://generativelanguage.googleapis.com/v1beta",
            ("gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"),
            "Бесплатный ключ: aistudio.google.com → Get API key. Из России нужен VPN.",
            stt=("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-2.5-flash-lite"),
            fast=("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")),
    Service("openai", "OpenAI", "openai", "https://api.openai.com/v1", ("gpt-5.4-mini", "gpt-4.1-mini"),
            "Ключ: platform.openai.com. Из России нужен VPN.", stt=("gpt-4o-mini-transcribe", "whisper-1"),
            fast=("gpt-5.4-nano", "gpt-4.1-mini")),
    Service("claude", "Claude", "openai", "https://api.anthropic.com/v1", ("claude-sonnet-5-5", "claude-haiku-5-5"),
            "Ключ: console.anthropic.com. Из России нужен VPN.", fast=("claude-haiku-5-5", "claude-sonnet-5-5")),
    Service("deepgram", "Deepgram", "deepgram", "https://api.deepgram.com/v1", (),
            "Только распознавание речи, не чат. Быстро; при регистрации даёт стартовые кредиты (карта не нужна). "
            "Ключ: console.deepgram.com → API Keys (нужен VPN, если сайт не открывается).",
            stt=("nova-3", "nova-2"), chat=False),
)}

STT_PROVIDERS = tuple(s.id for s in SERVICES.values() if s.stt)
