"""Джей сам подсказывает по делу: разряжается ноутбук, кончается место, вечерний итог, привычный запуск.
Редко и тихо: у каждой подсказки свой интервал, в играх и при простое молчит, «не напоминай» выключает на время или совсем.
Всё считается локально и без нейросети: это не понимание речи, а проверка датчиков."""
import datetime
import logging
import shutil
import time

from core import paths
from core.util import read_json, write_json

log = logging.getLogger("proactive")

DEFAULTS = {"enabled": True, "battery": True, "disk": True, "habits": True, "evening": ""}
BATTERY_LEVELS = (15, 7)                 # на каком проценте предупредить (по разу на уровень за разряд)
DISK_MIN_GB, DISK_MIN_PCT = 15, 8
HABIT_MIN = 4                            # сколько раз надо запустить программу в это время, чтобы это стало привычкой


def human_gb(n):
    return f"{n / 2**30:.0f} ГБ"


class Proactive:
    def __init__(self, config, memory, announce, timers=None, path=None, battery=None, disk=None, busy=None,
                 present=lambda: True, running=None, clock=time.time, now=datetime.datetime.now):
        self.config, self.memory, self.announce, self.timers = config, memory, announce, timers
        self.path = path or paths.DATA / "proactive.json"
        self.battery = battery or (lambda: (None, True))
        self.disk = disk or (lambda: shutil.disk_usage("/"))
        self.busy = busy or (lambda: False)            # полноэкранное окно: игра или фильм
        self.present = present
        self.running = running or (lambda: set())      # имена запущенных процессов в нижнем регистре
        self.clock, self.now = clock, now
        self.state = read_json(self.path, {})
        for key in ("mute_until", "battery_level", "disk_day", "evening_day", "habit_day"):
            self.state.setdefault(key, 0 if key in ("mute_until", "battery_level") else "")

    # -- настройки
    def opt(self, name):
        cfg = self.config.get("proactive", {}) or {}
        return cfg.get(name, DEFAULTS[name])

    def _save(self):
        try:
            write_json(self.path, self.state)
        except Exception:
            log.exception("proactive save")

    def muted(self):
        return self.clock() < float(self.state.get("mute_until") or 0)

    def mute(self, hours):
        """Не напоминать N часов. 0 - снять паузу."""
        hours = max(0.0, min(float(hours), 24 * 14))
        self.state["mute_until"] = self.clock() + hours * 3600 if hours else 0
        self._save()
        return self.state["mute_until"]

    def set_enabled(self, on):
        self.config.set("proactive.enabled", bool(on))
        self.state["mute_until"] = 0
        self._save()

    # -- проверки: каждая возвращает (текст, запомнить в диалоге) или None
    def check_battery(self):
        if not self.opt("battery"):
            return None
        pct, plugged = self.battery()
        if pct is None:
            return None
        if plugged or pct > BATTERY_LEVELS[0]:
            self.state["battery_level"] = 0           # снова зарядили - в следующий разряд предупредим заново
            return None
        level = BATTERY_LEVELS[1] if pct <= BATTERY_LEVELS[1] else BATTERY_LEVELS[0]
        done = int(self.state.get("battery_level") or 0)
        if done and done <= level:
            return None
        self.state["battery_level"] = level
        return (f"Заряд {pct} процентов, ноутбук не на зарядке. Подключи, пока не села." if pct > 8
                else f"Осталось {pct} процентов заряда. Лучше подключить зарядку сейчас."), False

    def check_disk(self):
        if not self.opt("disk"):
            return None
        today = self.now().strftime("%Y-%m-%d")
        if self.state.get("disk_day") == today:
            return None
        total, _, free = self.disk()
        if total <= 0 or (free > DISK_MIN_GB * 2**30 and free / total > DISK_MIN_PCT / 100):
            return None
        self.state["disk_day"] = today
        return f"На системном диске осталось {human_gb(free)}. Хочешь, проверю, что можно безопасно очистить?", True

    def check_evening(self):
        at = str(self.opt("evening") or "").strip()
        if not at:
            return None
        now = self.now()
        today = now.strftime("%Y-%m-%d")
        if self.state.get("evening_day") == today or now.strftime("%H:%M") < at:
            return None
        self.state["evening_day"] = today
        parts = []
        if self.timers is not None:
            left = [i.get("text") or "таймер" for i in self.timers.pending()]
            if left:
                parts.append("Не забудь: " + "; ".join(left[:5]) + ".")
        launches = self.memory.today_launches() if hasattr(self.memory, "today_launches") else []
        if launches:
            parts.append("Сегодня открывал: " + ", ".join(launches[:5]) + ".")
        if not parts:
            return None
        return "Итог дня. " + " ".join(parts), False

    def check_habit(self):
        if not self.opt("habits"):
            return None
        now = self.now()
        today = now.strftime("%Y-%m-%d")
        if self.state.get("habit_day") == today:
            return None
        name = self.memory.habit(now.hour, HABIT_MIN)
        if not name:
            return None
        if any(name.lower().split()[0] in p for p in self.running()):
            return None                                   # уже запущена - не предлагаем
        self.state["habit_day"] = today
        self.memory.mark_habit_offer(name)
        return f"Обычно в это время ты открываешь {name}. Открыть?", True

    def tick(self):
        if self.config.get("turbo") or not self.opt("enabled") or self.muted() or self.busy() or not self.present():
            return None
        for check in (self.check_battery, self.check_disk, self.check_habit, self.check_evening):
            try:
                found = check()
            except Exception:
                log.exception("proactive %s", check.__name__)
                found = None
            if found:
                self._save()
                text, remember = found
                self.announce(text, remember)
                return text                                # не больше одной подсказки за проход
        self._save()
        return None

    def loop(self, stop):
        while not stop.wait(60):
            try:
                self.tick()
            except Exception:
                log.exception("подсказки")
