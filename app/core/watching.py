"""«Продолжи фильм»: Джей помнит, какое видео или фильм вы смотрели в браузере, и открывает его снова.
Раз в полминуты (пока вы за компьютером и браузер на переднем плане) смотрит заголовок окна; если это страница видеосайта,
записывает название, адрес и сколько примерно смотрели. Хранится только на этом компьютере, последние 30 записей, 60 дней.
Выключается тем же переключателем статистики. Место просмотра на самом сайте (Кинопоиск, Okko, ivi…) запоминает сам сайт, если вы вошли в аккаунт;
для YouTube и RuTube Джей добавляет время в адрес (приблизительно)."""
import re
import threading
import time
import urllib.parse

from . import paths
from .util import read_json, write_json

KEEP, DAYS, STEP = 30, 60, 30
FILM_HOSTS = ("kinopoisk.ru", "okko.tv", "ivi.ru", "wink.ru", "netflix.com", "premier.one", "kion.ru", "start.ru", "more.tv", "amediateka.ru",
              "rezka", "lordfilm", "kinogo", "hdkino", "filmix", "kinokrad", "vkvideo.ru", "vk.com", "my.mail.ru", "smotreshka.tv", "tvigle.ru")
TIMED_HOSTS = ("youtube.com", "youtu.be", "rutube.ru")            # сюда можно дописать время в адресе
VIDEO_HOSTS = FILM_HOSTS + TIMED_HOSTS
OFFICIAL = ("kinopoisk.ru", "okko.tv", "ivi.ru", "wink.ru", "netflix.com", "premier.one", "kion.ru", "start.ru", "more.tv", "amediateka.ru")  # эти сайты помнят место сами
NOT_FILMS = ("yandex.", "google.", "bing.", "duckduckgo.", "ya.ru", "mail.ru", "rambler.", "wikipedia.", "avito.")
PIRATE_TITLE = re.compile(r"(?i)смотреть (?:онлайн|бесплатно)|в хорошем качестве")
TITLE_HINT = re.compile(r"(?i)кинопоиск|kinopoisk|okko|\bivi\b|wink|netflix|rutube|premier|kion|rezka|смотреть|онлайн|youtube|сериал|фильм|vk видео")
TAIL = re.compile(r"\s+[-—–]\s+(?:Google Chrome|Yandex|Яндекс Браузер|Яндекс|Microsoft\s*.?\s*Edge|Mozilla Firefox|Opera|Brave|Vivaldi)\b.*$", re.I)
VIEW_PART = re.compile(r"(?i)\s*[-—–|]\s*(?:YouTube|Кинопоиск|Okko|ivi|Wink|Netflix|RuTube)\s*$")


def host(url):
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


PLAYBACK = {"kinopoisk.ru": (r"^hd\.kinopoisk\.ru$", r"^/(film|series|watch)/"), "okko.tv": (None, r"^/(movie|serial|watch)/"),
            "ivi.ru": (None, r"^/(watch|video)/"), "wink.ru": (None, r"^/(media_items|movies|tv-shows|watch)"), "netflix.com": (None, r"^/watch/"),
            "premier.one": (None, r"^/(show|movie|watch)"), "kion.ru": (None, r"^/(video|watch|series|movie)"), "rutube.ru": (None, r"^/(video|shorts|play)/"),
            "start.ru": (None, r"^/(watch|series|movie)"), "more.tv": (None, r"^/[^/]+/[^/]+")}


def is_video_url(url):
    h = host(url)
    if not h or not any(h == x or h.endswith("." + x) or x in h and x in ("rezka", "lordfilm", "kinogo", "hdkino", "filmix", "kinokrad") for x in VIDEO_HOSTS):
        return False
    path = urllib.parse.urlsplit(url).path.lower()
    for dom, (host_re, path_re) in PLAYBACK.items():                   # только страницы просмотра, не каталог, актёры и профили
        if h == dom or h.endswith("." + dom):
            return bool((host_re is None or re.match(host_re, h)) and re.match(path_re, path))
    if h.endswith("youtube.com"):
        return path.startswith(("/watch", "/shorts", "/live"))
    if h == "vk.com":
        return "/video" in path
    return path not in ("", "/")                                    # главная страница сайта — не фильм


def is_video_page(title, url):
    """Страница видео: известный видеосайт или (пиратские сайты часто меняют домен) «смотреть онлайн» в заголовке на не-главной странице."""
    if is_video_url(url):
        return True
    h = host(url)
    path = urllib.parse.urlsplit(url).path.lower() if h else "/"
    return bool(h and PIRATE_TITLE.search(str(title or "")) and path not in ("", "/") and not any(x in h for x in NOT_FILMS))


def seeks_itself(url):
    """Сайты, которые сами продолжают с места: перематывать нечего."""
    h = host(url)
    return any(h == x or h.endswith("." + x) for x in OFFICIAL + TIMED_HOSTS)


def clean_title(title):
    t = TAIL.sub("", str(title or "")).strip()
    t = re.sub(r"^\(\d+\)\s*", "", t)                               # «(3) » — счётчик уведомлений
    t = re.sub(r"^[▶⏸►]\s*", "", t)
    return VIEW_PART.sub("", t).strip()[:140]


def page_key(url):
    """Адрес без параметров времени и без разницы youtu.be / youtube.com/watch: одна страница — одна запись."""
    parts = urllib.parse.urlsplit(str(url))
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True) if k not in ("t", "start", "time_continue")]
    h = host(url)
    if h == "youtu.be":
        return "youtube.com/watch?v=" + parts.path.strip("/")
    if h.endswith("youtube.com") and parts.path == "/watch":
        return "youtube.com/watch?v=" + dict(query).get("v", "")
    return h + parts.path + ("?" + urllib.parse.urlencode(query) if query else "")


def start_seconds(url):
    """Время из адреса («?t=170s», «&t=1m30s»), 0 если нет."""
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(str(url)).query))
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s?)?", q.get("t", q.get("start", "")))
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0) if m and any(m.groups()) else 0


def with_time(url, seconds):
    """Адрес с временем для YouTube/RuTube; остальным сайтам время не дописываем."""
    h = host(url)
    seconds = int(seconds)
    if seconds < 60 or not any(h == x or h.endswith("." + x) for x in TIMED_HOSTS):
        return url
    parts = urllib.parse.urlsplit(url)
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True) if k not in ("t", "start")]
    query.append(("t", f"{seconds}s"))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def mmss(seconds):
    seconds = int(seconds)
    h, m = divmod(seconds // 60, 60)
    return f"{h}:{m:02d}:{seconds % 60:02d}" if h else f"{m}:{seconds % 60:02d}"


class Watching:
    def __init__(self, path=None, clock=time.time):
        self.path, self.clock = path or paths.DATA / "watching.json", clock
        self._lock = threading.Lock()
        data = read_json(self.path, [])
        self.items = []
        for i in (data if isinstance(data, list) else []):
            if isinstance(i, dict) and isinstance(i.get("url"), str) and i["url"] and isinstance(i.get("title"), str) and i["title"]:
                i["at"] = i["at"] if isinstance(i.get("at"), (int, float)) else 0
                i["seconds"] = i["seconds"] if isinstance(i.get("seconds"), (int, float)) else 0
                i["host"] = i["host"] if isinstance(i.get("host"), str) else host(i["url"])
                self.items.append(i)
        self._rejected = ("", 0)
        self._resuming = False
        self.current = None                                         # запись, которую смотрят прямо сейчас
        self._saved = 0.0
        self.tabs, self.notify, self.sleep = None, (lambda text: None), time.sleep

    def bind(self, tabs, notify, sleep=time.sleep):
        self.tabs, self.notify, self.sleep = tabs, notify, sleep

    def observe_window(self, title):
        """Вызывается раз в полминуты из главного цикла: заголовок окна браузера на переднем плане."""
        if self.tabs is not None:
            self.observe(title, self.tabs.url, read_pos=self.tabs.player_time)

    def _save(self, force=False):
        if not force and self.clock() - self._saved < 120:
            return
        self._saved = self.clock()
        cutoff = self.clock() - DAYS * 86400
        self.items = [i for i in self.items if i.get("at", 0) >= cutoff][-KEEP:]
        try:
            write_json(self.path, self.items)
        except OSError:
            pass

    def observe(self, title, get_url, seconds=STEP, read_pos=None):
        """Один замер: заголовок окна браузера. get_url() вызывается только когда страница сменилась,
        read_pos() — читает время плеера (только для сайтов, которые сами место не помнят)."""
        raw, title = str(title or ""), clean_title(title)
        with self._lock:
            cur = self.current
            if cur is not None and title and title == cur["title"]:
                cur["seconds"] = cur.get("seconds", 0) + seconds
                cur["at"] = self.clock()
                cur["n"] = cur.get("n", 0) + 1
                want = read_pos is not None and not seeks_itself(cur["url"]) and (cur.get("pfail", 0) < 3 or cur["n"] % 10 == 0)
                self._save()
            else:
                self.current, want = None, False
        if cur is not None and title and title == cur["title"]:
            if want:
                try:
                    got = read_pos()
                except Exception:
                    got = None
                with self._lock:
                    if got:
                        cur["pos"], cur["dur"], cur["pfail"] = int(got[0]), int(got[1]), 0
                    else:
                        cur["pfail"] = cur.get("pfail", 0) + 1
            return
        if not title or not (TITLE_HINT.search(raw) or PIRATE_TITLE.search(raw)):
            return
        if self._rejected[0] == title and self.clock() - self._rejected[1] < 300:
            return                                                  # эту страницу уже смотрели и она не видео: не запускаем поиск адреса снова
        try:
            url = str(get_url() or "")
        except Exception:
            url = ""
        if not is_video_page(raw, url):
            self._rejected = (title, self.clock())
            return
        with self._lock:
            key = page_key(url)
            old = next((i for i in self.items if page_key(i["url"]) == key), None)
            if old is not None:
                self.items.remove(old)
                old.update(title=title, url=url if not start_seconds(url) else old["url"], at=self.clock())
                entry = old
                entry["seconds"] = entry.get("seconds", 0) + seconds
            else:
                entry = {"title": title, "url": url, "at": self.clock(), "seconds": start_seconds(url) + seconds, "host": host(url)}
            entry["n"] = 0
            self.items.append(entry)
            self.current = entry
            self._save(True)

    def note_opened(self, url, title=""):
        """Джей сам открыл страницу видеосайта: запомнить, даже если её не удастся прочитать из окна."""
        if not is_video_url(url):
            return
        with self._lock:
            if not any(i["url"] == url for i in self.items):
                self.items.append({"title": title or host(url), "url": url, "at": self.clock(), "seconds": 0, "host": host(url)})
                self._save(True)

    def last(self, kind="film", query=""):
        needle = " ".join(str(query or "").lower().split())
        with self._lock:
            rows = [i for i in self.items if not needle or needle in i["title"].lower() or needle in i.get("host", "")]
        if kind == "film":                                           # «фильм» — сначала киносайты, потом что угодно
            films = [i for i in rows if i.get("host") and not any(i["host"].endswith(x) for x in TIMED_HOSTS)]
            rows = films or rows
        return max(rows, key=lambda i: i["at"]) if rows else None

    def clear(self):
        with self._lock:
            self.items, self.current = [], None
            self._save(True)

    def flush(self):
        with self._lock:
            self._save(True)

    def run(self, open_url, what="film", query=""):
        what = str(what or "film").lower()
        if what == "clear":
            self.clear()
            return "Забыл, что вы смотрели."
        entry = self.last("film" if what in ("film", "series") else "video" if what == "video" else "any", query)
        if what == "show":
            with self._lock:
                rows = sorted(self.items, key=lambda i: i["at"])[-5:]
            return "; ".join(f"{i['title']} ({i.get('host', '')})" for i in reversed(rows)) if rows else "Пока не видел, чтобы вы что-то смотрели в браузере."
        if entry is None:
            return ("Не помню, что вы смотрели: ничего подходящего в истории нет. Включите фильм на сайте — дальше я запомню."
                    if not query else f"Не нашёл в истории ничего про «{query}».")
        seconds = max(0, entry.get("seconds", 0) - 10)
        url = with_time(entry["url"], seconds)
        open_url(url)
        if url != entry["url"]:
            return f"Открыл «{entry['title']}» примерно с {mmss(seconds)}."
        if seeks_itself(url):
            return f"Открыл «{entry['title']}». Сайт обычно сам продолжает с того места, где вы остановились, если вы вошли в аккаунт."
        pos = entry.get("pos") or seconds                          # настоящее время плеера, если удалось прочитать; иначе по времени просмотра
        if pos < 60:
            return f"Открыл «{entry['title']}»."
        if self._resuming:
            return f"Открыл «{entry['title']}»."
        self._resuming = True
        threading.Thread(target=self._resume, args=(entry["title"], pos, entry.get("dur", 0), "pos" in entry), daemon=True, name="watch-resume").start()
        return f"Открыл «{entry['title']}». Как загрузится плеер, перемотаю на {mmss(pos)}."

    def _resume(self, title, pos, dur, exact):
        """Страница видеосайта без времени в адресе: дождаться плеера и кликнуть по полосе перемотки на нужной доле."""
        tabs = self.tabs
        where = f"{mmss(pos)}" + ("" if exact else " (примерно)")
        try:
            self.sleep(9)
            for attempt in range(6):
                if tabs is not None and tabs.foreground_process() and not self._browser_front():
                    return self.notify(f"Перематывать не стал: вы переключились в другое окно. Нужное место — {where}.")
                if tabs is not None:
                    live = tabs.player_time()
                    total = live[1] if live else dur
                    if total and pos < total * 0.97:
                        if live and abs(live[0] - pos) < 30:
                            return self.notify(f"Фильм уже идёт с нужного места, {where}.")
                        if tabs.seek(pos / total):
                            return self.notify(f"Перемотал «{title}» на {where}.")
                self.sleep(5)
        except Exception:
            pass
        finally:
            self._resuming = False
        self.notify(f"Сам перемотать не смог: полосу плеера не нашёл. Нужное место — {where}.")

    def _browser_front(self):
        from tools.tabs import BROWSERS
        return str(self.tabs.foreground_process() or "").lower().removesuffix(".exe") in BROWSERS
