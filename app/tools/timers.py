"""Таймеры и напоминания, переживают перезапуск."""
import datetime
import logging
import threading
import time
import uuid

from core import paths
from core.util import read_json, write_json

log = logging.getLogger("timers")


class Timers:
    def __init__(self, on_fire, path=None, clock=time.time):
        self.on_fire, self.clock = on_fire, clock
        self.path = path or paths.DATA / "timers.json"
        self.items = [i for i in read_json(self.path, []) if isinstance(i, dict) and "at" in i and "id" in i]
        self._lock = threading.Lock()
        self._inflight = set()                          # сообщено в этом запуске и ждёт подтверждения озвучки

    def add(self, minutes: float, text: str = "") -> str:
        if not 0 < minutes <= 60 * 24 * 30:
            return "Ошибка: время должно быть от нескольких секунд до 30 дней."
        with self._lock:
            self.items.append({"id": uuid.uuid4().hex[:6], "at": self.clock() + minutes * 60, "text": text})
            write_json(self.path, self.items)
        return f"Поставил на {minutes:g} мин." + (f" Напомню: {text}." if text else "")

    REPEATS = {"daily": "каждый день", "weekdays": "по будням", "weekly": "каждую неделю"}

    def next_at(self, hour, minute, repeat="", after=None):
        """Ближайший момент HH:MM после `after` (для повторов — следующий подходящий день)."""
        base = datetime.datetime.fromtimestamp(self.clock() if after is None else after)
        when = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
        while when.timestamp() <= (self.clock() if after is None else after) + 1 or (repeat == "weekdays" and when.weekday() >= 5):
            when += datetime.timedelta(days=1)
        return when

    def add_at(self, when: str, text: str = "", repeat: str = "") -> str:
        """Напоминание на время: «22:00», «2026-12-25 09:30»; repeat — daily, weekdays, weekly или пусто."""
        repeat = (repeat or "").strip().lower()
        if repeat and repeat not in self.REPEATS:
            return "Ошибка: repeat = daily, weekdays, weekly или пусто."
        raw = str(when).strip().replace("T", " ")
        try:
            if len(raw) > 5:
                target = datetime.datetime.strptime(raw[:16], "%Y-%m-%d %H:%M")
                if target.timestamp() <= self.clock():
                    return "Это время уже прошло."
            else:
                hh, mm = raw.split(":")
                target = self.next_at(int(hh), int(mm), repeat)
        except ValueError:
            return "Ошибка: время в виде 22:00 или 2026-12-25 09:30."
        if target.timestamp() - self.clock() > 60 * 60 * 24 * 366:
            return "Ошибка: дальше чем на год вперёд не ставлю."
        item = {"id": uuid.uuid4().hex[:6], "at": target.timestamp(), "text": text}
        if repeat:
            item.update(repeat=repeat, hh=target.hour, mm=target.minute)
        with self._lock:
            self.items.append(item)
            write_json(self.path, self.items)
        day = target.strftime("%H:%M") if target.date() == datetime.datetime.fromtimestamp(self.clock()).date() else target.strftime("%d.%m %H:%M")
        return f"Напомню {day}" + (f" ({self.REPEATS[repeat]})" if repeat else "") + (f": {text}." if text else ".")

    def pending(self):
        with self._lock:
            return [dict(i) for i in self.items if not i.get("fired")]

    def list(self) -> str:
        with self._lock:
            live = [i for i in self.items if not i.get("fired")]
            if not live:
                return "Активных таймеров нет."
            def one(i):
                left = max(0, i["at"] - self.clock()) / 60
                when = f"через {left:.0f} мин" if left < 180 else datetime.datetime.fromtimestamp(i["at"]).strftime("%d.%m %H:%M")
                rep = f" ({self.REPEATS[i['repeat']]})" if i.get("repeat") in self.REPEATS else ""
                return f"{i['id']}: {when}{rep} {i['text']}".strip()
            return "; ".join(one(i) for i in live)

    def cancel(self, timer_id: str = "") -> str:
        with self._lock:
            live = [i for i in self.items if not i.get("fired")]
            keep = [i for i in self.items if i.get("fired") or (timer_id and i["id"] != timer_id)]
            self.items = keep
            write_json(self.path, self.items)
            return f"Отменено таймеров: {len(live) - len([i for i in keep if not i.get('fired')])}."

    def ack(self, ident):
        """Объявление озвучено: напоминание можно забыть. Пока не озвучено, оно хранится на диске и повторится после перезапуска."""
        with self._lock:
            self._inflight.discard(ident)
            before = len(self.items)
            again = next((i for i in self.items if i["id"] == ident and i.get("repeat") in self.REPEATS), None)
            if again:                                   # повторяющееся напоминание: переносим на следующий раз, а не забываем
                if again["repeat"] == "weekly":
                    nxt = datetime.datetime.fromtimestamp(again["at"])
                    while nxt.timestamp() <= self.clock():
                        nxt += datetime.timedelta(days=7)
                    again["at"] = nxt.timestamp()
                else:
                    again["at"] = self.next_at(int(again.get("hh", 9)), int(again.get("mm", 0)), again["repeat"]).timestamp()
                again.pop("fired", None)
                write_json(self.path, self.items)
                return
            self.items = [i for i in self.items if i["id"] != ident]
            if len(self.items) != before:
                write_json(self.path, self.items)

    def text_for(self, item):
        late = self.clock() - item["at"]
        what = item["text"]
        if late < 120:
            return f"Напоминаю: {what}" if what else "Таймер сработал."
        ago = f"{late / 60:.0f} мин" if late < 3600 * 2 else f"{late / 3600:.0f} ч"
        return (f"Пока меня не было, сработало напоминание: {what}." if what else "Пока меня не было, сработал таймер.") + f" Это было {ago} назад."

    def tick(self):
        with self._lock:
            now = self.clock()
            due = []
            for item in self.items:
                if item["id"] in self._inflight:
                    continue
                if item.get("fired") or item["at"] <= now:
                    item["fired"] = True
                    self._inflight.add(item["id"])
                    due.append(item)
            if due:
                try:
                    write_json(self.path, self.items)
                except OSError:
                    log.exception("timers.json не записан (файл занят?), напоминание всё равно озвучу")
        for item in due:
            try:
                self.on_fire(self.text_for(item), item["id"])
            except Exception:
                log.exception("не удалось сообщить о таймере")
                with self._lock:
                    self._inflight.discard(item["id"])

    def loop(self, stop):
        while not stop.wait(1):
            try:
                self.tick()
            except Exception:
                log.exception("таймеры")
