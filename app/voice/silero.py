"""Локальный нейроголос Silero v5 (русский): на компьютере, без интернета, без ключей и лимитов.

Установка по кнопке в настройках: библиотека torch ставится в окружение Джея (pip), модель (~140 МБ) скачивается в
data/voices. Модель грузится один раз и остаётся в памяти; синтез идёт в одном рабочем потоке, а Engine готовит
следующие предложения, пока играет текущее. Если что-то не готово или упало, говорит запасной голос.
"""
import importlib.util
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import Future
from pathlib import Path

import numpy as np

from core import paths
from .sounds import resample

log = logging.getLogger("silero")

MODEL_FILE = "silero_v5_ru.pt"
URLS = ("https://models.silero.ai/models/tts/ru/v5_ru.pt",)
MIN_SIZE = 50_000_000
SPEAKERS = (("eugeny", "Евгений · мужской"), ("aidar", "Айдар · мужской"), ("xenia", "Ксения · женский"),
            ("kseniya", "Ксения 2 · женский"), ("baya", "Бая · женский"))
DEFAULT_SPEAKER = "eugeny"
MAX_CHARS = 900
LAT = {"a": "эй", "b": "би", "c": "си", "d": "ди", "e": "и", "f": "эф", "g": "джи", "h": "эйч", "i": "ай", "j": "джей",
       "k": "кей", "l": "эл", "m": "эм", "n": "эн", "o": "оу", "p": "пи", "q": "кью", "r": "ар", "s": "эс", "t": "ти",
       "u": "ю", "v": "ви", "w": "дабл-ю", "x": "икс", "y": "уай", "z": "зед"}
WORD = re.compile(r"[A-Za-z]+")


def model_path(folder=None) -> Path:
    return Path(folder or paths.DATA / "voices") / MODEL_FILE


def installed(folder=None) -> bool:
    p = model_path(folder)
    return p.exists() and p.stat().st_size >= MIN_SIZE


def torch_available() -> bool:
    try:
        return importlib.util.find_spec("torch") is not None
    except Exception:
        return False


def ready(folder=None) -> bool:
    return installed(folder) and torch_available()


def russian_only(text: str) -> str:
    """Silero читает только кириллицу и знаки: латиница читается по буквам, остальные символы убираются."""
    text = WORD.sub(lambda m: " ".join(LAT[c.lower()] for c in m.group()), text)
    text = re.sub(r"[^\w\s.,!?;:\-—…«»()\"'%]", " ", text)
    text = re.sub(r"[A-Za-z_]", "", text)
    return re.sub(r"\s+", " ", text).strip()[:MAX_CHARS]


def venv_python() -> str:
    py = paths.HOME / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return str(py) if py.exists() else sys.executable


def install_torch(log_line=lambda s: None) -> None:
    flags = 0x08000000 if os.name == "nt" else 0
    p = subprocess.run([venv_python(), "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "torch"],
                       capture_output=True, timeout=1800, creationflags=flags)
    if p.returncode != 0:
        raise RuntimeError("pip: " + (p.stderr or p.stdout).decode("utf-8", "replace")[-250:])
    importlib.invalidate_caches()


def download_model(folder=None, proxy="", progress=lambda done, total: None) -> Path:
    import requests

    target = model_path(folder)
    target.parent.mkdir(parents=True, exist_ok=True)
    if installed(folder):
        return target
    proxies = {"http": proxy, "https": proxy} if proxy else None
    last = None
    for url in URLS:
        part = target.with_name(target.name + ".part")
        try:
            with requests.get(url, stream=True, timeout=(15, 40), proxies=proxies, allow_redirects=True) as r:
                r.raise_for_status()
                total, done = int(r.headers.get("Content-Length") or 0), 0
                with open(part, "wb") as out:
                    for chunk in r.iter_content(1 << 16):
                        out.write(chunk)
                        done += len(chunk)
                        progress(done, total)
            if part.stat().st_size < MIN_SIZE or (total and part.stat().st_size != total):
                raise OSError("файл скачался не полностью")
            os.replace(part, target)
            return target
        except Exception as e:
            last = e
            log.warning("модель Silero с %s: %s", url.split("/")[2], e)
            try:
                part.unlink()
            except OSError:
                pass
    raise RuntimeError(f"не удалось скачать модель: {last}")


def setup(progress=lambda stage, percent: None, proxy="", folder=None) -> None:
    """Всё нужное для голоса: torch (если нет) и модель. progress(этап, процент)."""
    if not torch_available():
        progress("библиотека", 0)
        install_torch()
        if not torch_available():
            raise RuntimeError("torch не установился")
    if not installed(folder):
        download_model(folder, proxy, lambda d, t: progress("модель", int(d * 100 / t) if t else 0))


class Silero:
    """Один рабочий поток: модель грузится при первой фразе (или warm) и остаётся в памяти."""

    def __init__(self, rate: int, folder=None):
        self.rate, self.folder = rate, folder
        self.jobs = queue.Queue()
        self.thread = None
        self.lock = threading.Lock()
        self.model = None
        self.failed = ""

    def available(self) -> bool:
        return not self.failed and ready(self.folder)

    def synth(self, text, speaker=DEFAULT_SPEAKER) -> Future:
        with self.lock:
            if not self.thread or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._work, daemon=True, name="silero")
                self.thread.start()
        future = Future()
        self.jobs.put((future, text, speaker))
        return future

    def warm(self):
        """Загрузка модели и один пробный синтез заранее: первая реплика без паузы на разогрев."""
        try:
            self.synth("Привет.").result(120)
        except Exception as e:
            log.warning("прогрев Silero: %s", e)

    def _load(self):
        if self.model is None:
            import torch

            began = time.monotonic()
            torch.set_num_threads(max(2, min(4, (os.cpu_count() or 4) // 2)))
            importer = torch.package.PackageImporter(str(model_path(self.folder)))
            model = importer.load_pickle("tts_models", "model")
            model.to("cpu")
            self.model = model
            log.info("Silero загружен за %.1f с", time.monotonic() - began)
        return self.model

    def _work(self):
        while True:
            future, text, speaker = self.jobs.get()
            if not future.set_running_or_notify_cancel():
                continue
            try:
                model = self._load()
                clean = russian_only(text)
                if not re.search(r"\w", clean):
                    raise RuntimeError("нечего озвучивать")
                audio = model.apply_tts(text=clean, speaker=speaker, sample_rate=24000, put_accent=True, put_yo=True)
                pcm = (np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0) * 32767).astype(np.int16)
                future.set_result(resample(pcm, 24000, self.rate))
            except BaseException as e:
                log.warning("Silero: %s: %s", type(e).__name__, e)
                if isinstance(e, (ImportError, OSError, AttributeError)):
                    self.failed = f"{type(e).__name__}: {str(e)[:100]}"
                try:
                    future.set_exception(e)
                except Exception:
                    pass
