"""Озвучка.

Один фоновый цикл asyncio, голос Руслан (Piper, локально),
синтез следующих предложений идёт параллельно с воспроизведением, у каждого предложения повторы,
сбой одного предложения не отменяет остальные. Звук играет через один открытый выходной поток.
"""
import asyncio
import collections
import concurrent.futures
import hashlib
import logging
import queue
import re
import threading
import time

import numpy as np

from core import paths
from . import sounds
from .normalize import speakable

log = logging.getLogger("tts")

CACHED_PHRASES = ("Слушаю.", "Не расслышал.", "Готово.", "Нет связи с нейросетью. Подробности на экране.",
                  "Нужен ключ. Открой настройки.", "Не могу распознать речь. Подробности на экране.",
                  "Остальное в чате.", "Секунду.", "Открываю.", "Закрыл.", "Включаю.", "Напечатал.", "Нажал.", "Сделал.", "Поставил.",
                  "Сейчас.", "Минутку.", "Так, смотрю.", "Сейчас гляну.", "Дай мне секунду.", "Думаю.", "Одну минуту.", "Подожди немного.",
                  "Уже работаю.", "Мгновение.", "Запускаю.", "Уже открываю.", "Сейчас открою.", "Захожу.", "Закрываю.", "Ставлю.",
                  "Запускаю музыку.", "Вставил.", "Выставил.", "Поправил.", "Есть.", "Таймер пошёл.", "Засёк.",
                  "Ваша сводка готова. Интересно?", "Сводка на сегодня готова. Прочитать?", "Я собрал сводку. Интересно послушать?",
                  "Хорошо, она будет в чате.", "Как скажете, она в чате.", "Ладно, сводка ждёт в чате.")
PREPARED = CACHED_PHRASES[:7] + ("Секунду.", "Открываю.")      # эти готовим при запуске; остальные запоминаются при первом использовании
CLEAN = re.compile("[*_`#>|\U0001F000-\U0001FAFF☀-➿️]")
MARKER_RE = re.compile(r"\[\[\s*(?:ЧАТ|CHAT)\s*\]\]", re.I)
ABBREVIATIONS = {"т", "д", "п", "е", "г", "гг", "ул", "см", "рис", "им", "др", "пр", "руб", "тыс", "млн", "млрд",
                 "стр", "напр", "проф", "обл", "коп", "ст", "вв", "акад", "доц"}


# ---------------------------------------------------------------- текст -> фразы
class SentenceSplitter:
    """Отдаёт законченные предложения. Первую фразу можно отдать по запятой (быстрый старт),
    дальше только по концу предложения: так голос звучит ровнее."""
    END = re.compile(r"[.!?…]+[\"»)]*\s|\n")
    SOFT = re.compile(r"[,;:—]\s")

    def __init__(self, first_soft=18, max_len=260):
        self.buffer, self.first_soft, self.max_len, self.count = "", first_soft, max_len, 0

    def _cut(self):
        buf = self.buffer
        for m in self.END.finditer(buf):
            if m.group().startswith(".") and m.group().strip() == ".":
                word = re.search(r"(\w+)$", buf[:m.start()])
                if word and (word.group(1).lower() in ABBREVIATIONS):
                    continue
            return m.end()
        if self.count == 0 and self.first_soft:
            for m in self.SOFT.finditer(buf):
                if m.start() + 1 >= self.first_soft:
                    return m.end()
        if len(buf) > self.max_len:
            i = max(buf.rfind(", ", 0, self.max_len), buf.rfind(" ", 0, self.max_len))
            if i > self.max_len * 0.5:
                return i + 1
        return None

    def feed(self, chunk: str) -> list:
        self.buffer += CLEAN.sub("", chunk)
        out = []
        while True:
            cut = self._cut()
            if cut is None:
                return out
            piece, self.buffer = self.buffer[:cut].strip(), self.buffer[cut:]
            if re.search(r"\w", piece):
                out.append(piece)
                self.count += 1

    def flush(self) -> list:
        piece, self.buffer = self.buffer.strip(), ""
        if re.search(r"\w", piece):
            self.count += 1
            return [piece]
        return []


class VoiceFilter:
    """Решает, что из ответа произносить. Всё после [[ЧАТ]], таблицы, код и хвост длинного ответа
    идут только в чат. Первое предложение озвучивается всегда."""
    HOLD = re.compile(r"\[[^\]]{0,10}$")

    def __init__(self, budget=550):
        self.raw, self.fed, self.budget, self.spoken = "", 0, budget, 0
        self.splitter = SentenceSplitter()
        self.clipped = self.muted = self.flushed = False

    @property
    def has_marker(self) -> bool:
        return bool(MARKER_RE.search(self.raw))

    @property
    def display(self) -> str:
        return re.sub(r"[ \t]*\n?[ \t]*\x00[ \t]*\n?[ \t]*", "\n\n", MARKER_RE.sub("\x00", self.raw)).strip()

    @property
    def more_in_chat(self) -> bool:
        """Есть неозвученный текст без явного маркера: надо сказать «остальное в чате»."""
        return (self.clipped or self.muted) and not self.has_marker

    def _emit(self, sentences):
        out = []
        for s in sentences:
            if self.clipped:
                break
            if "|" in s:
                self.muted = True
                continue
            if self.spoken and self.spoken + len(s) > self.budget:
                self.clipped = True
                break
            self.spoken += len(s)
            out.append(s)
        return out

    def _advance(self, final):
        m = MARKER_RE.search(self.raw)
        pre = self.raw[:m.start()] if m else self.raw
        end = len(pre)
        if not m and not final:
            hold = self.HOLD.search(pre)
            if hold:
                end = hold.start()
        new, self.fed = pre[self.fed:end], max(self.fed, end)
        out = []
        if new and not self.muted:
            if "```" in new:
                new, self.muted = new[:new.index("```")], True
            table = re.search(r"(?m)^[ \t]*\|", new)
            if table:
                new, self.muted = new[:table.start()], True
            out += self._emit(self.splitter.feed(new))
            if self.muted:
                out += self._emit(self.splitter.flush())
        if (m or final) and not self.flushed:
            self.flushed = True
            out += self._emit(self.splitter.flush())
        return out

    def feed(self, chunk: str) -> list:
        self.raw += chunk
        return self._advance(False)

    def tool_boundary(self) -> list:
        """Фраза перед инструментом должна прозвучать до его выполнения."""
        return self._emit(self.splitter.flush())

    def finish(self) -> list:
        return self._advance(True)


# ---------------------------------------------------------------- звук
TARGET_RMS = 0.085 * 32768          # около −21 дБ от максимума: ровная громкость у всех фраз и у обоих голосов


def leveled(samples):
    """Приводит громкость фразы к одному уровню (Gemini отдаёт каждое предложение со своей громкостью: на колонках это «то тише, то громче»)."""
    x = samples.astype(np.float32)
    voiced = np.abs(x)[np.abs(x) > 250]
    if voiced.size < 800:
        return samples
    rms = float(np.sqrt(np.mean(voiced * voiced)))
    gain = max(0.15, min(4.0, TARGET_RMS / max(rms, 1.0)))
    x *= gain
    peak = float(np.max(np.abs(x)))
    if peak > 29500:
        x *= 29500 / peak
    return x.astype(np.int16)


def tidy(samples, rate=sounds.RATE):
    """Обрезает тишину по краям (меньше пауза между фразами) и сглаживает стыки (нет щелчков)."""
    if samples.size < rate // 10:
        return samples
    loud = np.flatnonzero(np.abs(samples.astype(np.int32)) > 250)
    if loud.size:
        a = max(0, loud[0] - int(rate * 0.04))
        b = min(samples.size, loud[-1] + int(rate * 0.10))
        samples = samples[a:b]
    samples = leveled(samples)
    f = int(rate * 0.006)
    if samples.size > 4 * f:
        out = samples.astype(np.float32)
        ramp = np.linspace(0.0, 1.0, f, dtype=np.float32)
        out[:f] *= ramp
        out[-f:] *= ramp[::-1]
        return out.astype(np.int16)
    return samples


class Engine:
    """Синтез речи. submit() сразу возвращает Future с (samples, rate).
    Голоса: Edge (нейроголос Microsoft, бесплатно и без лимитов), Gemini (облако, ключ пользователя) и Руслан (локальный Piper).
    Порядок при выборе Edge: Edge, Gemini (если есть ключ), Руслан. Если выбранный недоступен, говорит следующий."""

    def __init__(self, config, net=None, folder=None, concurrency=3, piper=None, keys=None, gemini=None, edge=None, silero=None):
        self.config, self.net, self.piper, self.keys, self.gemini, self.edge = config, net, piper, keys, gemini, edge
        self.silero = silero
        self.folder = folder or paths.CACHE
        self.concurrency = concurrency
        self.loop = None
        self.sem = None
        self.memory = collections.OrderedDict()
        self.fail_streak = 0
        self.last_kind = ""
        self.latency = collections.deque(maxlen=3)
        self._ready = threading.Event()
        self._lock = threading.Lock()

    # -- фоновый цикл
    def start(self):
        with self._lock:
            if self.loop:
                return
            self.loop = asyncio.new_event_loop()
            threading.Thread(target=self._thread, daemon=True, name="tts-loop").start()
        self._ready.wait(3)

    def _thread(self):
        asyncio.set_event_loop(self.loop)
        self.sem = asyncio.Semaphore(self.concurrency)
        self._ready.set()
        self.loop.run_forever()

    def submit(self, text: str, prefer=None) -> concurrent.futures.Future:
        """prefer: "piper" — говорить только Русланом; "gemini" или None — как выбрано в настройках."""
        self.start()
        return asyncio.run_coroutine_threadsafe(self._run(text, prefer), self.loop)

    def primary(self) -> str:
        """Каким голосом начать реплику. Выбирается один раз на весь ответ, чтобы голос не прыгал между предложениями."""
        order = self.choose()
        return order[0][0] if order else "piper"

    def synth(self, text: str, timeout=30):
        return self.submit(text).result(timeout)

    # -- выбор голоса
    def _piper(self):
        if self.piper is None:
            from .piper import Piper

            self.piper = Piper(sounds.RATE)
        return self.piper

    def _gemini(self):
        if self.gemini is None:
            from .gemini_tts import GeminiVoice

            self.gemini = GeminiVoice(self.net, self.keys, self.config)
        return self.gemini

    def _silero(self):
        if self.silero is None:
            from .silero import Silero

            self.silero = Silero(sounds.RATE)
        return self.silero

    def _edge(self):
        if self.edge is None:
            from .edge import EdgeVoice

            self.edge = EdgeVoice(self.config)
        return self.edge

    def choose(self, prefer=None):
        """-> [(вид, id голоса)] по порядку попыток: Gemini (если выбран и доступен), затем Руслан (если скачан)."""
        order = []
        engine = self.config.get("voice.tts_engine", "edge")
        if prefer != "piper" and engine == "silero" and self._silero().available():
            from .silero import DEFAULT_SPEAKER

            order.append(("silero", self.config.get("voice.silero_voice", DEFAULT_SPEAKER) or DEFAULT_SPEAKER))
        if prefer != "piper" and engine in ("edge", "silero"):
            from .edge import DEFAULT_VOICE as EDGE_VOICE

            if self._edge().available():
                order.append(("edge", self.config.get("voice.edge_voice", EDGE_VOICE) or EDGE_VOICE))
        if prefer != "piper" and engine in ("edge", "gemini") and self.net is not None and self.keys is not None:
            from .gemini_tts import DEFAULT_VOICE

            if self._gemini().available():
                order.append(("gemini", self.config.get("voice.gemini_voice", DEFAULT_VOICE) or DEFAULT_VOICE))
        return order + [("piper", v) for v in self._piper().voices()[:1]]

    def tempo(self):
        return self.config.get("voice.tts_rate", "+8%") or "+8%"

    def _path(self, text, kind, voice):
        key = f"{kind}|{voice}|{self.tempo()}|{text}"
        return self.folder / f"tts-{hashlib.sha1(key.encode()).hexdigest()[:16]}.wav"

    async def _run(self, text, prefer=None):
        order = self.choose(prefer)
        if not order:
            self.fail_streak += 1
            raise RuntimeError("нет голоса: скачай голос Руслан или выбери Gemini в настройках")
        key = (order[0], self.tempo(), text)
        if key in self.memory:
            return self.memory[key]
        if text in CACHED_PHRASES and self._path(text, *order[0]).exists():
            return sounds.read_wav(self._path(text, *order[0]))
        if not speakable(text).strip():                    # только знаки: озвучивать нечего
            return (np.zeros(240, dtype=np.int16), sounds.RATE)
        last = None
        async with self.sem:
            for kind, voice in order:
                try:
                    if kind == "silero":                    # локально: отдельный поток модели
                        job = self._silero().synth(speakable(text), voice)
                        samples = await asyncio.wait_for(asyncio.wrap_future(job), 25)
                    elif kind == "edge":
                        samples = await asyncio.wait_for(asyncio.get_running_loop().run_in_executor(
                            None, self._edge().synth, speakable(text), voice, self.tempo()), 14)
                    elif kind == "gemini":                    # сеть: в отдельном потоке, чтобы не блокировать цикл озвучки
                        started = time.monotonic()
                        try:
                            samples = await asyncio.wait_for(asyncio.get_running_loop().run_in_executor(
                                None, self._gemini().synth, speakable(text), voice), 14)
                        except asyncio.TimeoutError:
                            self._gemini()._block(10.0, "Gemini не ответил вовремя")      # короткая пауза: следующая реплика снова пробует Gemini
                            raise
                        spent = time.monotonic() - started
                        log.info("Gemini: %d символов за %.2f с", len(text), spent)
                    else:
                        job = self._piper().synth(speakable(text), voice, self.tempo())
                        samples = await asyncio.wait_for(asyncio.wrap_future(job), 25)
                    result = (tidy(samples), sounds.RATE)
                    self.fail_streak, self.last_kind = 0, kind
                    if (kind, voice) == order[0]:                 # результат запасного голоса не выдаём за основной
                        self.memory[key] = result
                    while len(self.memory) > 48:
                        self.memory.popitem(last=False)
                    if text in CACHED_PHRASES and (kind, voice) == order[0]:
                        try:
                            self._path(text, *order[0]).write_bytes(sounds.wav_bytes(result[0], result[1]))
                        except OSError:
                            pass
                    return result
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    last = e
                    log.warning("синтез %s: %s: %s", kind, type(e).__name__, e)
        self.fail_streak += 1
        raise last

    def warm(self):
        """Заранее открыть соединение с Gemini, если он выбран (ускоряет первую фразу)."""
        if self.config.get("voice.tts_engine", "edge") == "silero" and self._silero().available():
            threading.Thread(target=self._silero().warm, daemon=True, name="silero-warm").start()
        if self.config.get("voice.tts_engine", "edge") in ("gemini", "edge") and self.net is not None and self.keys is not None:
            self._gemini().warm()

    def prepare_cache(self):
        """Прогрев: загрузка модели и короткие фразы, чтобы первый ответ звучал сразу."""
        self.folder.mkdir(parents=True, exist_ok=True)
        done = 0
        for text in PREPARED:
            try:
                self.synth(text, 60)
                done += 1
            except Exception as e:
                log.warning("фраза не закэширована: %s", e)
                break
        return done


class Speech:
    """Одна реплика: say() по предложениям, close(), wait()."""

    def __init__(self, engine, player, cancel, on_start=lambda: None, on_error=lambda e: None,
                 on_progress=lambda: None):
        self.engine, self.player, self.cancel = engine, player, cancel
        self.on_start, self.on_error, self.on_progress = on_start, on_error, on_progress
        self.queue = queue.Queue()
        self.done = threading.Event()
        self.spoken = self.failed = 0
        self.kind = None                      # голос реплики: выбран на первом предложении, а при сбое Gemini меняется один раз и насовсем
        self._reported = False
        cancel.on_cancel(self._drop)
        threading.Thread(target=self._play, daemon=True, name="speech").start()

    def _drop(self):
        while True:
            try:
                item = self.queue.get_nowait()
            except queue.Empty:
                break
            if item is not None:
                item.cancel()
        self.done.set()

    def say(self, text: str):
        if self.cancel.cancelled:
            return
        try:
            if hasattr(self.engine, "primary"):
                if self.kind is None:
                    self.kind = self.engine.primary()
                self.queue.put(self.engine.submit(text, self.kind))
            else:
                self.queue.put(self.engine.submit(text))
        except Exception as e:
            self._fail(e)

    def close(self):
        self.queue.put(None)

    def wait(self, timeout=None):
        """Ждать конца озвучки; timeout — сколько секунд максимум (None: пока не закончится или не отменят)."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while not self.done.wait(0.2):
            if self.cancel.cancelled or (deadline is not None and time.monotonic() > deadline):
                return

    def _fail(self, error):
        self.failed += 1
        log.warning("озвучка: предложение пропущено: %s", error)
        if not self._reported:
            self._reported = True
            self.on_error(error)

    def _next(self):
        while not self.cancel.cancelled:
            try:
                return self.queue.get(timeout=0.2)
            except queue.Empty:
                continue
        return None

    def _play(self):
        out = None
        try:
            while True:
                future = self._next()
                if future is None:
                    break
                try:
                    samples, rate = future.result(timeout=40)
                except concurrent.futures.CancelledError:
                    break
                except Exception as e:
                    self._fail(e)
                    continue
                if self.kind in ("gemini", "edge", "silero") and getattr(self.engine, "last_kind", self.kind) == "piper":
                    self.kind = "piper"           # Gemini споткнулся: остаток реплики говорит Руслан, без возврата туда-сюда
                try:
                    if out is None:
                        out = self.player.open(rate)
                        self.on_start()
                    if not out.write(samples, lambda: self.cancel.cancelled):
                        break
                    self.spoken += 1
                    self.on_progress()
                except Exception as e:
                    self._fail(e)
        finally:
            if out is not None:
                out.close(abort=self.cancel.cancelled)
            self.done.set()
