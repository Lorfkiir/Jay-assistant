"""Питание: выключить, перезагрузить, сон, блокировка. Сразу и без подтверждения (человек просит прямо),
а также «через 30 минут» и «когда закроется программа / закончится загрузка». Если в программе остались несохранённые
данные, Windows сама покажет своё предупреждение: принудительно приложения Джей не убивает."""
import logging
import threading
import time

log = logging.getLogger("power")

DONE = {"shutdown": "Выключаю компьютер.", "restart": "Перезагружаю.", "sleep": "Перевожу в сон.", "lock": "Заблокировал.",
        "signout": "Выхожу из системы.", "hibernate": "Гибернация."}
NAMES = {"shutdown": "выключу компьютер", "restart": "перезагружу компьютер", "sleep": "переведу в сон", "lock": "заблокирую компьютер",
         "signout": "выйду из системы", "hibernate": "отправлю в гибернацию"}


class PowerPlan:
    def __init__(self, backend, apps, notify=lambda text: None, sleep=time.sleep, clock=time.monotonic):
        self.backend, self.apps, self.notify, self.sleep, self.clock = backend, apps, notify, sleep, clock
        self._cancel = threading.Event()
        self._thread = None
        self.pending = ""                                   # что запланировано «после», для вопроса «что стоит на выключение»

    def _now(self, action):
        if action == "lock":
            self.backend.lock()
        elif action == "signout":
            self.backend.signout()
        else:
            self._abort_native()
            self.backend.power(action, 0)

    def _abort_native(self):
        """Прежний отложенный shutdown мешает новому («выключение уже идёт»): сначала снимаем его."""
        try:
            self.backend.power("cancel", 0)
        except Exception:
            pass

    def _stop_watch(self):
        self._cancel.set()
        self._cancel = threading.Event()
        self.pending = ""

    def status(self):
        return f"Запланировано: {self.pending}." if self.pending else "Ничего не запланировано."

    def run(self, action, delay_seconds=0, minutes=0, after=""):
        action = str(action or "").strip().lower()
        if action == "cancel":
            was = self.pending
            self._stop_watch()
            try:
                self.backend.power("cancel", 0)
            except Exception:
                pass
            return "Отменил: " + was + "." if was else "Отменил запланированное выключение."
        if action == "status":
            return self.status()
        if action not in DONE:
            return "Ошибка: action = shutdown, restart, sleep, lock, signout, hibernate, cancel, status."
        try:
            delay = max(0.0, float(delay_seconds or 0)) + max(0.0, float(minutes or 0)) * 60
        except (TypeError, ValueError):
            return "Ошибка: время числом."
        if str(after or "").strip():
            return self._after_app(action, str(after).strip(), delay)
        if delay <= 0:
            self._stop_watch()
            self._now(action)
            return DONE[action]
        delay = min(delay, 24 * 3600)
        self._stop_watch()
        self._abort_native()                              # прежнее «выключить через…» осталось бы жить внутри Windows
        if action in ("shutdown", "restart"):
            self._abort_native()
            self.backend.power(action, int(delay))            # встроенный таймер Windows: переживёт и перезапуск Джея
            self.pending = f"{NAMES[action]} через {self._human(delay)}"
        else:
            self._wait(delay, action, f"{NAMES[action]} через {self._human(delay)}", lambda: True)
        return f"Хорошо, {NAMES[action]} через {self._human(delay)}."

    @staticmethod
    def _human(sec):
        return f"{sec / 3600:.1f} ч".replace(".0", "") if sec >= 5400 else (f"{sec / 60:.0f} мин" if sec >= 90 else f"{sec:.0f} с")

    def _wait(self, delay, action, label, ready):
        cancel = self._cancel
        self.pending = label

        def work():
            end = self.clock() + delay
            while self.clock() < end:
                if cancel.wait(1):
                    return
            while not ready():
                if cancel.wait(5):
                    return
            if cancel.is_set():
                return
            self.pending = ""
            self.notify(DONE[action])
            self._now(action)

        self._thread = threading.Thread(target=work, daemon=True, name="power-wait")
        self._thread.start()

    def _after_app(self, action, name, delay):
        title, candidates = self.apps.processes_for(name)
        running = self.backend.processes()
        live = [p for p in candidates if p in running]
        if not live:
            return f"«{name}» сейчас не запущено, поэтому ждать нечего. Скажи, когда запустишь, или назови время."
        self._stop_watch()
        self._abort_native()
        cancel = self._cancel
        label = f"{NAMES[action]}, когда закроется {title or name}"
        self.pending = label

        def work():
            deadline = self.clock() + 12 * 3600
            gone = 0
            while self.clock() < deadline:
                if cancel.wait(5):
                    return
                try:
                    alive = any(p in self.backend.processes() for p in live)
                except Exception:
                    continue
                gone = 0 if alive else gone + 1
                if gone >= 2:                              # два раза подряд не видно: программа точно закрыта (а не мигнула)
                    break
            else:
                self.pending = ""
                return
            if delay:
                if cancel.wait(delay):
                    return
            if cancel.is_set():
                return
            self.pending = ""
            self.notify(DONE[action])
            self._now(action)

        self._thread = threading.Thread(target=work, daemon=True, name="power-after")
        self._thread.start()
        return f"Хорошо, {label}."
