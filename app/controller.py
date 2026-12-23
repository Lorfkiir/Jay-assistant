"""Связывает микрофон, распознавание, автомат состояний, нейросеть и озвучку."""
import collections
import logging
import queue
import random
import threading
import time

from core.net import ApiError, NetError
from core.util import CancelToken
from providers.base import ProviderError, human_error, spoken_error
from voice import fsm as F
from voice.segmenter import Segmenter, Settings
from voice.tts import Speech, VoiceFilter
from voice.vad import calibrate, dbfs
from voice.wake import Wake

log = logging.getLogger("voice")


class _Mute:
    """Вместо озвучки, когда ответ только для чата."""
    def say(self, *_): pass
    def close(self): pass
    def wait(self, *_): pass


FILLER_DELAY = 2.0          # столько ждём первого слова нейросети, потом говорим «Секунду», чтобы человек понимал: его слышат
ACTIVITY = {"get_news": "Ищу новости…", "get_weather": "Смотрю погоду…", "get_rates": "Смотрю курсы…", "get_crypto": "Смотрю курсы криптовалют…",
            "search_internet": "Ищу в интернете…", "web_search": "Ищу в интернете…", "read_webpage": "Читаю страницу…", "list_timers": "Проверяю напоминания…",
            "look_at_screen": "Смотрю на экран…", "scan_cleanup": "Проверяю, что можно очистить…", "scan_security": "Проверяю компьютер…",
            "defender_scan": "Запускаю проверку Защитника…", "files_find": "Ищу файлы…", "find_file": "Ищу файл…", "search_in_files": "Ищу по файлам…",
            "system_info": "Смотрю характеристики…", "busy_processes": "Смотрю, что грузит компьютер…", "network_status": "Проверяю сеть…",
            "code_read": "Читаю файл…", "code_search": "Ищу по проекту…", "code_edit": "Готовлю правку…", "code_run": "Запускаю скрипт…",
            "code_test": "Запускаю тесты…", "selection_read": "Читаю выделенное…", "selection_replace": "Вставляю…", "get_summary": "Собираю сводку…",
            "open_app": "Открываю…", "play_music": "Включаю музыку…", "show_card": "Готовлю карточку…"}
FILLERS = ("Секунду.", "Сейчас.", "Минутку.", "Так, смотрю.", "Сейчас гляну.", "Дай мне секунду.", "Думаю.", "Одну минуту.", "Подожди немного.",
           "Уже работаю.", "Мгновение.")
ACK = {"open_app": ("Открываю.", "Запускаю.", "Уже открываю.", "Сейчас открою."),
       "open_website": ("Открываю.", "Захожу.", "Сейчас открою."), "open_system_tool": ("Открываю.", "Сейчас открою."),
       "open_file": ("Открываю.", "Сейчас открою."), "open_found": ("Открываю.", "Сейчас открою."),
       "close_app": ("Закрыл.", "Закрываю.", "Готово."), "play_music": ("Включаю.", "Ставлю.", "Запускаю музыку."),
       "type_text": ("Напечатал.", "Вставил.", "Готово."), "press_keys": ("Нажал.", "Готово."),
       "set_volume": ("Сделал.", "Выставил.", "Поправил.", "Готово."), "mute": ("Готово.", "Есть."), "media_key": ("Готово.", "Есть.", "Сделал."),
       "set_timer": ("Поставил.", "Таймер пошёл.", "Засёк.")}
_last_phrase = {}


def pick(pool, kind="x"):
    """Случайная фраза из набора, но не такая же, как в прошлый раз."""
    options = [p for p in pool if p != _last_phrase.get(kind)] or list(pool)
    choice = random.choice(options)
    _last_phrase[kind] = choice
    return choice


def acknowledge(tools):
    """Одно короткое слово после действия без ответа нейросети: по последнему вызванному инструменту."""
    pool = ACK.get(tools[-1]) if tools else None
    return pick(pool or ("Готово.", "Есть.", "Сделал."), tools[-1] if tools else "x")


BAND_EDGES = (120, 250, 420, 700, 1100, 1700, 2600, 4000, 6500)       # Гц: восемь полос голоса для эквалайзера шара


def spectrum(frame, rate=16000):
    """Восемь значений 0..1: сколько энергии голоса в каждой полосе (для эквалайзера на шаре). Любой сбой — None."""
    try:
        import numpy as np

        x = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
        if x.size < 64:
            return None
        mag = np.abs(np.fft.rfft(x * np.hanning(x.size)))
        freqs = np.fft.rfftfreq(x.size, 1.0 / rate)
        out = []
        for lo, hi in zip(BAND_EDGES, BAND_EDGES[1:]):
            m = mag[(freqs >= lo) & (freqs < hi)]
            db = 20 * np.log10(float(m.mean()) + 1.0) if m.size else 0.0
            out.append(round(float(max(0.0, min(1.0, (db - 28) / 34))), 2))
        return out
    except Exception:
        return None


class Controller:
    def __init__(self, config, brain, recognizer, voice, player, vad, emit, clock=time.monotonic):
        self.config, self.brain, self.recognizer = config, brain, recognizer
        self.voice, self.player, self.vad, self.emit, self.clock = voice, player, vad, emit, clock
        v = config.get("voice", {}) or {}
        self.lock = threading.RLock()
        self.fsm = F.StateMachine(Wake(config.get("wake")), v.get("listen_timeout_s", 6),
                                  v.get("dialog_window_s", 3.5), v.get("state_timeout_s", 25), self._changed)
        self.segmenter = Segmenter(self._is_speech, Settings.from_config(config))
        self._barging = False
        self._duck_until = 0.0
        self._lit = False                                 # имя «Джей» услышано посреди фразы: шар уже подсвечен
        self._early_barge = False                         # имя услышано посреди фразы: Джей уже замолчал, фраза идёт как перебивание
        self._peek_at = 0.0
        self._peeking = False
        self.jobs = queue.Queue(maxsize=6)
        self.turn = None                   # CancelToken текущего ответа
        self.phrases = collections.deque(maxlen=5)
        self.timings = collections.deque(maxlen=5)
        self.notices = collections.deque(maxlen=30)
        self.dictation = None
        self.spotter = None                  # локальный слух на «Джей» (voice/spotter.py); None = всё идёт в облако                      # tools.dictation.Dictation, ставит main
        self.announcing = False
        self.user_turns = 0                 # сколько реплик человека было (очистка требует нового хода после осмотра)
        self.quiet_turn = None             # идёт фоновое задание: инструменты не должны выбрасывать свои карточки в чат
        self.tts_warned = False
        self.calibration = None
        self.on_busy = lambda busy: None
        self.on_rich = lambda: None                       # ответ с оформлением (код, таблица, «остальное в чате»): окно разворачивается
        self._said_errors = {}
        self._level_at = 0.0

    # ---------- состояния ----------
    def _changed(self, old, new):
        self.emit("state", new)
        self.on_busy(new in (F.THINKING, F.SPEAKING))

    # ---------- микрофон ----------
    def _is_speech(self, frame):
        if not self.vad(frame):
            return False
        # пока говорит Джей, эхо колонок не должно считаться перебиванием: нужен голос заметно громче шума
        if self._barging and dbfs(frame) < getattr(self.vad, "noise", -60.0) + float(self.config.get("voice.barge_margin_db", 12)):
            return False
        return True

    def _duck(self, on, now=None):
        """Пока человек говорит поверх ответа, голос Джея стихает: слышно перебивающего, распознавание чище."""
        now = self.clock() if now is None else now
        if on and not self.config.get("voice.duck", False):
            return                                        # громкость голоса не трогаем: эхо колонок раньше «качало» её туда-сюда
        self.player.gain = 0.25 if on else 1.0
        self._duck_until = now + 4.0 if on else 0.0

    def start_calibration(self):
        self.calibration = []
        self.emit("mic_note", "Секунду тишины…")

    def on_frame(self, frame: bytes):
        now = self.clock()
        if now - self._level_at > 0.04:
            self._level_at = now
            level = dbfs(frame)
            self.emit("level", {"level": max(0.0, min(1.0, (level + 65) / 55)), "db": round(level),
                                "speech": self.segmenter.speaking, "bands": spectrum(frame) if (self._lit or self.fsm.state != F.IDLE) else None})
        tail = self.config.get("voice.echo_tail_ms", 400) / 1000
        gated = self.player.busy(tail)
        barge_on = bool(self.config.get("voice.barge_in", True))
        barge = barge_on and (gated or self.fsm.state in (F.THINKING, F.SPEAKING) or self._early_barge)
        self._barging = barge_on and gated
        if gated and not barge_on:
            with self.lock:
                self.segmenter.reset()
                self.fsm.phrase_dropped(now)
            return
        if self.calibration is not None and not gated:
            self.calibration.append(frame)
            if len(self.calibration) >= 33:
                noise, mode = calibrate(self.calibration)
                self.calibration = None
                self.vad.noise = noise
                self.vad.set_mode(mode)
                self.segmenter.reset()
                log.info("калибровка: шум %.0f дБ, режим VAD %d", noise, mode)
                self.emit("mic_note", f"Шум {noise:.0f} дБ, режим VAD {mode}")
            return
        with self.lock:
            event = self.segmenter.push(frame, now)
            if not event:
                self._maybe_peek(now, gated)
                return
            kind, value = event
            if kind != "start":
                self._early_barge = False
            if kind == "start":
                self.fsm.phrase_started(value)
                if self.fsm.state in (F.DIALOG, F.LISTENING) and not gated:   # без «Джей» шар и надпись не реагируют
                    self.emit("hearing", True)
                if gated and barge_on:
                    self._duck(True, now)
            elif kind == "drop":
                self.fsm.phrase_dropped(now)
                self._unlight()
                self.emit("hearing", False)
                self._duck(False)
            else:
                self._unlight()
                ticket = self.fsm.phrase_ended(value.started, value.ended, barge)
                if ticket and ticket.barge:
                    self._duck(True, now)
                elif getattr(self.player, "gain", 1.0) != 1.0:
                    self._duck(False)
                if ticket:
                    try:
                        self.jobs.put_nowait((ticket, value))
                    except queue.Full:
                        self.fsm.interrupt(now, "очередь распознавания переполнена")

    def _unlight(self):
        if self._lit:
            self._lit = False
            self.emit("hearing", False)

    def _maybe_peek(self, now, gated):
        """Пока идёт фраза, коротко проверяем, прозвучало ли «Джей».
        Если Джей говорит сам — замолкаем сразу (как у Алисы). Если молчит — подсвечиваем шар: «слышу тебя»."""
        seg, spotter = self.segmenter, self.spotter
        if self._peeking or not seg.active or not spotter or now - self._peek_at < 0.35:
            return
        if gated:
            if self._early_barge or seg.length < 14 or not self.config.get("voice.early_barge", True) or not self.config.get("voice.barge_in", True):
                return
            mode = "barge"
        else:
            if (self._lit or seg.length < 8 or self.fsm.state != F.IDLE or self.fsm.window or not self.config.get("voice.local_wake", True)
                    or not spotter.available()):
                return
            mode = "light"
        self._peek_at, self._peeking = now, True
        pcm = b"".join(seg.frames)

        def work():
            try:
                if not spotter.peek(pcm):
                    return
                if mode == "barge":
                    with self.lock:
                        if self.segmenter.active:
                            self._early_barge = True
                    self.cancel_turn()
                    log.info("перебили по имени")
                else:
                    with self.lock:
                        if self.segmenter.active and self.fsm.state == F.IDLE and not self._lit:
                            self._lit = True
                            self.emit("hearing", True)
            finally:
                self._peeking = False

        threading.Thread(target=work, daemon=True).start()

    # ---------- распознавание ----------
    def stt_loop(self, stop):
        while not stop.is_set():
            try:
                ticket, segment = self.jobs.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self.handle_phrase(ticket, segment)
            except Exception:
                log.exception("обработка фразы")
                self.emit("chat", {"role": "error", "text": "Не получилось обработать фразу. Скажи ещё раз."})
                with self.lock:
                    if ticket.epoch == self.fsm.epoch and self.fsm.state in (F.IDLE, F.LISTENING, F.RECOGNIZING, F.DIALOG):
                        self.fsm.interrupt(self.clock(), "внутренняя ошибка")

    def gate_blocks(self, ticket, segment):
        """Локальный слух: фраза без «Джей» в облако не уходит. Не применяется в окне диалога, при диктовке и без модели."""
        spotter = self.spotter
        if not spotter or not self.config.get("voice.local_wake", True) or not spotter.available():
            return False
        if self.dictation and self.dictation.on:
            return False
        with self.lock:
            window = self.fsm.window
            if window and window.covers(ticket.started) and not ticket.barge:
                return False                              # разговор уже идёт, имя не требуется
        return not spotter.hears(segment.pcm)

    def handle_phrase(self, ticket, segment):
        if ticket.epoch != self.fsm.epoch:
            return
        if self.gate_blocks(ticket, segment):
            with self.lock:
                self.fsm.recognized(ticket, "", self.clock())          # снимает фразу с очереди, состояние не меняется
            if ticket.barge:
                self._duck(False)
            self._remember_phrase("(не отправлено: нет «Джей»)", "осталось на компьютере")
            return
        try:
            text = self.recognizer.transcribe(segment.pcm)
        except (ProviderError, ApiError, NetError, ValueError, KeyError) as e:
            if ticket.barge:
                self._duck(False)
            with self.lock:
                self.fsm.failed(ticket, self.clock())
            self._remember_phrase("—", "ошибка распознавания")
            self.report(e)
            return
        done = self.clock()
        stt_ms = int((done - segment.ended) * 1000)
        log.info("vad_end→stt %d мс", stt_ms)
        with self.lock:
            decision = self.fsm.recognized(ticket, text, done)
        accepted = decision.kind in ("query", "beep")
        if ticket.barge:
            self._duck(False)
            if accepted:
                self.emit("barge", None)
        dictating = bool(self.dictation and self.dictation.on and decision.kind == "ignore" and decision.reason == "нет обращения"
                         and not ticket.barge and (text or "").strip())
        self._remember_phrase(text or "(пусто)", "принято" if accepted else "диктовка" if dictating else f"проигнорировано: {decision.reason}")
        if dictating:
            self.dictation.type(text)
            return
        if ticket.barge and accepted:
            self.cancel_turn()
            if self.announcing:                                  # «Джей, стоп» останавливает и объявление, и сводку
                self.announcing.cancel()
        if decision.kind == "beep":
            if not self.segmenter.active:
                self.player.beep()
        elif decision.kind == "not_heard" and not self.announcing:
            self._speak_notice("Не расслышал.")
        elif decision.kind == "query":
            self.start_turn(decision.text, {"vad_end": segment.ended, "stt": done})

    def _remember_phrase(self, text, status):
        # проигнорированные реплики остаются только в памяти для отладки, в лог не пишутся
        self.phrases.appendleft({"text": text, "status": status, "time": time.strftime("%H:%M:%S")})
        self.emit("phrases", list(self.phrases))

    # ---------- ответ ----------
    def cancel_turn(self):
        token, self.turn = self.turn, None
        if token:
            token.cancel()
        if self.announcing:                                  # перебили напоминание или чтение сводки
            self.announcing.cancel()

    def start_turn(self, text, marks=None, quiet=False, done=None, fail=None):
        """quiet — фоновое задание: ни в чат, ни голосом, результат отдаётся в done(сырой текст ответа)."""
        self.cancel_turn()
        token = self.turn = CancelToken()
        if not quiet:
            self.user_turns += 1
            self.emit("chat", {"role": "user", "text": text})
        self.quiet_turn = token if quiet else None

        def work():
            try:
                self.run_turn(text, token, marks or {"stt": self.clock()}, quiet, done, fail)
            except Exception:
                log.exception("ход")
                with self.lock:
                    if self.turn is token:
                        self.turn = None
                        self.fsm.interrupt(self.clock(), "внутренняя ошибка")
                if quiet and fail:
                    fail()
            finally:
                if self.quiet_turn is token:
                    self.quiet_turn = None

        threading.Thread(target=work, daemon=True).start()

    def proactive(self, prompt, label, done=None, fail=None):
        """Фоновое задание от самого Джея (сводка, новости). Только если он сейчас свободен; иначе False."""
        with self.lock:
            if self.fsm.state != F.IDLE or self.fsm.pending or self.announcing or self.turn:
                return False
            self.fsm.direct(self.clock())
        self.start_turn(prompt, quiet=True, done=done, fail=fail)
        return True

    def speak_scripted(self, text):
        """Озвучить готовый текст как обычный ответ (оранжевый шар, состояние «говорю», окно диалога после)."""
        with self.lock:
            if self.fsm.state != F.IDLE or self.fsm.pending or self.announcing or self.turn:
                self.announce(text, chat=False)             # занят — скажет, когда освободится
                return False
            self.fsm.direct(self.clock())
            token = self.turn = CancelToken()
        last = [0.0]

        def touch():                                      # долгое чтение не должно упираться в аварийный таймаут состояния
            now = self.clock()
            if now - last[0] > 0.5:
                last[0] = now
                with self.lock:
                    self.fsm.touch(now)

        def started():
            if not token.cancelled:
                with self.lock:
                    self.fsm.audio_started(self.clock())

        def work():
            speech = Speech(self.voice, self.player, token, started, self._tts_failed, touch)
            vf = VoiceFilter()
            for s in vf.feed(text) + vf.finish():
                speech.say(s)
            speech.close()
            speech.wait()
            if token.cancelled:
                return
            with self.lock:
                mine = self.turn is token
                if mine:
                    self.turn = None
                    self.segmenter.reset()
                    self.fsm.finished(self.clock(), False)
            if mine:
                self.emit("answer_done", None)

        threading.Thread(target=work, daemon=True).start()
        return True

    def run_turn(self, text, token, marks, quiet=False, done=None, fail_cb=None):
        silent = quiet
        last_touch = [0.0]

        def touch():
            now = self.clock()
            if now - last_touch[0] > 0.5:
                last_touch[0] = now
                with self.lock:
                    self.fsm.touch(now)

        def started():
            self.tts_warned = False                       # звук снова пошёл: при следующем сбое предупредим заново
            marks.setdefault("first_audio", self.clock())
            if not token.cancelled:
                with self.lock:
                    self.fsm.audio_started(self.clock())
                self._timing(marks)

        speech = _Mute() if silent else Speech(self.voice, self.player, token, started, self._tts_failed, touch)
        vf = VoiceFilter()

        def on_text(chunk):
            if token.cancelled:
                return
            if chunk is None:
                touch()                                   # тихая сводка долго ищет без единого слова: таймаут не должен её сбрасывать
                for s in vf.tool_boundary():
                    speech.say(s)
                return
            if chunk.strip():
                marks.setdefault("first_token", self.clock())
            touch()
            sentences = vf.feed(chunk)
            if not quiet:
                self.emit("answer", {"text": vf.display})
                if not marks.get("rich") and ("```" in vf.raw or "|---" in vf.raw or "| ---" in vf.raw or vf.has_marker):
                    marks["rich"] = True
                    try:
                        self.on_rich()
                    except Exception:
                        log.exception("разворот чата")
            for s in sentences:
                speech.say(s)

        end = False
        result_failed, result_tools = [False], []
        try:
            def on_tool(name, start=True):
                touch()
                now = self.clock()
                if start:
                    marks.setdefault("_tool_t0", now)
                    marks["_tools_open"] = marks.get("_tools_open", 0) + 1
                elif marks.get("_tools_open"):
                    marks["_tools_open"] -= 1
                    if not marks["_tools_open"] and "_tool_t0" in marks:        # параллельные инструменты считаем один раз
                        marks["tools_ms"] = marks.get("tools_ms", 0) + int((now - marks.pop("_tool_t0")) * 1000)
                if not quiet:
                    self.emit("activity", ACTIVITY.get(name, "Выполняю…") if start else "")      # что именно сейчас делается: видно в строке состояния

            def filler():                                 # нейросеть думает долго: коротко даём понять, что запрос принят
                if token.cancelled or "first_token" in marks or quiet:
                    return
                self.emit("activity", "Секунду…")
                speech.say(pick(FILLERS, "filler"))

            timer = threading.Timer(FILLER_DELAY, filler)
            timer.daemon = True
            timer.start()
            try:
                result = self.brain.ask(text, on_text, token, on_tool=on_tool)
            finally:
                timer.cancel()
            end = result["end_dialog"] or bool(self.dictation and self.dictation.on)       # во время диктовки окно «без имени» не открываем
            result_tools = result["tools"]
            if not vf.raw.strip() and result["tools"] and not token.cancelled and set(result["tools"]) != {"end_dialog"}:
                on_text(acknowledge(result["tools"]))         # даже простая команда подтверждается словом: «Открываю», «Готово»
        except Exception as e:
            if not token.cancelled:
                if not isinstance(e, (ProviderError, ApiError, NetError)):
                    log.exception("ответ")
                message = human_error(e)
                log.warning("нейросеть: %s", message)
                if not quiet:                             # фоновое задание не сыпет ошибками в чат само по себе
                    self.emit("chat", {"role": "error", "text": message})
                end = True
                result_failed[0] = True
                speech.say(spoken_error(e))
        for s in vf.finish():
            speech.say(s)
        if vf.more_in_chat and not token.cancelled:
            speech.say("Остальное в чате.")
        if not quiet:
            self.emit("answer", {"text": vf.display})
        speech.close()
        speech.wait()
        if token.cancelled:
            if quiet and fail_cb:                         # фоновое задание сорвано: пусть можно будет повторить
                fail_cb()
            return
        failed = bool(result_failed[0])
        with self.lock:
            mine = self.turn is token
            if mine:
                self.turn = None
                self.segmenter.reset()
                self.fsm.finished(self.clock(), end or silent)
        if not mine:                                      # пока шёл ответ, начался другой ход: чужие события не шлём
            if quiet and fail_cb:
                fail_cb()
            return
        self.emit("answer_done", None)
        self.emit("turn", {"ok": not failed, "tools": list(result_tools), "silent": silent})
        if done and not failed:
            try:
                done(vf.raw)
            except Exception:
                log.exception("после ответа")
        elif quiet and fail_cb:
            fail_cb()

    def _timing(self, marks):
        def ms(a, b):
            return int((marks[b] - marks[a]) * 1000) if a in marks and b in marks else None

        row = {"vad_end→stt": ms("vad_end", "stt"), "stt→first_token": ms("stt", "first_token"),
               "first_token→first_audio": ms("first_token", "first_audio"),
               "всего": ms("vad_end" if "vad_end" in marks else "stt", "first_audio"),
               "инструменты": marks.get("tools_ms")}
        log.info("этапы, мс: %s", ", ".join(f"{k} {v}" for k, v in row.items() if v is not None))
        self.timings.appendleft(row)
        self.emit("timings", list(self.timings))

    def _tts_failed(self, error):
        if not self.tts_warned:
            self.tts_warned = True
            self.emit("chat", {"role": "error", "text": f"Озвучка не работает ({error}). Отвечаю текстом."})

    def report(self, error):
        """Ошибка распознавания: в чат и голосом, но не чаще раза в минуту."""
        message = human_error(error)
        now = self.clock()
        key = message[:60]
        if now - self._said_errors.get(key, -1e9) < 60:
            return
        self._said_errors[key] = now
        log.warning("распознавание: %s", message)
        self.emit("chat", {"role": "error", "text": message})
        if isinstance(error, (ApiError, NetError)) or "Нет ключа" in message:
            phrase = spoken_error(error)
        else:
            phrase = "Не могу распознать речь. Подробности на экране."
        self.announce(phrase, chat=False)

    # ---------- объявления (таймеры, короткие фразы) ----------
    def announce(self, text, chat=True, ack=None, remember=False):
        """ack вызывается, когда фраза озвучена; remember — добавить в память диалога, чтобы «отложи на пять минут» было понятно."""
        if chat:
            self.emit("chat", {"role": "jay", "text": text})
            self.emit("notice", "напоминание")
        self.notices.append((text, ack, remember))

    def _speak_notice(self, notice):
        text, ack, remember = notice if isinstance(notice, tuple) else (notice, None, False)
        token = CancelToken()
        self.announcing = token
        if remember:
            try:
                self.brain.note("(сработало напоминание)", text)
            except Exception:
                log.exception("напоминание не попало в память диалога")

        def work():
            try:
                speech = Speech(self.voice, self.player, token, on_error=self._tts_failed)
                speech.say(text)
                speech.close()
                speech.wait(25)
                if ack:
                    ack()                                      # даже если перебили: человек сам остановил, повторять каждую минуту не нужно
                if remember and not token.cancelled:
                    with self.lock:
                        self.fsm.open_dialog(self.clock())              # «отложи на пять минут» без имени сразу после напоминания
            except Exception:
                log.exception("озвучка объявления")
            finally:
                if self.announcing is token:             # флаг сбрасывается всегда, иначе сводки и таймеры замолчат
                    self.announcing = False

        threading.Thread(target=work, daemon=True).start()

    # ---------- управление ----------
    def stop_all(self, why="прерывание"):
        self.cancel_turn()
        if self.announcing:
            self.announcing.cancel()
        with self.lock:
            self.segmenter.reset()
            self.fsm.interrupt(self.clock(), why)
        self.emit("answer_done", None)

    def manual_listen(self):
        self.stop_all("вызов вручную")
        self.player.last_end = 0.0
        with self.lock:
            self.fsm.manual(self.clock())
        self.player.beep()

    def send_text(self, text):
        self.stop_all("текстовый запрос")
        with self.lock:
            self.fsm.direct(self.clock())
        self.start_turn(text)

    def tick(self):
        with self.lock:
            action = self.fsm.tick(self.clock())
        if action == "abort":
            self.cancel_turn()
            self.emit("chat", {"role": "error", "text": "Ответ занял слишком много времени, сбросил."})
            self.emit("answer_done", None)
        if getattr(self.player, "gain", 1.0) != 1.0 and self.clock() > self._duck_until:
            self._duck(False)
        if self.dictation and self.dictation.expired():
            self.announce("Диктовку выключил: давно не было слов.")
        if self.notices and not self.announcing and self.fsm.state in (F.IDLE, F.DIALOG) and not self.segmenter.speaking:
            self._speak_notice(self.notices.popleft())

    def tick_loop(self, stop):
        while not stop.wait(0.1):
            try:
                self.tick()
            except Exception:
                log.exception("tick")
