"""Бытовые функции голосового помощника: время и дата, монетка и кубик, списки (покупки, дела), «не давай уснуть»,
погасить экран, прокрутка, громкость отдельной программы, сеанс фокуса, Wi-Fi, обновление программ."""
import datetime
import logging
import random
import re
import shutil
import threading
import time

from core import paths
from core.util import IS_WINDOWS, read_json, run, write_json

log = logging.getLogger("comfort")

DAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]


def _plural(n, one, few, many):
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many


class Clock:
    def __init__(self, now=datetime.datetime.now):
        self.now = now

    def say(self, part="time"):
        n = self.now()
        h, m = n.hour, n.minute
        if part == "time":
            return f"{h} {_plural(h, 'час', 'часа', 'часов')} {m:02d} {_plural(m, 'минута', 'минуты', 'минут')}." if m else f"Ровно {h} {_plural(h, 'час', 'часа', 'часов')}."
        if part == "date":
            return f"Сегодня {n.day} {MONTHS[n.month - 1]} {n.year} года, {DAYS[n.weekday()]}."
        if part == "weekday":
            return f"Сегодня {DAYS[n.weekday()]}."
        if part == "all":
            return self.say("date") + " " + self.say("time")
        return "Ошибка: part = time, date, weekday, all."

    def until(self, date):
        """Сколько дней до даты: «2027-01-01» или «01.01.2027»."""
        raw = str(date).strip()
        for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
            try:
                target = datetime.datetime.strptime(raw, fmt).date()
                break
            except ValueError:
                target = None
        if target is None:
            return "Ошибка: дата в виде 2027-01-01 или 01.01.2027."
        d = (target - self.now().date()).days
        if d == 0:
            return "Это сегодня."
        word = _plural(d, "день", "дня", "дней")
        return f"Осталось {d} {word}." if d > 0 else f"Это было {-d} {word} назад."


def random_pick(kind="coin", low=1, high=6, rnd=random):
    kind = str(kind or "coin").lower()
    if kind == "coin":
        return rnd.choice(["Орёл.", "Решка."])
    if kind == "dice":
        return f"Выпало {rnd.randint(1, 6)}."
    if kind == "number":
        try:
            a, b = int(low), int(high)
        except (TypeError, ValueError):
            return "Ошибка: числа целые."
        if a > b:
            a, b = b, a
        return f"{rnd.randint(a, b)}."
    return "Ошибка: kind = coin, dice, number."


class Lists:
    """Именованные списки («покупки», «дела»): добавить, показать, вычеркнуть, очистить. Хранятся в data/lists.json."""

    def __init__(self, path=None):
        self.path = path or paths.DATA / "lists.json"
        self._lock = threading.Lock()
        data = read_json(self.path, {})
        self.data = {k: [str(i) for i in v] for k, v in data.items() if isinstance(v, list)} if isinstance(data, dict) else {}

    @staticmethod
    def fold(text):
        """Для сравнения: без регистра, ё=е, дефис=пробел («Кока-кола» = «кока кола», «мёд» = «мед»)."""
        return " ".join(str(text).lower().replace("ё", "е").replace("-", " ").split())

    @staticmethod
    def key(name):
        name = " ".join(str(name or "").lower().split())
        name = re.sub(r"^(список|списка|списке)\s+", "", name)
        return {"покупок": "покупки", "дел": "дела", "задач": "дела", "задачи": "дела", "продуктов": "покупки"}.get(name, name) or "дела"

    def run(self, action, list="дела", item=""):
        key, item = self.key(list), " ".join(str(item or "").split())[:120]
        with self._lock:
            rows = self.data.setdefault(key, [])
            if action == "all":
                names = [f"{k} ({len(v)})" for k, v in self.data.items() if v]
                return "Списки: " + ", ".join(names) + "." if names else "Списков пока нет."
            if action == "show":
                return f"В списке «{key}»: " + "; ".join(rows) + "." if rows else f"Список «{key}» пуст."
            if action == "add":
                if not item:
                    return "Ошибка: что добавить?"
                added = [p.strip() for p in re.split(r"\s*(?:,|;| и )\s*", item) if p.strip()] if len(item) < 80 else [item]
                new = [a for a in added if self.fold(a) not in {self.fold(r) for r in rows}]
                rows.extend(new)
                self._save()
                return f"Добавил в «{key}»: {', '.join(new)}." if new else f"Это уже есть в «{key}»."
            if action == "remove":
                needle = self.fold(item)
                hit = [r for r in rows if needle and needle in self.fold(r)]
                if not hit:
                    return f"В «{key}» нет «{item}»."
                self.data[key] = [r for r in rows if r not in hit]
                self._save()
                return f"Вычеркнул: {', '.join(hit)}."
            if action == "clear":
                n = len(rows)
                self.data[key] = []
                self._save()
                return f"Очистил «{key}» ({n})."
        return "Ошибка: action = add, show, remove, clear, all."

    def _save(self):
        try:
            write_json(self.path, {k: v for k, v in self.data.items() if v})
        except OSError:
            log.exception("списки")


class Awake:
    """«Не давай компьютеру уснуть» на N минут или пока не отменят. Держит отдельный поток: флаг Windows действует на поток."""

    def __init__(self, backend, notify=lambda text: None):
        self.b, self.notify = backend, notify
        self._stop = threading.Event()
        self._thread = None
        self.until = None

    def run(self, action="on", minutes=0):
        if action in ("off", "cancel"):
            if not self._thread or not self._thread.is_alive():
                return "Режим «не засыпать» не включён."
            self._stop.set()
            return "Хорошо, теперь компьютер может засыпать."
        if action == "status":
            return f"Не даю уснуть{' ещё ' + self._left() if self.until else ''}." if self._thread and self._thread.is_alive() else "Не включено."
        if action != "on":
            return "Ошибка: action = on, off, status."
        try:
            minutes = max(0, min(int(float(minutes or 0)), 24 * 60))
        except (TypeError, ValueError):
            return "Ошибка: минуты числом."
        if self._thread and self._thread.is_alive():
            self._stop.set()
            self._thread.join(2)
        self._stop = threading.Event()
        stop = self._stop
        self.until = time.monotonic() + minutes * 60 if minutes else None

        def hold():
            try:
                self.b.awake_flags(True)
                stop.wait(minutes * 60 if minutes else None)
            finally:
                self.b.awake_flags(False)
                self.until = None
            if not stop.is_set():
                self.notify("Время вышло, компьютер снова может засыпать.")

        self._thread = threading.Thread(target=hold, daemon=True, name="awake")
        self._thread.start()
        return f"Не дам компьютеру уснуть {minutes} {_plural(minutes, 'минуту', 'минуты', 'минут')}." if minutes else "Не дам компьютеру уснуть, пока не скажешь отбой."

    def _left(self):
        left = max(0, int((self.until - time.monotonic()) / 60))
        return f"{left} {_plural(left, 'минуту', 'минуты', 'минут')}"


def scroll(backend, direction="down", amount=5):
    direction = str(direction or "down").lower()
    try:
        n = max(1, min(int(float(amount or 5)), 50))
    except (TypeError, ValueError):
        return "Ошибка: количество числом."
    if direction in ("top", "start"):
        backend.hotkey("ctrl+home")
    elif direction in ("bottom", "end"):
        backend.hotkey("ctrl+end")
    elif direction in ("down", "up"):
        backend.wheel(-n if direction == "down" else n)
    else:
        return "Ошибка: direction = down, up, top, bottom."
    return "Готово."


class AppVolume:
    """Громкость и отключение звука у одной программы («сделай хром потише», «выключи звук в дискорде»)."""

    def __init__(self, backend, apps):
        self.b, self.apps = backend, apps

    def run(self, app, level=None, mute=None, change=None):
        title, wanted = self.apps.processes_for(str(app))
        wanted = {w.lower() for w in wanted} | {w.lower().replace(".exe", "") for w in wanted}
        hits = [(n, vol) for n, vol in self.b.app_sessions() if n in wanted or n.replace(".exe", "") in wanted]
        if not hits:
            return f"У «{app}» сейчас нет звука: программа не запущена или молчит."
        out = []
        for name, vol in hits:
            if mute is not None:
                vol.SetMute(1 if mute else 0, None)
                out = ["выключил звук" if mute else "включил звук"]
            if level is not None or change is not None:
                now = vol.GetMasterVolume()
                new = max(0.0, min(1.0, float(level) / 100 if level is not None else now + float(change) / 100))
                vol.SetMasterVolume(new, None)
                if mute is None and new > 0:
                    vol.SetMute(0, None)
                out = [f"громкость {round(new * 100)}%"]
        return f"{title or app}: {out[0]}." if out else "Ошибка: скажи, что сделать: level, change или mute."


class Focus:
    """Сеанс фокуса (помодоро): уведомления выключены, по окончании возвращаются и Джей говорит об этом."""

    def __init__(self, controls, notify, sleep_wait=None):
        self.c, self.notify = controls, notify
        self._stop = threading.Event()
        self._thread = None
        self.end = None

    def run(self, minutes=25, action="start"):
        if action == "stop":
            if self._thread and self._thread.is_alive():
                self._stop.set()
                return "Сеанс фокуса остановлен, уведомления вернул."
            return "Сеанс фокуса не идёт."
        try:
            minutes = max(1, min(int(float(minutes)), 240))
        except (TypeError, ValueError):
            return "Ошибка: минуты числом."
        if self._thread and self._thread.is_alive():
            self._stop.set()
            self._thread.join(2)
        self._stop = threading.Event()
        stop = self._stop
        self.c.notifications("off")
        self.end = time.monotonic() + minutes * 60

        def work():
            done = not stop.wait(minutes * 60)
            self.c.notifications("on")
            if done:
                self.notify(f"Сеанс фокуса на {minutes} {_plural(minutes, 'минуту', 'минуты', 'минут')} закончился. Уведомления вернул, можно отдохнуть.")

        self._thread = threading.Thread(target=work, daemon=True, name="focus")
        self._thread.start()
        return f"Фокус на {minutes} {_plural(minutes, 'минуту', 'минуты', 'минут')}: уведомления выключены, скажу, когда время выйдет."


def _profiles(out):
    """Имена сохранённых сетей из вывода netsh: только строки «Профиль … : имя» (не заголовки и не групповая политика)."""
    names = []
    for line in (out or "").splitlines():
        left, sep, right = line.partition(":")
        if sep and re.search(r"(?i)profile|профил", left) and not re.search(r"(?i)group|групп|interface|интерфейс", left) and right.strip():
            names.append(right.strip())
    return names


def wifi(action="list", name=""):
    """Сохранённые сети Wi-Fi: список и подключение. К незнакомой сети не подключаюсь: нужен пароль, а его я не знаю."""
    if not IS_WINDOWS:
        return "Wi-Fi управляется только в Windows."
    action = str(action or "list").lower()
    if action == "list":
        code, out = run(["netsh", "wlan", "show", "profiles"], 10)
        names = _profiles(out)
        return "Сохранённые сети: " + ", ".join(names[:15]) + "." if names else "Сохранённых сетей Wi-Fi нет."
    if action == "disconnect":
        run(["netsh", "wlan", "disconnect"], 10)
        return "Отключился от Wi-Fi."
    if action == "connect":
        name = str(name or "").strip()
        if not name:
            return "Ошибка: какая сеть?"
        code, out = run(["netsh", "wlan", "show", "profiles"], 10)
        known = _profiles(out)
        hit = next((k for k in known if k.lower() == name.lower()), None) or next((k for k in known if name.lower() in k.lower()), None)
        if not hit:
            return f"Сети «{name}» нет среди сохранённых: подключись один раз сам и введи пароль."
        code, out = run(["netsh", "wlan", "connect", f"name={hit}"], 20)
        return f"Подключаюсь к «{hit}»." if code == 0 else "Не получилось подключиться: " + (out or "").strip()[:100]
    return "Ошибка: action = list, connect, disconnect."


class AppUpdates:
    """Обновление программ через winget: список доступных обновлений и «обновить всё» (в фоне, итог придёт в чат)."""

    def __init__(self, notify=lambda text: None):
        self.notify = notify
        self._thread = None

    def run(self, action="list"):
        if not IS_WINDOWS or not shutil.which("winget"):
            return "winget в этой системе не найден, обновлять программы нечем: открой Microsoft Store → Библиотека."
        if action == "list":
            code, out = run(["winget", "upgrade", "--accept-source-agreements", "--disable-interactivity"], 60)
            rows = [l for l in (out or "").splitlines() if l.strip() and not set(l.strip()) <= set("-\\|/ ")]
            apps = [re.split(r"\s{2,}", l.strip())[0] for l in rows[1:] if re.search(r"\d+\.\d+", l) and "upgrades available" not in l.lower()]
            apps = [a for a in apps if a and not a.lower().startswith(("name", "имя", "winget"))]
            return f"Можно обновить: {', '.join(apps[:12])}" + (f" и ещё {len(apps) - 12}" if len(apps) > 12 else "") + "." if apps else "Всё свежее, обновлять нечего."
        if action == "install":
            if self._thread and self._thread.is_alive():
                return "Обновление уже идёт."

            def work():
                code, out = run(["winget", "upgrade", "--all", "--silent", "--accept-source-agreements", "--accept-package-agreements",
                                 "--disable-interactivity"], 3600)
                self.notify("Обновление программ закончилось." if code == 0 else "Обновление программ закончилось с ошибками: что-то не обновилось.")

            self._thread = threading.Thread(target=work, daemon=True, name="winget")
            self._thread.start()
            return "Обновляю программы в фоне. Скажу, когда закончу; компьютер можно использовать."
        return "Ошибка: action = list или install."
