"""Точка входа Jay."""
import json
import logging
import os
import random
import shutil
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import log as logsetup  # noqa: E402

logsetup.setup()

from api import Api  # noqa: E402
from brain import Brain  # noqa: E402
from fastpath import FastPath  # noqa: E402
from tools.device import Device  # noqa: E402
from updater import Updater  # noqa: E402
from briefing import Briefing  # noqa: E402
from bridge import Bridge  # noqa: E402
from controller import Controller  # noqa: E402
from core import paths  # noqa: E402
from core.config import Config  # noqa: E402
from core.keys import KeyStore  # noqa: E402
from core.memory import Memory  # noqa: E402
from core.net import Net  # noqa: E402
from core.util import IS_WINDOWS  # noqa: E402
from core.scanner import Catalog  # noqa: E402
from providers.stt import Recognizer  # noqa: E402
from system_win import Hotkeys, SingleInstance, Tray, set_autostart  # noqa: E402
from tools import setup as toolsetup  # noqa: E402
from tools.info import Info  # noqa: E402
from tools.timers import Timers  # noqa: E402
from voice import sounds  # noqa: E402
from voice.mic import Microphone  # noqa: E402
from voice.player import Player  # noqa: E402
from voice.tts import Engine  # noqa: E402
from voice.vad import Vad  # noqa: E402

log = logging.getLogger("app")


class App:
    def __init__(self):
        self.stop = threading.Event()
        self.quitting = False
        self.window = None
        self.mic_status = {"ok": False, "text": "Запуск…"}
        self.config, self.keys, self.memory, self.catalog = Config(), KeyStore(), Memory(), Catalog()
        from providers.catalog import SERVICES

        if self.config.get("provider") not in SERVICES or not SERVICES[self.config.get("provider")].chat:          # старые настройки (убранные сервисы) — на Gemini
            self.config.set("provider", "gemini")
            self.config.set("model", "")
        if self.config.get("stt_provider", "auto") not in ("auto", "gemini", "openai", "deepgram"):
            self.config.set("stt_provider", "auto")
        self.net = Net(lambda: self.config.get("proxy", ""))
        from core.tunnel import Tunnel

        # Личный туннель по VPN-подписке: через него идёт только трафик Джея, весь остальной компьютер не затрагивается.
        self.tunnel = Tunnel(
            self.config, self.keys,
            fetch=lambda url, agent: self.net.get_bytes("vpnsub", url, timeout=15, headers={"User-Agent": agent}, limit=5_000_000).decode("utf-8", "replace"),
            emit=lambda kind, data: self.bridge.emit(kind, data),
            request=lambda url: self.net.get_bytes("vpnbin", url, timeout=120))
        self.net.tunnel = self.tunnel
        self.tunnel.retire = self.net.drop_routes
        self.bridge = Bridge()
        self.player = Player()
        self.voice = Engine(self.config, self.net, keys=self.keys)
        self.timers = Timers(lambda text, ident=None: self.controller.announce(
            text, ack=(lambda: self.timers.ack(ident)) if ident else None, remember=True))
        self.hidden = False
        if self.config.get("window_ui") != 2:                 # окно стало крупнее: прежний сохранённый размер один раз сбрасываем
            self.config.set("window", {})
            self.config.set("window_ui", 2)
        from tools.cleanup import Cleaner

        self.cleaner = Cleaner(show=self.show_cleanup, event=lambda ev: self.emit("cleanup", ev), workdir=str(paths.DATA),
                               turns=lambda: getattr(getattr(self, "controller", None), "user_turns", 0))
        self.cleaner.done_callbacks.append(lambda text: self.controller.announce(text, chat=False))
        from tools import win
        from tools.dictation import Dictation
        from tools.security import Security

        self.dictation = Dictation(win, emit=lambda name, data: self.emit(name, data))

        from tools.defender import DefenderJob

        turns = lambda: getattr(getattr(self, "controller", None), "user_turns", 0)  # noqa: E731
        self.defender = DefenderJob(
            Security._find_mpcmd, emit=self.emit_secjob,
            announce=lambda text: self.controller.announce(text, remember=True), state_path=paths.DATA / "defender_job.json", turns=turns)
        self.security = Security(show=self.show_card, report_path=paths.DATA / "security_report.txt", turns=turns, job=self.defender)
        self.info = Info(self.net, self.config, show=self.show_card)
        from core.scenarios import Scenarios
        from proactive import Proactive

        self.scenarios = Scenarios(self.config)
        self.proactive = Proactive(
            self.config, self.memory, lambda text, remember=False: self.controller.announce(text, remember=remember),
            timers=self.timers, battery=win.battery if IS_WINDOWS else (lambda: (None, True)), disk=lambda: shutil.disk_usage("C:\\" if IS_WINDOWS else "/"),
            busy=win.fullscreen_active if IS_WINDOWS else (lambda: False), present=self.user_present,
            running=lambda: {p.lower() for p in (win.processes() if IS_WINDOWS else [])})
        self.device = Device()
        from core.stats import Stats
        from tools.pcinfo import PC

        self.stats = Stats()
        from core.watching import Watching
        self.watching = Watching()
        self.pc = PC(self.device, self.stats, self.memory)
        from core.home import Home
        from core.server import Server

        self.server, self.home = Server(self.config, turns=turns), Home(self.keys)
        registry = toolsetup.build(self.config, self.net, self.memory, self.catalog, self.timers,
                                   self.info, tunnel=self.tunnel, server=self.server, home=self.home, jay_window=self.jay_window, cleaner=self.cleaner, security=self.security, dictation=self.dictation,
                                   scenarios=self.scenarios, proactive=self.proactive, turns=turns, device=self.device, watching=self.watching, briefing=lambda: getattr(self, "briefing", None),
                                   pc=lambda: self.pc, open_panel=self.open_panel,
                                   chat=lambda text: self.emit("chat", {"role": "jay", "text": text}), show_card=self.show_card)
        registry.observers.append(lambda name, kw, result: self.stats.tool(name)
                                  if self.config.get("stats.track", True) and not result.startswith("Ошибка") else None)
        self.brain = Brain(self.net, self.config, self.keys, registry, self.memory, context=self.screen_context)
        self.brain.fast = FastPath(self.catalog, self.config)
        self.brain.fast.scenarios = self.scenarios
        self.brain.scenario_names = self.scenarios.names
        self.brain.device_line = self.device.line
        from api import _version

        self.started = time.monotonic()
        self.updater = Updater(self.net, self.config, _version())
        vad = Vad(self.config.get("voice.vad_mode", 2), self.config.get("voice.sensitivity", 50))
        self.vad = vad
        self.controller = Controller(self.config, self.brain, Recognizer(self.net, self.config, self.keys),
                                     self.voice, self.player, vad, self.emit)
        self.controller.dictation = self.dictation
        from voice.spotter import Spotter, grammar_words

        self.spotter = self.controller.spotter = Spotter(grammar_words(self.controller.fsm.wake.variants))
        from tools.web import Web

        self.briefing = Briefing(self.config, self.memory, self.controller.proactive, present=self.user_present,
                                 ready=lambda: bool(self.keys.get(self.config.get("provider", "gemini"))),
                                 deliver=self.deliver_briefing, images=Web(self.net).image,
                                 fields=lambda crypto: self.info.briefing_fields(self.config.get("city", ""), "BTC,ETH,TON,SOL" if crypto else ""))
        # микрофон всегда общий: Джей слушает и во время игры или звонка, устройство не отдаётся другой программе
        self.mic = Microphone(lambda: self.config.get("voice.input_device", ""), self.controller.on_frame,
                              self.on_mic, lambda: self.player.active == 0)
        listen = self.controller.manual_listen

        def manual_listen():                            # кнопка, трей или горячая клавиша: человек зовёт Джея сам
            self.mic.force()
            listen()
        self.controller.manual_listen = manual_listen
        self.tray = Tray(self.show, self.controller.manual_listen, self.quit)
        self.hotkeys = Hotkeys(self.controller.manual_listen, self.controller.stop_all,
                               str(self.config.get("voice.hotkey", "ctrl+alt+j") or ""))
        self.controller.on_busy = self.hotkeys.busy
        self.controller.on_rich = lambda: (self.reveal(), self.fit_window("card"))

    def apply_icon(self):
        from system_win import set_window_icon
        from tools import win

        for _ in range(10):                                  # окно может появиться чуть позже события
            if set_window_icon(win.own_window(paths.APP_TITLE)):
                return
            time.sleep(0.5)

    def user_present(self):
        """Сводку не читаем в пустую комнату: человек должен недавно трогать мышь или клавиатуру."""
        from core.util import IS_WINDOWS

        if not IS_WINDOWS:
            return True
        try:
            from tools import win

            return win.user_idle_seconds() < 600
        except Exception:
            return True

    def download_proxy(self) -> str:
        """Прокси для скачивания моделей и голосов (они качаются отдельной библиотекой): туннель, если он готов, иначе прокси из настроек."""
        from core.net import normalize_proxy

        if self.tunnel.enabled and self.tunnel.wait_ready(5):
            route = self.tunnel.route()
            if route:
                return route
        raw = str(self.config.get("proxy", "") or "").strip()
        return normalize_proxy(raw) if raw else ""

    def fetch_wake_model(self):
        """Скачивание офлайн-модели слуха на «Джей» в фоне; прогресс и итог уходят в окно событием wake_dl."""
        from voice import spotter

        if getattr(self, "_wake_dl", None) and self._wake_dl.is_alive():
            return
        emit = self.bridge.emit

        def work():
            last = [-1]

            def progress(done, total):
                pct = int(done * 100 / total) if total else 0
                if pct != last[0]:
                    last[0] = pct
                    emit("wake_dl", {"percent": pct})

            try:
                if not spotter.installed():
                    spotter.download(proxy=self.download_proxy(), progress=progress)
                if not spotter.package_available():
                    raise RuntimeError("не установлен пакет vosk: запусти установщик Джея ещё раз")
                self.spotter.failed = False
                self.spotter.ready.clear()
                self.spotter.load()
                emit("wake_dl", {"done": True})
            except Exception as e:
                log.warning("модель слуха: %s", e)
                emit("wake_dl", {"error": str(e)[:200]})

        self._wake_dl = threading.Thread(target=work, daemon=True, name="wake-download")
        self._wake_dl.start()

    def emit_secjob(self, ev):
        """Карточка проверки Защитником в чате: прогресс, время, кнопка «Остановить»."""
        self.emit("secjob", ev)
        if ev.get("state") == "running" and not getattr(self, "_job_shown", None) == ev.get("id"):
            self._job_shown = ev.get("id")
            self.reveal()
            self.fit_window("scan")

    def show_cleanup(self, card):
        """Карточка очистки: всегда в чат и с раскрытием окна (нужна кнопка), даже во время фонового задания."""
        self.emit("card", card)
        self.reveal()
        self.fit_window("scan")

    def open_panel(self, name):
        """Голосовая просьба «покажи мой пк»: окно открывается сразу на нужном разделе."""
        self.emit("panel", name)
        self.reveal()

    def stats_loop(self, stop):
        """Раз в полминуты: если человек за компьютером, записать, в какой программе он работает (только имя программы)."""
        from core.stats import STEP

        while not stop.wait(STEP):
            if not IS_WINDOWS or not self.config.get("stats.track", True):
                continue
            try:
                from tools import win

                idle = win.user_idle_seconds()
                proc = win.foreground_process()
                if idle < 120:
                    self.stats.tick(proc)
                if idle < 120 or (self.watching.current is not None and idle < 4 * 3600):    # фильм смотрят, не трогая мышь
                    self.watch_video(proc, win)
            except Exception:
                log.exception("статистика")
        self.stats.flush()
        self.watching.flush()

    def watch_video(self, proc, win):
        """Для «продолжи фильм»: если на переднем плане браузер, передать заголовок окна журналу просмотров."""
        from tools.tabs import BROWSERS

        if str(proc or "").lower().removesuffix(".exe") not in BROWSERS:
            return
        title = win.foreground_title()
        self.watching.observe_window(title)

    def show_card(self, card):
        """Карточка в чат по ходу обычного ответа (погода, курсы, подборка). Для фоновых заданий их собирает сама сводка."""
        if self.controller.quiet_turn is not None:
            return
        self.emit("card", {**card, "kind": "answer"})
        self.reveal()
        self.fit_window("card")

    def deliver_briefing(self, p):
        """Сводка готова: карточка в чат, окно открывается, Джей говорит «Ваша сводка готова» и читает."""
        if p.get("card"):
            self.emit("card", {**p["card"], "label": p["card"].get("label") or p["label"], "kind": p["kind"]})
            self.fit_window("briefing")
        else:
            self.emit("chat", {"role": "jay", "text": p["text"]})
        self.emit("notice", p["label"])
        if p.get("speak"):
            if p["kind"] == "morning":
                # не читаем сразу: сперва спрашиваем, и по «да» читаем, по «нет» оставляем в чате
                self.reveal()
                self.brain.offer = {"until": time.monotonic() + 150, "yes": p.get("voice", "") or "Она в чате.",
                                    "no": random.choice(("Хорошо, она будет в чате.", "Как скажете, она в чате.", "Ладно, сводка ждёт в чате."))}
                self.controller.speak_scripted(random.choice(("Ваша сводка готова. Интересно?", "Сводка на сегодня готова. Прочитать?",
                                                              "Я собрал сводку. Интересно послушать?")))
            else:
                self.reveal()
                self.controller.speak_scripted(("Свежие новости. " + p.get("voice", "")).strip())

    # размеры (логические пиксели), под которые окно растёт, когда в чат приходит оформленное содержимое
    FIT = {"card": (500, 700), "briefing": (560, 800), "scan": (540, 760)}

    def fit_window(self, kind_or_width, height=0):
        """Растянуть окно под содержимое. Только вверх и не из трея; ошибки не мешают работе."""
        try:
            frame = getattr(self, "frame", None)
            if not frame or self.hidden:
                return False
            w, h = self.FIT.get(kind_or_width, (kind_or_width, height)) if isinstance(kind_or_width, str) else (kind_or_width, height)
            return frame.fit(w, h)
        except Exception:
            log.exception("размер окна")
            return False

    def reveal(self):
        """Показать окно Джея из трея, но не поверх игры или видео на весь экран."""
        from core.util import IS_WINDOWS

        if not self.window or not self.hidden:
            return
        if IS_WINDOWS:
            try:
                from tools import win

                if win.fullscreen_active():
                    return
            except Exception:
                log.exception("проверка полноэкранного окна")
        self.show()

    def screen_context(self):
        """Открытые окна: помогают понять «это окно», «браузер», «музыка»."""
        from core.util import IS_WINDOWS

        if not IS_WINDOWS:
            return ""
        from tools import win

        items = win.windows()[:12]
        if not items:
            return ""
        try:
            screens = len(win.work_areas())
        except Exception:
            screens = 1
        return f"мониторов: {screens}; активно: " + items[0][1][:60] + " (" + items[0][2] + "); открыты: " + "; ".join(
            f"{t[:40]} ({p})" for _, t, p in items[1:])

    # -- окно Джея
    FULL_W, FULL_H = 480, 700

    def jay_window(self, action):
        if not self.window:
            return "Окно ещё не готово."
        if action in ("mini", "hide"):             # «свернись» и «скройся»: окно уходит в трей
            self.hide()
            return "Скрылся. Открыть можно из трея."
        if action == "expand":
            self.show()
            return "Развернулся."
        if action == "keep":                       # после команд над окнами: Джей остаётся на виду
            if self.config.get("on_top"):
                self.window.show()
                self.topmost(True)
            return "ok"
        if action in ("on_top", "not_on_top"):
            self.config.set("on_top", action == "on_top")
            self.window.on_top = action == "on_top"
            self.topmost(action == "on_top")
            return "Теперь окно поверх всех." if action == "on_top" else "Окно снова обычное."
        return "Ошибка: action = hide, expand, on_top, not_on_top."

    def make_frame(self):
        from core.util import IS_WINDOWS
        from winframe import Frame, WebviewBackend, WindowsBackend

        backend = WindowsBackend(paths.APP_TITLE, self.window) if IS_WINDOWS else WebviewBackend(self.window)
        return Frame(backend, self.config, (self.FULL_W, self.FULL_H))

    def topmost(self, enable):
        from core.util import IS_WINDOWS

        if IS_WINDOWS:
            try:
                from tools import win

                win.set_topmost(paths.APP_TITLE, bool(enable))
            except Exception:
                log.exception("поверх всех окон")

    def set_turbo(self, on):
        """Турборежим: всё лишнее выключено ради скорости. Настройки хранятся как есть, поэтому после выключения всё возвращается."""
        on = bool(on)
        self.config.set("turbo", on)
        self.brain.reset()                          # короткий промпт без экрана и украшений
        if not on:
            threading.Thread(target=self.voice.warm, daemon=True, name="tts-warm").start()
        return on

    def emit(self, kind, data):
        self.bridge.emit(kind, data)
        if kind == "state":
            self.tray.update(data, "" if self.mic_status["ok"] else "микрофон недоступен")

    def on_mic(self, ok, text):
        changed = ok != self.mic_status["ok"]
        self.mic_status = {"ok": ok, "text": text}
        self.bridge.emit("mic", self.mic_status)
        self.tray.update(self.controller.fsm.state, "" if ok else "микрофон недоступен")
        if ok and changed:
            self.controller.start_calibration()

    @staticmethod
    def clean_key(value):
        """Ключ из буфера: без пробелов, переносов и кавычек. Если остались не латинские символы, это не ключ (частая ошибка: вставили не то)."""
        key = "".join(str(value or "").split()).strip("\"'«»`")
        if key and not (key.isascii() and key.isprintable()):
            raise ValueError("В ключе есть недопустимые символы (русские буквы или лишние знаки). Скопируй ключ из кабинета сервиса заново.")
        return key

    def apply_settings(self, data):
        if not isinstance(data, dict):
            raise ValueError("Настройки пришли в неверном виде. Закрой окно настроек и открой снова.")
        for name in ("key", "stt_key", "gemini_key"):
            if name in data:
                data[name] = self.clean_key(data[name])
        provider = data.get("provider") or self.config.get("provider")
        context_fields = ("provider", "model", "city", "user_name", "proxy")
        before = tuple(self.config.get(f, "") for f in context_fields)
        for field in ("provider", "model", "proxy", "stt_provider", "city", "user_name"):
            if field in data:
                self.config.set(field, "" if data[field] is None else str(data[field]).strip())
        if data.get("key"):
            self.keys.set(provider, data["key"])
        stt = self.config.get("stt_provider", "auto")
        if data.get("stt_key") and stt != "auto":
            self.keys.set(stt, data["stt_key"])
        if data.get("gemini_key"):
            self.keys.set("gemini", data["gemini_key"])
        for name, value in (("provider", data.get("key")), ("gemini", data.get("gemini_key"))):
            if value and not self.keys.get(provider if name == "provider" else name):          # записали, а прочитать не выходит: скажем сразу, а не «ключ сохранён»
                raise ValueError("Ключ не удалось сохранить: Windows не дал его зашифровать. Запусти Джея от обычного пользователя и попробуй ещё раз.")
        if "autostart" in data:
            self.config.set("autostart", bool(data["autostart"]))
            try:
                set_autostart(bool(data["autostart"]))
            except Exception:                      # реестр недоступен: остальные настройки всё равно применяем
                log.exception("автозапуск")
        if "briefing" in data and isinstance(data["briefing"], dict):
            b = data["briefing"]
            if "enabled" in b:
                self.config.set("briefing.enabled", bool(b["enabled"]))
            if "speak" in b:
                self.config.set("briefing.speak", bool(b["speak"]))
            if "crypto" in b:
                self.config.set("briefing.crypto", bool(b["crypto"]))
            if str(b.get("time", "")).count(":") == 1:
                self.config.set("briefing.time", str(b["time"])[:5])
            if "news_hours" in b:
                try:
                    hours = int(b.get("news_hours") or 0)
                except (TypeError, ValueError):
                    hours = 0
                self.config.set("briefing.news_hours", max(0, min(24, hours)))
        if isinstance(data.get("stats"), dict) and "track" in data["stats"]:
            self.config.set("stats.track", bool(data["stats"]["track"]))
        if isinstance(data.get("proactive"), dict):
            p = data["proactive"]
            was_on = bool(self.config.get("proactive.enabled", True))
            for name in ("enabled", "battery", "disk", "habits"):
                if name in p:
                    self.config.set("proactive." + name, bool(p[name]))
            evening = str(p.get("evening", "") or "").strip()
            if evening == "" or (len(evening) == 5 and evening[2] == ":" and evening[:2].isdigit() and evening[3:].isdigit()):
                self.config.set("proactive.evening", evening)
            if p.get("enabled") and not was_on:
                self.proactive.set_enabled(True)               # включили заново: снимаем и «молчи до завтра»
            self.mic.force(0.0)
            self.mic._wake.set()
        if "local_wake" in data:
            self.config.set("voice.local_wake", bool(data["local_wake"]))
        if "voice_interrupt" in data:
            self.config.set("voice.barge_in", bool(data["voice_interrupt"]))
        if "sensitivity" in data:
            try:
                level = int(float(data["sensitivity"]))
            except (TypeError, ValueError):
                level = self.vad.sensitivity
            self.vad.sensitivity = max(0, min(100, level))
            self.config.set("voice.sensitivity", self.vad.sensitivity)
        if "on_top" in data:
            self.jay_window("on_top" if data["on_top"] else "not_on_top")
        if "hotkey" in data:
            from system_win import parse_combo

            combo = str(data["hotkey"] or "").strip().lower().replace(" ", "")
            if combo and not parse_combo(combo):
                raise ValueError("Сочетание клавиш не разобрать. Пример: ctrl+alt+j (обязательно с Ctrl, Alt, Shift или Win).")
            self.config.set("voice.hotkey", combo)
            self.hotkeys.rebind(combo)
        import re as _re

        if data.get("tts_rate") and _re.fullmatch(r"[+-]\d{1,3}%", str(data["tts_rate"]).strip()):      # мусор вроде «быстро» ломал бы синтез
            self.config.set("voice.tts_rate", str(data["tts_rate"]).strip())
        if data.get("tts_engine") in ("piper", "gemini", "edge", "silero"):
            self.config.set("voice.tts_engine", data["tts_engine"])
            from voice.edge import VOICES as _EV

            from voice.silero import SPEAKERS as _SV

            if data.get("silero_voice") in {i for i, _ in _SV}:
                self.config.set("voice.silero_voice", data["silero_voice"])
            if data.get("edge_voice") in {i for i, _ in _EV}:
                self.config.set("voice.edge_voice", data["edge_voice"])
            if data.get("gemini_voice"):
                self.config.set("voice.gemini_voice", str(data["gemini_voice"]))
            threading.Thread(target=self.voice.warm, daemon=True, name="tts-warm").start()   # первая фраза без рукопожатия
        if "input_device" in data and data["input_device"] != self.config.get("voice.input_device", ""):
            self.config.set("voice.input_device", data["input_device"])
            self.mic.restart()
        if before != tuple(self.config.get(f, "") for f in context_fields) or data.get("key"):
            self.brain.reset()                                      # контекст разговора сбрасываем только если поменялось то, от чего он зависит
            threading.Thread(target=self.brain.warm, daemon=True).start()

    def show(self):
        if self.window:
            self.hidden = False
            self.window.show()
            self.window.restore()

    def hide(self):
        if self.window:
            self.hidden = True
            self.window.hide()

    def quit(self):
        self.quitting = True
        self.stop.set()
        self.controller.stop_all("выход")
        self.tray.stop()
        if self.window:
            self.window.destroy()

    def update_check(self, manual=False):
        """Проверка и скачивание обновления. Ничего не ставит: установка только по кнопке."""
        state = self.updater.check()
        if state["status"] == "available":
            state = self.updater.download()
        if state["status"] in ("ready", "error") or manual:
            self.emit("update", state)
        return state

    @staticmethod
    def _after(seconds, fn):
        """Отложенный вызов в демоническом потоке: не держит процесс при закрытии (раньше обычный Timer мешал выйти до 25 секунд)."""
        timer = threading.Timer(seconds, fn)
        timer.daemon = True
        timer.start()
        return timer

    def update_install(self):
        if not self.updater.install(os.getpid(), ["--tray"] if self.hidden else []):
            return False
        self._after(0.6, self.quit)                        # скрипт замены ждёт, пока Джей закроется
        killer = threading.Timer(8.0, lambda: os._exit(0))             # если что-то держит процесс, закрываем жёстко
        killer.daemon = True
        killer.start()
        return True

    def update_loop(self, stop):
        """Через несколько секунд после запуска (как только есть интернет) и потом раз в 3 часа: проверить, скачать, установить."""
        if stop.wait(6):
            return
        misses = 0
        while not stop.is_set():
            wait = 3 * 3600
            if self.updater.repo() and self.config.get("update.check", True):
                try:
                    state = self.update_check()
                    if state["status"] == "error" and misses < 6:
                        misses += 1
                        wait = 30 * misses                              # интернета может ещё не быть: пробуем чаще
                    elif state["status"] == "ready" and self.auto_update_ok(state["version"]):
                        if self.update_quiet_moment():
                            if self.update_install():
                                return
                            log.warning("помощник замены обновления не запустился")
                            wait = 3600                                  # не вышло: тихо повторим позже, цикл не умирает
                        else:
                            wait = 600                                       # Джей занят разговором: попробуем через 10 минут
                except Exception:
                    log.exception("проверка обновления")
            if stop.wait(wait):
                return

    def update_quiet_moment(self) -> bool:
        """Перезапуск незаметен только когда Джей не занят разговором и человек не в полноэкранном приложении (игра, фильм)."""
        if self.controller.fsm.state not in ("IDLE",) and time.monotonic() - self.started >= 120:
            return False
        try:
            from tools import win

            return not win.fullscreen_active()
        except Exception:
            return True

    def auto_update_ok(self, version):
        """Сам ставим, если включено и эта версия не ломалась трижды подряд (один сбой бывает из-за антивируса, поэтому пробуем ещё)."""
        if not self.config.get("update.auto", True):
            return False
        return self.config.get("update.failed", "") != version or int(self.config.get("update.fail_count", 0) or 0) < 3

    def announce_update(self):
        """Итог прошлой замены: молчим, пока всё хорошо; говорим, только если обновление не получается трижды подряд."""
        self.updater.settle()
        note = self.config.get("update.notify", "")
        if note:
            self.config.set("update.notify", "")
            self.emit("chat", {"role": "error", "text": note})

    def mark_started(self):
        """Отметка «новая версия дошла до работы»: по ней помощник обновления понимает, что откат не нужен."""
        try:
            (paths.DATA / "started.json").write_text(json.dumps({"version": self.updater.version, "time": time.time()}), encoding="utf-8")
        except OSError:
            log.warning("не удалось записать started.json")

    def background(self):
        self.mark_started()
        self.tunnel.start()                                            # раньше всего остального: первые запросы уже должны идти через него
        threads = [(self.mic.run, self.stop), (self.controller.stt_loop, self.stop),
                   (self.controller.tick_loop, self.stop), (self.timers.loop, self.stop), (self.briefing.loop, self.stop), (self.proactive.loop, self.stop),
                   (self.brain.keep_warm, self.stop), (self.update_loop, self.stop), (self.stats_loop, self.stop), (self.controller.recognizer.keep_warm, self.stop), (self.bridge.pump, self.stop)]
        for target, arg in threads:
            threading.Thread(target=target, args=(arg,), daemon=True, name=target.__name__).start()

        def prepare():
            sounds.generate()
            self.catalog.scan()
            self.voice.warm()
            self.voice.prepare_cache()

        threading.Thread(target=prepare, daemon=True).start()
        if self.config.get("voice.local_wake", True):                  # слух на «Джей»: загрузить модель или тихо докачать её
            if self.spotter.available():
                threading.Thread(target=self.spotter.load, daemon=True, name="spotter-load").start()
            else:
                self._after(20, self.fetch_wake_model)        # не мешаем запуску
        self.hotkeys.start()
        self._after(8, self.announce_update)
        self._after(25, self.device.refresh)

    def run(self, hidden=False):
        import webview

        self.hidden = hidden
        if self.config.get("autostart", True):
            try:
                set_autostart(True)                # путь и значение обновляются при каждом запуске
            except Exception:
                log.exception("автозапуск")
        self.window = webview.create_window(
            paths.APP_TITLE, str(paths.APP_DIR / "ui" / "index.html"), js_api=Api(self), width=self.FULL_W,
            height=self.FULL_H, min_size=(340, 420), frameless=True, easy_drag=False,
            hidden=hidden, on_top=bool(self.config.get("on_top")))
        self.bridge.window = self.window
        self.frame = self.make_frame()
        self.window.events.shown += lambda: threading.Thread(target=self.frame.restore, daemon=True).start()
        self.window.events.shown += lambda: threading.Thread(target=self.apply_icon, daemon=True).start()

        def closing():
            if self.quitting:
                return True
            self.hide()
            return False

        self.window.events.closing += closing
        self.tray.start()
        self.background()
        if not self.keys.get(self.config.get("provider", "gemini")):
            self.bridge.emit("chat", {"role": "error",
                                      "text": "Нет ключа API. Открой настройки (шестерёнка) и вставь ключ."})
        try:
            from voice import piper

            engine = self.config.get("voice.tts_engine", "edge")
            gemini_voice = engine in ("edge", "silero") or (engine == "gemini" and bool(self.keys.get("gemini")))
            if not piper.installed() and not gemini_voice:         # есть Gemini-голос с ключом — молчать нечего
                self.bridge.emit("chat", {"role": "error", "text": "Голос не готов: пока Джей отвечает только текстом. "
                                          "Настройки → Голос → «Скачать»."})
        except Exception:
            log.exception("проверка голоса")
        webview.start(private_mode=False, storage_path=str(paths.DATA / "webview"))
        self.stop.set()
        self.tray.stop()
        self.tunnel.stop()
        self.net.close()


def main():
    from system_win import enable_dpi_awareness

    enable_dpi_awareness()
    instance = SingleInstance()
    if not instance.first:
        instance.signal()
        return
    try:
        import bootupdate

        if bootupdate.run(sys.argv):               # новая версия есть: помощник заменит программу и запустит её сам
            return
        app = App()
        instance.watch(app.show, app.stop)
        app.run(hidden="--tray" in sys.argv)
    except Exception:
        log.exception("запуск не удался")
        from core.util import IS_WINDOWS

        if IS_WINDOWS:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, f"Jay не запустился. Подробности: {paths.LOGS / 'jay.log'}",
                                             paths.APP_TITLE, 0x10)


if __name__ == "__main__":
    main()
