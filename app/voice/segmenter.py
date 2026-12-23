"""Нарезка потока кадров (16 кГц, 30 мс) на фразы."""
import collections
import math
from dataclasses import dataclass

RATE = 16000
FRAME_MS = 30
FRAME_BYTES = RATE * FRAME_MS // 1000 * 2


@dataclass
class Settings:
    start_frames: int = 5
    preroll_ms: int = 600
    end_silence_ms: int = 450
    name_silence_ms: int = 700
    name_phrase_ms: int = 1000
    min_phrase_ms: int = 300
    max_phrase_ms: int = 20000

    @classmethod
    def from_config(cls, config):
        voice = config.get("voice", {}) or {}
        return cls(**{k: int(voice[k]) for k in cls.__dataclass_fields__ if k in voice})


@dataclass
class Segment:
    pcm: bytes
    started: float        # начало речи
    ended: float          # момент, когда конец фразы обнаружен
    speech_ms: int


class Segmenter:
    """push() возвращает None, ("start", t), ("drop", None) или ("end", Segment)."""

    def __init__(self, is_speech, settings=None):
        self.is_speech = is_speech
        self.s = settings or Settings()
        self.reset()

    def reset(self):
        self.ring = collections.deque(maxlen=max(self.s.preroll_ms // FRAME_MS, self.s.start_frames))
        self.active = False
        self.run = 0
        self.frames = []
        self.silence = 0
        self.length = 0          # кадров от начала речи
        self.last_speech = 0
        self.voiced = 0          # кадров с речью в фразе
        self.started = 0.0
        self.speaking = False    # последний кадр был речью

    def push(self, frame: bytes, now: float):
        speech = bool(self.is_speech(frame))
        self.speaking = speech
        if not self.active:
            self.ring.append(frame)
            self.run = self.run + 1 if speech else 0
            if self.run < self.s.start_frames:
                return None
            self.active = True
            self.frames = list(self.ring)
            self.length = self.last_speech = self.voiced = self.run
            self.silence = 0
            self.started = now - self.run * FRAME_MS / 1000
            return ("start", self.started)
        self.frames.append(frame)
        self.length += 1
        if speech:
            self.voiced += 1
            self.silence = 0
            self.last_speech = self.length
        else:
            self.silence += 1
        speech_ms = self.last_speech * FRAME_MS
        limit = self.s.name_silence_ms if speech_ms < self.s.name_phrase_ms else self.s.end_silence_ms
        if self.silence >= math.ceil(limit / FRAME_MS) or self.length * FRAME_MS >= self.s.max_phrase_ms:
            segment = Segment(b"".join(self.frames), self.started, now, speech_ms)
            voiced_ms = self.voiced * FRAME_MS
            self.reset()
            # отрывистые щелчки и стук (речи в «фразе» мало) в распознавание не уходят
            real = speech_ms >= self.s.min_phrase_ms and voiced_ms * 100 >= speech_ms * 45
            return ("end", segment) if real else ("drop", None)
        return None
