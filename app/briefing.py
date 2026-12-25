"""Утренняя сводка и тихие новости по интересам из «Памяти».

Сам модуль ничего не ищет: он решает, КОГДА пора, и составляет задание для нейросети.
Новости, погоду и пересказ делает нейросеть через обычные инструменты (search_internet, get_weather).
"""
import datetime
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import card as card_mod
from core import paths
from core.util import read_json, write_json

log = logging.getLogger("briefing")

MARKER = "[[КАРТОЧКА]]"
DAYS = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")
DIGEST_FROM, DIGEST_TO = 9, 21


class Briefing:
    def __init__(self, config, memory, run, present=lambda: True, ready=lambda: True, path=None,
                 clock=time.time, now=datetime.datetime.now, deliver=lambda payload: None, images=None, fields=None):
        self.config, self.memory, self.run = config, memory, run
        self.deliver, self.images, self.fields = deliver, images, fields
        self.present, self.ready = present, ready
        self.path = path or paths.DATA / "briefing.json"
        self.clock, self.now = clock, now
        self.state = read_json(self.path, {})
        self.started = clock()
        self.running = False
        self._guard = threading.Lock()
        self._extra = None        # погода, курсы и крипта, собранные заранее (одновременно) для текущей сводки
        self.retry_at = 0.0       # после неудачи не дёргаем нейросеть каждые 20 секунд
        self.failures = 0

    # ---------- настройки ----------
    def enabled(self):
        return bool(self.config.get("briefing.enabled", True))

    def at(self):
        raw = str(self.config.get("briefing.time", "00:00") or "00:00")
        try:
            h, m = raw.split(":")
            return max(0, min(23, int(h))), max(0, min(59, int(m)))
        except ValueError:
            return 0, 0

    def news_hours(self):
        try:
            return max(0, min(24, int(self.config.get("briefing.news_hours", 0) or 0)))
        except (TypeError, ValueError):
            return 0

    def speak(self):
        return bool(self.config.get("briefing.speak", True))

    # ---------- когда пора ----------
    def due(self):
        """'morning', 'news' или None."""
        now = self.now()
        if self.clock() - self.started < 20 or self.clock() < self.retry_at or not self.ready() or not self.present():
            return None
        today = now.strftime("%Y-%m-%d")
        h, m = self.at()
        if self.enabled() and self.state.get("day") != today and (now.hour, now.minute) >= (h, m):
            return "morning"
        hours = self.news_hours()
        if hours and DIGEST_FROM <= now.hour < DIGEST_TO and self.memory.facts():
            since = self.clock() - max(self.state.get("news_at", 0), self.state.get("morning_at", 0) + 1200)
            if since >= hours * 3600:
                return "news"
        return None

    def status(self):
        """Человеческое объяснение, почему сводки нет (для настроек и вопроса «почему нет сводки»)."""
        now = self.now()
        today = now.strftime("%Y-%m-%d")
        h, m = self.at()
        if not self.enabled():
            return "Утренняя сводка выключена в настройках."
        if self.state.get("day") == today:
            return "Сегодняшняя сводка уже была, следующая завтра после %02d:%02d." % (h, m)
        if not self.ready():
            return "Нет ключа нейросети."
        if not self.present():
            return "Вы давно не трогали компьютер: жду, когда вернётесь."
        if self.clock() < self.retry_at:
            return "Прошлая попытка не удалась, повторю через %d мин." % max(1, int((self.retry_at - self.clock()) / 60))
        if (now.hour, now.minute) < (h, m):
            return "Ещё рано: сводка в %02d:%02d." % (h, m)
        return "Скоро соберу."

    def now_manual(self):
        """Кнопка «Показать сводку сейчас»: в любое время, если Джей свободен."""
        return self.fire("morning", mark=False)

    def tick(self):
        kind = self.due()
        if kind == "news" and self.config.get("turbo"):
            return None                               # турборежим: свежих новостей нет, а утренняя сводка раз в день приходит
        if kind and self.fire(kind):
            return kind
        return None

    def fire(self, kind, mark=True):
        """Запустить сводку. День отмечается выполненным только после доставки (finish), а не при запуске:
        перебили, сеть упала или ответ не получился — сводка попробует снова."""
        speak = kind == "morning" and self.speak()
        with self._guard:                                 # проверка и установка флага — одним действием: сводку запускают и цикл, и кнопка в окне
            if self.running:
                return False
            self.running = True

        def done(raw):
            try:
                self.finish(kind, raw, speak, mark)
                self.failures = 0
            finally:
                self.running = False

        def fail():
            self.running = False
            if mark:                                      # первая неудача (перебили) повторяется сразу, подряд идущие — с паузой
                self.failures += 1
                if self.failures >= 2:
                    self.retry_at = self.clock() + min(3600, 120 * 2 ** min(self.failures - 2, 5))

        try:
            self._extra = self.prefetch() if kind == "morning" else None
            started = self.run(self.prompt(kind, self._extra), self.label(kind), done, fail)
        except Exception:
            log.exception("сводка: запуск")
            started = False
        if not started:
            self.running = False
            return False
        return True

    @staticmethod
    def label(kind):
        return "Утренняя сводка" if kind == "morning" else "Свежие новости"

    def _save(self):
        try:
            write_json(self.path, self.state)          # антивирус или занятый файл не должны ломать сводку
        except OSError:
            log.exception("сводка: не записал состояние")

    def remember(self, titles):
        """Заголовки прошлых сводок: следующая не повторяет те же новости."""
        recent = list(self.state.get("recent", [])) + [t for t in titles if t]
        self.state["recent"] = recent[-12:]
        self._save()

    # ---------- разбор ответа нейросети ----------
    @staticmethod
    def parse(raw):
        """(голос, карточка|None). Карточка — словарь с проверенными полями; любые огрехи JSON не роняют сводку."""
        raw = str(raw)
        if MARKER in raw:
            voice, _, tail = raw.partition(MARKER)
            card = card_mod.from_json(tail)
        else:                                           # модель забыла маркер: вдруг весь ответ и есть JSON
            card = card_mod.from_json(raw)
            voice = "" if card else raw
        voice = re.sub(r"\[\[ЧАТ\]\]", " ", voice).strip()
        if not card:                                    # сырой JSON вслух не читаем
            voice = re.sub(r"```.*?```", " ", voice, flags=re.S)
            voice = re.sub(r"\{.*\}", " ", voice, flags=re.S).strip()
        return voice, card

    def add_images(self, card):
        """Картинки к новостям: берём og:image статьи. Параллельно и недолго: сводка не должна ждать из-за фотографий."""
        todo = [it for it in card["items"] if it["url"] and not it["image"]]
        if not todo or not self.images:
            return
        pool = ThreadPoolExecutor(max_workers=4)
        try:
            futures = [(it, pool.submit(self.images, it["url"])) for it in todo]
            deadline = time.monotonic() + 9
            for it, future in futures:
                try:
                    it["image"] = future.result(timeout=max(0.1, deadline - time.monotonic())) or ""
                except Exception:
                    it["image"] = ""
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def mark(self, kind):
        if kind == "morning":
            self.state.update(day=self.now().strftime("%Y-%m-%d"), morning_at=self.clock())
        else:
            self.state["news_at"] = self.clock()
        self._save()

    def finish(self, kind, raw, speak, mark=True):
        """Ответ нейросети готов: собрать карточку, картинки и отдать приложению (оно откроет окно и прочитает)."""
        voice, card = self.parse(raw)
        if kind == "morning":
            card = self.enrich(card)
        if card:
            self.add_images(card)
            self.remember([it["title"] for it in card.get("items", [])])
        elif kind == "news":
            log.info("новостей нет или ответ без карточки")
            if mark:
                self.mark(kind)                      # пусто тоже ответ: не спрашиваем снова каждые 20 секунд
            return
        payload = {"kind": kind, "label": self.label(kind), "card": card, "voice": voice, "speak": speak,
                   "text": voice or re.sub(r"\s+", " ", str(raw)).strip()[:1500]}
        try:
            self.deliver(payload)
        except Exception:
            log.exception("доставка сводки")          # всё равно отмечаем: иначе сводка будет пересоздаваться по кругу
        if mark:
            self.mark(kind)

    def prefetch(self):
        """Погода, курсы и крипта до запроса к нейросети и одновременно: ей остаётся только отобрать новости, а не гонять инструменты по кругу."""
        if not self.fields:
            return None
        try:
            return self.fields(bool(self.config.get("briefing.crypto", True))) or None
        except Exception:
            log.exception("данные для сводки")
            return None

    @staticmethod
    def facts_text(extra):
        """Собранные данные одной строкой для голосового текста."""
        def rows(items):
            return ", ".join(" ".join(str(r.get(k)) for k in ("name", "value", "price", "delta") if r.get(k)) for r in items or [] if isinstance(r, dict))
        parts = []
        w = (extra or {}).get("weather")
        if isinstance(w, dict):
            parts.append("погода: " + " ".join(str(w.get(k)) for k in ("city", "temp", "text", "details") if w.get(k)))
        if extra and extra.get("rates"):
            parts.append("курсы: " + rows(extra["rates"]))
        if extra and extra.get("crypto"):
            parts.append("крипта: " + rows(extra["crypto"]))
        return "; ".join(parts)

    def enrich(self, card):
        """Погода, курсы и крипта берутся напрямую из источников и ставятся в карточку, что бы ни написала нейросеть: так в утренней
        сводке они есть всегда и без выдуманных цифр. Если источников нет совсем, остаётся то, что вернула нейросеть."""
        if not self.fields:
            return card
        extra = self._extra
        self._extra = None
        if extra is None:
            try:
                extra = self.fields(bool(self.config.get("briefing.crypto", True)))
            except Exception:
                log.exception("данные для сводки")
                extra = {}
        if not extra:
            return card
        base = dict(card or {})
        name = self.config.get("user_name") or ""
        hello = "Доброе утро" if self.now().hour < 12 else "Добрый день" if self.now().hour < 18 else "Добрый вечер"
        base.setdefault("label", self.label("morning"))
        base["greeting"] = base.get("greeting") or hello + (", " + name if name else "")
        base.update(extra)
        return card_mod.clean(base) or card

    # ---------- задание для нейросети ----------
    def interests(self):
        return [f["text"] for f in self.memory.facts()[-60:]]

    def prompt(self, kind, extra=None):
        now = self.now()
        city = self.config.get("city") or ""
        name = self.config.get("user_name") or ""
        facts = self.interests()
        known = ("Что я знаю о человеке (интересы ищи здесь): " + "; ".join(facts)) if facts else \
            "Об интересах человека пока ничего не записано."
        prev = self.state.get("recent", [])
        repeat = ("\nУже было в прошлых сводках, не повторяй: " + " | ".join(prev)) if prev else ""
        head = f"Это автоматический запрос, пользователь его не писал. Сейчас {now:%d.%m.%Y}, {DAYS[now.weekday()]}, {now:%H:%M}."
        schema = (
            "Формат ответа строго такой: сначала короткий голосовой текст, затем отдельной строкой " + MARKER + ", затем ОДИН JSON "
            "без пояснений и без ``` в таком виде: "
            '{"greeting":"заголовок карточки, например «Доброе утро, Ваня»","weather":{"temp":"−3°","text":"облачно, лёгкий снег",'
            '"icon":"sun|partly|cloud|rain|snow|storm|fog","city":"Москва","details":"ощущается как −7°, днём до −1°"},'
            '"items":[{"topic":"интерес человека, к которому относится новость","title":"заголовок","text":"1–2 предложения сути",'
            '"source":"название издания","url":"https://адрес статьи","image":""}],"rates":[{"name":"Доллар","value":"78,52 ₽","delta":"+0,31","dir":"up|down|flat"}],"reminders":["что запланировано на сегодня"],"tip":{"kind":"Совет дня|Факт дня|Прикол дня","text":"одна короткая полезная или забавная штука"}}. '
            "Пока ищешь, ничего не пиши, только вызывай инструменты; текст пиши один раз, в конце. "
            "В items только то, что реально нашёл в поиске, с настоящими адресами статей; не выдумывай новости и ссылки; поле image оставь пустым.")
        if kind == "morning":
            crypto_ask = ", курс биткоина и эфириума через get_crypto (в голосовом тексте одной фразой)" if self.config.get("briefing.crypto", True) else ""
            ask = (
                f"Сделай утреннюю сводку{(' для ' + name) if name else ''}. {known}\n"
                "Подбирай новости строго под интересы человека из фактов выше: по 2–4 главным интересам вызови get_news (подходящая category и query: слова по-английски и по-русски) и выбери самые интересные "
                "свежие новости, по 1–2 на интерес, всего 3–5. Новости только из крупных, независимых изданий (через get_news), "
                "перескажи англоязычные по-русски. Другие источники не используй; "
                "если get_news недоступен, ищи через search_internet и бери только нормальные независимые издания. "
                + (f"Погода, курсы и крипта УЖЕ собраны, инструменты для них не вызывай, цифры в JSON не пиши (их добавит приложение), а в голосовом тексте опирайся на эти данные: {self.facts_text(extra)}. Проверь list_timers: напоминания на сегодня положи в reminders. "
                   if extra else
                   f"Погоду возьми через get_weather{(' для города ' + city) if city else ''}, курсы доллара, евро и юаня через get_rates (положи в rates){crypto_ask}. Проверь list_timers: напоминания на сегодня положи в reminders. ")
                + "Все нужные инструменты (get_news по каждому интересу, list_timers) вызови сразу ВСЕ ОДНИМ ходом, одновременно, а не по очереди. В tip положи одну короткую полезную или забавную штуку на сегодня (лайфхак для компьютера, любопытный факт, шутка; без выдумок и без политики).\n"
                "Голосовой текст: 4–6 коротких разговорных предложений: погода одной фразой, курс доллара и евро одной фразой и 2–3 самые интересные новости по одной фразе. "
                "Не здоровайся и не говори «сводка готова»: это скажу я.\n" + schema + " "
                "Если интересов не записано, дай погоду и главные новости дня, а в голосовом тексте один раз предложи сказать «запомни, что я интересуюсь …», чтобы сводка была по теме.")
        else:
            ask = (
                f"Найди одну-две действительно свежие и интересные новости по темам человека. {known}\n"
                "Сделай search_internet по одной-двум его темам (в разные разы выбирай разные). "
                "Голосовой текст оставь пустым (сразу пиши " + MARKER + "), погоду, rates и reminders не заполняй. " + schema + " "
                "Если свежего и интересного нет, items оставь пустым списком.")
        return f"{head}\n{ask}{repeat}"

    def loop(self, stop):
        while not stop.wait(20):
            try:
                self.tick()
            except Exception:
                log.exception("сводка")
