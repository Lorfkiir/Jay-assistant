"""Локальный нейронный голос Piper: без сети, без ключей. Голоса лежат в data/voices (*.onnx + *.onnx.json).
Пользователь может положить туда любой русский голос Piper (например, с huggingface.co/rhasspy/piper-voices)."""
import logging
import os
import queue
import threading
import time
from concurrent.futures import Future
from pathlib import Path

import numpy as np

from core import paths

from .sounds import resample

log = logging.getLogger("piper")

VOICE = "ru_RU-ruslan-medium"            # единственный голос Джея
KNOWN = {VOICE: "Руслан"}
BASES = ("https://huggingface.co/rhasspy/piper-voices/resolve/main",
         "https://hf-mirror.com/rhasspy/piper-voices/resolve/main")


def voice_dir() -> Path:
    return paths.DATA / "voices"


def title(voice_id: str) -> str:
    return KNOWN.get(voice_id) or voice_id.replace("_", " ")


def installed(folder=None) -> list:
    folder = Path(folder or voice_dir())
    if not folder.is_dir():
        return []
    return [v for v in KNOWN if (folder / (v + ".onnx")).exists() and (folder / (v + ".onnx.json")).exists()]


def remote_path(voice_id: str) -> str:
    lang, name, quality = voice_id.split("-")
    return f"{lang.split('_')[0]}/{lang}/{name}/{quality}/{voice_id}"


def download(voice_id: str, folder=None, proxy="", progress=lambda done, total: None) -> Path:
    """Скачивает голос (≈60 МБ). Файл появляется под настоящим именем только после полной загрузки."""
    import requests

    folder = Path(folder or voice_dir())
    folder.mkdir(parents=True, exist_ok=True)
    proxies = {"http": proxy, "https": proxy} if proxy else None
    last = None
    for ext, minimum in ((".onnx.json", 500), (".onnx", 5_000_000)):
        target = folder / (voice_id + ext)
        if target.exists() and target.stat().st_size >= minimum:
            continue
        for base in BASES:
            part = target.with_name(target.name + ".part")
            try:
                with requests.get(f"{base}/{remote_path(voice_id)}{ext}", stream=True, timeout=(15, 40),
                                  proxies=proxies, allow_redirects=True) as r:
                    r.raise_for_status()
                    total, done = int(r.headers.get("Content-Length") or 0), 0
                    with open(part, "wb") as out:
                        for chunk in r.iter_content(1 << 16):
                            out.write(chunk)
                            done += len(chunk)
                            progress(done, total)
                if part.stat().st_size < minimum or (total and part.stat().st_size != total):
                    raise OSError("файл скачался не полностью")
                os.replace(part, target)
                last = None
                break
            except Exception as e:
                last = e
                log.warning("голос %s%s с %s: %s", voice_id, ext, base.split("/")[2], e)
                try:
                    part.unlink()
                except OSError:
                    pass
        if last:
            raise RuntimeError(f"не удалось скачать голос: {last}")
    return folder / (voice_id + ".onnx")


def length_scale(rate: str) -> float:
    """'+8%' -> темп быстрее на 8% -> length_scale < 1."""
    try:
        pct = int(str(rate).replace("%", "").replace("+", ""))
    except ValueError:
        pct = 0
    return round(1.0 / (1.0 + max(-40, min(80, pct)) / 100.0), 3)


class Piper:
    """Один рабочий поток: модель грузится при первой фразе и остаётся в памяти."""

    def __init__(self, rate: int, folder=None):
        self.rate, self.folder = rate, folder
        self.jobs = queue.Queue()
        self.thread = None
        self.lock = threading.Lock()
        self.loaded = {}

    def voices(self) -> list:
        return installed(self.folder)

    def synth(self, text, voice_id, tempo="+0%") -> Future:
        with self.lock:
            if not self.thread or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._work, daemon=True, name="piper")
                self.thread.start()
        future = Future()
        self.jobs.put((future, text, voice_id, length_scale(tempo)))
        return future

    def _load(self, voice_id):
        if voice_id not in self.loaded:
            from piper import PiperVoice

            began = time.monotonic()
            folder = Path(self.folder or voice_dir())
            self.loaded = {voice_id: PiperVoice.load(str(folder / (voice_id + ".onnx")))}
            log.info("голос %s загружен за %.1f с", voice_id, time.monotonic() - began)
        return self.loaded[voice_id]

    def _work(self):
        while True:
            future, text, voice_id, scale = self.jobs.get()
            if not future.set_running_or_notify_cancel():      # перебили: отменённую фразу не синтезируем
                continue
            try:
                voice = self._load(voice_id)
                try:
                    from piper import SynthesisConfig

                    chunks = voice.synthesize(text, syn_config=SynthesisConfig(length_scale=scale))
                except ImportError:
                    chunks = voice.synthesize(text)
                parts, src = [], 22050
                for chunk in chunks:
                    src = getattr(chunk, "sample_rate", src)
                    data = getattr(chunk, "audio_int16_array", None)
                    if data is None:
                        data = np.frombuffer(chunk.audio_int16_bytes, dtype=np.int16)
                    parts.append(np.asarray(data, dtype=np.int16).reshape(-1))
                if not parts:
                    raise RuntimeError("Piper не вернул звук")
                future.set_result(resample(np.concatenate(parts), src, self.rate))
            except BaseException as e:
                log.warning("Piper: %s: %s", type(e).__name__, e)
                try:
                    future.set_exception(e)
                except Exception:
                    pass
