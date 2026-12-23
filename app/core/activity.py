"""Журнал действий («что я делал вчера») и закладки по голосу. Только то, что Джей сам сделал по просьбе:
открыл программу, сайт, файл, включил музыку, поставил напоминание. Хранится локально, последние 600 записей, 30 дней."""
import datetime
import threading
import time

from . import paths
from .util import read_json, write_json

KEEP, DAYS = 600, 30


class Journal:
    def __init__(self, path=None, clock=time.time):
        self.path = path or paths.DATA / "activity.json"
        self.clock = clock
        self._lock = threading.Lock()
        data = read_json(self.path, {})
        self.items = [i for i in (data.get("items", []) if isinstance(data, dict) else []) if isinstance(i, dict) and "at" in i and "text" in i]
        self.marks = {k: v for k, v in (data.get("marks", {}) if isinstance(data, dict) else {}).items() if isinstance(v, str)}
        self.last_url = ""

    def _save(self):
        try:
            write_json(self.path, {"items": self.items[-KEEP:], "marks": self.marks})
        except OSError:
            pass

    def add(self, text, url=""):
        text = " ".join(str(text).split())[:160]
        if not text:
            return
        with self._lock:
            if self.items and self.items[-1]["text"] == text and self.clock() - self.items[-1]["at"] < 30:
                return
            if url:
                self.last_url = url
            cutoff = self.clock() - DAYS * 86400
            self.items = [i for i in self.items if i["at"] >= cutoff] + [{"at": self.clock(), "text": text}]
            self._save()

    def recall(self, when="today", query="", limit=20):
        now = datetime.datetime.fromtimestamp(self.clock())
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        day = datetime.timedelta(days=1)
        ranges = {"today": (today, None), "yesterday": (today - day, today), "week": (today - 6 * day, None), "any": (None, None)}
        if when not in ranges:
            return "Ошибка: when = today, yesterday, week или any."
        lo, hi = ranges[when]
        needle = " ".join(str(query).lower().split())
        with self._lock:
            rows = [i for i in self.items if (lo is None or i["at"] >= lo.timestamp()) and (hi is None or i["at"] < hi.timestamp())
                    and (not needle or needle in i["text"].lower())]
        if not rows:
            return "В журнале ничего подходящего нет."
        fmt = "%H:%M" if when in ("today", "yesterday") else "%d.%m %H:%M"
        shown = rows[-max(1, min(int(limit), 40)):]
        return "; ".join(f"{datetime.datetime.fromtimestamp(i['at']).strftime(fmt)} {i['text']}" for i in shown)

    # ---------- закладки ----------
    def bookmark(self, action, name="", url=""):
        name = " ".join(str(name).lower().split())[:40]
        with self._lock:
            if action == "list":
                return "Закладки: " + ", ".join(sorted(self.marks)) + "." if self.marks else "Закладок пока нет."
            if action == "save":
                url = str(url or self.last_url).strip()
                if not name:
                    return "Ошибка: скажи, как назвать закладку."
                if not url.lower().startswith(("http://", "https://")):
                    return "Не знаю, какую страницу запомнить: открой её через меня или назови адрес."
                self.marks[name] = url[:500]
                self._save()
                return f"Запомнил как «{name}»."
            if action == "delete":
                if self.marks.pop(name, None) is None:
                    return f"Закладки «{name}» нет."
                self._save()
                return f"Удалил закладку «{name}»."
            if action == "get":
                hit = self.marks.get(name) or next((v for k, v in self.marks.items() if name and (name in k or k in name)), "")
                return hit
        return "Ошибка: action = save, get, delete, list."
