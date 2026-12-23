"""Статистика пользования компьютером, только на этом компьютере: сколько времени человек активен и в каких программах,
по часам суток, и какими командами Джея пользуется. Хранятся лишь имена программ и минуты (без заголовков окон, текста и адресов),
последние 90 дней. Выключается в настройках; «стереть» удаляет всё."""
import datetime
import threading
import time

from . import paths
from .util import read_json, write_json

DAYS = 90
STEP = 30          # секунд между замерами

NICE = {"chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "browser": "Яндекс Браузер", "opera": "Opera", "brave": "Brave",
        "code": "VS Code", "explorer": "Проводник", "telegram": "Telegram", "discord": "Discord", "steam": "Steam", "spotify": "Spotify",
        "winword": "Word", "excel": "Excel", "powerpnt": "PowerPoint", "notepad": "Блокнот", "windowsterminal": "Терминал",
        "pycharm64": "PyCharm", "obs64": "OBS", "vlc": "VLC", "taskmgr": "Диспетчер задач", "applicationframehost": "Приложения Windows",
        "searchhost": "Поиск Windows", "startmenuexperiencehost": "Меню «Пуск»", "cmd": "Командная строка", "powershell": "PowerShell"}


def nice(process):
    base = str(process or "").lower()
    base = base[:-4] if base.endswith(".exe") else base
    if not base:
        return ""
    return NICE.get(base, base[:1].upper() + base[1:])


class Stats:
    def __init__(self, path=None, clock=time.time):
        self.path = path or paths.DATA / "stats.json"
        self.clock = clock
        self._lock = threading.Lock()
        data = read_json(self.path, {})
        self.days = data.get("days", {}) if isinstance(data, dict) and isinstance(data.get("days"), dict) else {}
        self._dirty, self._saved = False, self.clock()

    def _day(self, when=None):
        key = datetime.datetime.fromtimestamp(self.clock() if when is None else when).strftime("%Y-%m-%d")
        return self.days.setdefault(key, {"active": 0.0, "apps": {}, "hours": {}, "tools": {}})

    def tick(self, process, seconds=STEP):
        """Один замер: человек сейчас работает в этой программе (None/'' — просто активен без известной программы)."""
        with self._lock:
            d = self._day()
            minutes = seconds / 60
            d["active"] = round(d.get("active", 0) + minutes, 3)
            hour = str(datetime.datetime.fromtimestamp(self.clock()).hour)
            d["hours"][hour] = round(d["hours"].get(hour, 0) + minutes, 3)
            name = nice(process)
            if name:
                d["apps"][name] = round(d["apps"].get(name, 0) + minutes, 3)
            self._dirty = True
            self._maybe_save()

    def tool(self, name):
        with self._lock:
            d = self._day()
            d["tools"][name] = d["tools"].get(name, 0) + 1
            self._dirty = True
            self._maybe_save()

    def _maybe_save(self, force=False):
        if not self._dirty or (not force and self.clock() - self._saved < 120):
            return
        cutoff = (datetime.datetime.fromtimestamp(self.clock()) - datetime.timedelta(days=DAYS)).strftime("%Y-%m-%d")
        for k in [k for k in self.days if k < cutoff]:
            del self.days[k]
        try:
            write_json(self.path, {"days": self.days})
        except OSError:
            return
        self._dirty, self._saved = False, self.clock()

    def flush(self):
        with self._lock:
            self._maybe_save(True)

    def clear(self):
        with self._lock:
            self.days = {}
            self._dirty = True
            self._maybe_save(True)

    def report(self, period="week"):
        """Итоги за today / week / month: минуты активности, программы, часы суток, команды Джея."""
        span = {"today": 1, "week": 7, "month": 30}.get(period, 7)
        now = datetime.datetime.fromtimestamp(self.clock())
        keys = {(now - datetime.timedelta(days=i)).strftime("%Y-%m-%d") for i in range(span)}
        import copy
        with self._lock:
            rows = copy.deepcopy([d for k, d in self.days.items() if k in keys])      # копия: tick в другом потоке не должен менять словари при обходе
            by_day = {k: round(d.get("active", 0)) for k, d in self.days.items() if k in keys}
        apps, hours, tools = {}, {}, {}
        for d in rows:
            for k, v in d.get("apps", {}).items():
                apps[k] = apps.get(k, 0) + v
            for k, v in d.get("hours", {}).items():
                hours[k] = hours.get(k, 0) + v
            for k, v in d.get("tools", {}).items():
                tools[k] = tools.get(k, 0) + v
        total = sum(d.get("active", 0) for d in rows)
        return {"period": period, "active_min": round(total), "days_seen": len([1 for d in rows if d.get("active", 0) > 0]),
                "apps": sorted(((k, round(v)) for k, v in apps.items() if v >= 1), key=lambda x: -x[1])[:10],
                "hours": [round(hours.get(str(h), 0)) for h in range(24)],
                "tools": sorted(tools.items(), key=lambda x: -x[1])[:8], "commands": sum(tools.values()),
                "by_day": by_day}
