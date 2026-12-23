"""Локальный слух на слово «Джей»: решает, стоит ли отправлять фразу в облачный распознаватель.

Зачем: пока никто не позвал Джея, речь не покидает компьютер (приватность) и не тратит токены.
Как: маленькая офлайн-модель Vosk, у которой в словаре ТОЛЬКО варианты имени и «чужое». Она не понимает речь,
а лишь отвечает «имя прозвучало / нет». Всё остальное (что человек попросил) по-прежнему понимает облачная нейросеть.

Принцип безопасности: любой сбой (нет модели, не установлен vosk, исключение) означает «отправить как раньше»,
поэтому Джей не может «оглохнуть» из-за этого модуля. Отключается в настройках."""
import json
import logging
import os
import shutil
import threading
import zipfile
from pathlib import Path

from core import paths

log = logging.getLogger("spotter")

MODEL = "vosk-model-small-ru-0.22"
URLS = (f"https://alphacephei.com/vosk/models/{MODEL}.zip",)
MIN_BYTES = 30_000_000
CHUNK = 12800                       # 0.4 с звука при 16 кГц: ищем имя по кускам и выходим сразу, как нашли


def model_dir() -> Path:
    return paths.DATA / "models" / MODEL


def installed(folder=None) -> bool:
    folder = Path(folder or model_dir())
    return (folder / "am").is_dir() and (folder / "conf").is_dir()


def package_available() -> bool:
    try:
        import vosk  # noqa: F401
        return True
    except Exception:
        return False


def download(folder=None, proxy="", progress=lambda done, total: None):
    """Скачивает и распаковывает модель (≈45 МБ). Папка появляется под настоящим именем только после полной распаковки."""
    import requests

    folder = Path(folder or model_dir())
    folder.parent.mkdir(parents=True, exist_ok=True)
    proxies = {"http": proxy, "https": proxy} if proxy else None
    part = folder.parent / (MODEL + ".zip.part")
    last = None
    for url in URLS:
        try:
            with requests.get(url, stream=True, timeout=(15, 40), proxies=proxies, allow_redirects=True) as r:
                r.raise_for_status()
                total, done = int(r.headers.get("Content-Length") or 0), 0
                with open(part, "wb") as out:
                    for chunk in r.iter_content(1 << 16):
                        out.write(chunk)
                        done += len(chunk)
                        progress(done, total)
            if part.stat().st_size < MIN_BYTES or (total and part.stat().st_size != total):
                raise OSError("файл скачался не полностью")
            temp = folder.parent / (MODEL + ".tmp")
            shutil.rmtree(temp, ignore_errors=True)
            with zipfile.ZipFile(part) as z:
                z.extractall(temp)
            inner = temp / MODEL if (temp / MODEL).is_dir() else temp
            shutil.rmtree(folder, ignore_errors=True)
            os.replace(inner, folder)
            shutil.rmtree(temp, ignore_errors=True)
            last = None
            break
        except Exception as e:
            last = e
            log.warning("модель слуха с %s: %s", url.split("/")[2], e)
        finally:
            try:
                part.unlink()
            except OSError:
                pass
    if last:
        raise RuntimeError(f"не удалось скачать модель: {last}")
    return folder


def grammar_words(variants):
    """Кириллические варианты имени (латиница и однобуквенные в словарь не берём: Vosk-ru её не знает)."""
    return sorted({v for v in variants if len(v) >= 3 and all("а" <= c <= "я" or c == "ё" for c in v)})


class Spotter:
    def __init__(self, words, folder=None, loader=None):
        self.words = set(words)
        self.folder = Path(folder or model_dir())
        self.loader = loader                      # для тестов: loader(words) -> object с hears_chunks(pcm)
        self.engine = None
        self.ready = threading.Event()
        self.failed = False
        self.lock = threading.Lock()
        self.stats = {"heard": 0, "skipped": 0}

    # -- загрузка в фоне: модель читается 1-2 секунды
    def load(self):
        if self.ready.is_set():
            return
        try:
            if self.loader:
                self.engine = self.loader(self.words)
            else:
                from vosk import KaldiRecognizer, Model, SetLogLevel

                SetLogLevel(-1)
                model = Model(str(self.folder))
                grammar = json.dumps(sorted(self.words) + ["[unk]"], ensure_ascii=False)
                self.engine = (model, KaldiRecognizer, grammar)
        except Exception:
            log.exception("локальный слух не загрузился, фразы пойдут в облако как раньше")
            self.failed = True
        finally:
            self.ready.set()

    def available(self):
        return not self.failed and (self.loader is not None or (package_available() and installed(self.folder)))

    def _hears(self, pcm):
        if self.loader:
            return self.engine(pcm)
        model, recognizer_cls, grammar = self.engine
        rec = recognizer_cls(model, 16000, grammar)
        for i in range(0, len(pcm), CHUNK):
            if rec.AcceptWaveform(pcm[i:i + CHUNK]):
                text = json.loads(rec.Result()).get("text", "")
            else:
                text = json.loads(rec.PartialResult()).get("partial", "")
            if any(w in self.words for w in text.split()):
                return True
        return any(w in self.words for w in json.loads(rec.FinalResult()).get("text", "").split())

    def peek(self, pcm) -> bool:
        """Быстрая проверка по ходу фразы (перебивание): True только если имя точно услышано. Любой сбой или занятость — False."""
        if not self.ready.is_set() or self.failed or self.engine is None:
            return False
        if not self.lock.acquire(blocking=False):
            return False
        try:
            return bool(self._hears(pcm))
        except Exception:
            return False
        finally:
            self.lock.release()

    def hears(self, pcm) -> bool:
        """True, если в записи есть имя ИЛИ если проверить не удалось (тогда безопаснее отправить)."""
        if not self.ready.wait(6) or self.failed or self.engine is None:
            return True
        try:
            with self.lock:                      # Vosk не любит параллельные вызовы; фразы идут по одной
                found = self._hears(pcm)
        except Exception:
            log.exception("локальный слух: сбой проверки, фраза пойдёт в облако")
            return True
        self.stats["heard" if found else "skipped"] += 1
        return found
