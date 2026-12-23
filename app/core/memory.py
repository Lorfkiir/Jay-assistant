"""Факты о пользователе и статистика запусков (локальный JSON)."""
import threading
import time
import uuid

from . import paths
from .util import read_json, write_json


class Memory:
    def __init__(self, path=None):
        self.path = path or paths.DATA / "memory.json"
        self._lock = threading.RLock()
        self.data = read_json(self.path, {})
        for name, kind in (("facts", list), ("launches", dict), ("prefs", dict), ("hours", dict), ("today", dict), ("declined", dict)):
            if not isinstance(self.data.get(name), kind):      # файл правили руками или он обрезан: берём пустое вместо падения
                self.data[name] = kind()
        # привычки: имя -> {час: сколько раз запускал}; today: {"day": "...", "apps": [...]}; declined: имя -> отказы подряд
        self.data["facts"] = [f for f in self.data["facts"] if isinstance(f, dict) and isinstance(f.get("id"), str) and isinstance(f.get("text"), str)]
        self.data["launches"] = {k: v for k, v in self.data["launches"].items() if isinstance(v, int)}
        self.data["hours"] = {k: v for k, v in self.data["hours"].items() if isinstance(v, dict)}
        self.data["prefs"] = {str(k): str(v) for k, v in self.data["prefs"].items() if isinstance(v, (str, int, float))}
        if not isinstance(self.data["today"].get("apps", []), list):
            self.data["today"] = {}

    def _save(self):
        write_json(self.path, self.data)

    def facts(self):
        with self._lock:
            return list(self.data["facts"])

    def add_fact(self, text: str) -> bool:
        text = " ".join(str(text).split())[:300]
        with self._lock:
            if not text or any(f["text"].lower() == text.lower() for f in self.data["facts"]):
                return False
            self.data["facts"].append({"id": uuid.uuid4().hex[:10], "text": text, "added": int(time.time())})
            self.data["facts"] = self.data["facts"][-200:]
            self._save()
            return True

    def remove_fact(self, fact_id: str) -> bool:
        with self._lock:
            before = len(self.data["facts"])
            self.data["facts"] = [f for f in self.data["facts"] if f["id"] != fact_id]
            self._save()
            return len(self.data["facts"]) < before

    def count_launch(self, name: str, now=None):
        now = now or time.localtime()
        day = time.strftime("%Y-%m-%d", now)
        with self._lock:
            self.data["launches"][name] = self.data["launches"].get(name, 0) + 1
            hours = self.data["hours"].setdefault(name, {})
            hours[str(now.tm_hour)] = hours.get(str(now.tm_hour), 0) + 1
            if self.data["today"].get("day") != day:
                self.data["today"] = {"day": day, "apps": []}
            if name not in self.data["today"]["apps"]:
                self.data["today"]["apps"].append(name)
            self.data["declined"].pop(name, None)        # запустил сам или по подсказке - привычка жива
            self._save()

    def today_launches(self):
        with self._lock:
            if self.data["today"].get("day") != time.strftime("%Y-%m-%d"):
                return []
            return list(self.data["today"]["apps"])

    def habit(self, hour: int, minimum: int = 4):
        """Программа, которую обычно открывают в этот час (±1) и которую ещё не открывали сегодня."""
        with self._lock:
            done = set(self.today_launches())
            best, best_n = None, 0
            for name, hours in self.data["hours"].items():
                if name in done or self.data["declined"].get(name, 0) >= 3:
                    continue
                n = sum(hours.get(str((hour + d) % 24), 0) for d in (-1, 0, 1))
                if hours.get(str(hour), 0) and n >= minimum and n > best_n:
                    best, best_n = name, n
            return best

    def mark_habit_offer(self, name: str):
        with self._lock:
            self.data["declined"][name] = self.data["declined"].get(name, 0) + 1   # сбросится, как только программу откроют
            self._save()

    def forget_habit(self, name: str) -> bool:
        with self._lock:
            found = self.data["hours"].pop(name, None) is not None
            self.data["declined"].pop(name, None)
            self._save()
            return found

    def habits(self, minimum: int = 4):
        with self._lock:
            out = []
            for name, hours in self.data["hours"].items():
                if not hours:
                    continue
                hour, n = max(hours.items(), key=lambda kv: kv[1])
                if n >= minimum:
                    out.append({"name": name, "hour": int(hour), "count": n})
            return sorted(out, key=lambda h: -h["count"])

    def edit_fact(self, fact_id: str, text: str) -> bool:
        text = " ".join(str(text).split())[:300]
        with self._lock:
            if not text or any(f["text"].lower() == text.lower() and f["id"] != fact_id for f in self.data["facts"]):
                return False
            for f in self.data["facts"]:
                if f["id"] == fact_id:
                    f["text"] = text
                    self._save()
                    return True
            return False

    def top(self, n=10):
        with self._lock:
            return sorted(self.data["launches"].items(), key=lambda kv: -kv[1])[:n]

    # -- предпочтения: «ключ -> значение», которые Джей выучил (какие колонки, какой браузер и т.п.)
    def prefs(self):
        with self._lock:
            return dict(self.data["prefs"])

    def set_pref(self, key: str, value: str) -> bool:
        key, value = " ".join(str(key).lower().split())[:60], " ".join(str(value).split())[:200]
        if not key or not value:
            return False
        with self._lock:
            self.data["prefs"][key] = value
            if len(self.data["prefs"]) > 100:
                self.data["prefs"].pop(next(iter(self.data["prefs"])))
            self._save()
        return True

    def remove_pref(self, key: str) -> bool:
        key = " ".join(str(key).lower().split())
        with self._lock:
            found = self.data["prefs"].pop(key, None) is not None
            self._save()
            return found
