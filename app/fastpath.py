"""Быстрый путь: частые команды выполняются на компьютере сразу, без нейросети.

Узнаём только то, что сказано однозначно: «громкость 40», «выключи звук», «следующий трек», «открой GTA 5».
Всё остальное (и любое сомнение) уходит в нейросеть, как раньше. Программы сопоставляются с тем, что нашло сканирование:
у каждой есть варианты названия (как пишется, как читается по-русски, сокращение, цифры словами), плюс то, чему Джей
научился сам: если нейросеть однажды поняла «мою любимую гташку» как GTA V, в следующий раз это откроется мгновенно.
"""
import datetime
import difflib
import logging
import re

from core import paths
from core.util import read_json, write_json

log = logging.getLogger("fast")

FILLERS = {"пожалуйста", "плиз", "джей", "мне", "давай", "ну", "а", "можешь", "можно", "быстро", "ка", "тогда", "и", "же", "бы"}
APP_WORDS = {"мою", "мой", "моё", "мое", "свою", "свой", "любимую", "любимый", "любимое", "программу", "приложение", "игру",
             "игрушку", "прогу", "программа", "игра", "эту", "ту", "нашу", "наш", "нашего"}
OPEN_VERBS = ("открой", "запусти", "включи", "запускай", "стартани", "пусти", "загрузи", "зайди в", "заходи в", "открывай")

UNITS = {"ноль": 0, "один": 1, "одна": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6, "семь": 7,
         "восемь": 8, "девять": 9, "десять": 10, "одиннадцать": 11, "двенадцать": 12, "тринадцать": 13, "четырнадцать": 14,
         "пятнадцать": 15, "шестнадцать": 16, "семнадцать": 17, "восемнадцать": 18, "девятнадцать": 19}
TENS = {"двадцать": 20, "тридцать": 30, "сорок": 40, "пятьдесят": 50, "шестьдесят": 60, "семьдесят": 70, "восемьдесят": 80,
        "девяносто": 90}
ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9", "x": "10"}

# как люди называют привычные программы вслух (ключ: слово в настоящем названии)
SPOKEN = {
    "chrome": ["хром", "гугл хром"], "firefox": ["фаерфокс", "файрфокс", "лиса"], "edge": ["эдж", "едж"],
    "steam": ["стим"], "discord": ["дискорд"], "telegram": ["телеграм", "телега"], "spotify": ["спотифай", "спотик"],
    "whatsapp": ["вотсап", "ватсап", "вацап"], "viber": ["вайбер"], "skype": ["скайп"], "zoom": ["зум"],
    "word": ["ворд"], "excel": ["эксель", "иксель"], "powerpoint": ["повер поинт", "пауэрпоинт"], "outlook": ["аутлук"],
    "notepad": ["блокнот"], "calculator": ["калькулятор"], "paint": ["пейнт", "паинт"],
    "visual studio code": ["вс код", "вскод", "код"], "pycharm": ["пайчарм", "пичарм"], "obs": ["обс"],
    "vlc": ["влс", "вэлси"], "yandex": ["яндекс"], "youtube": ["ютуб"], "epic games": ["эпик", "эпик геймс"],
    "battle.net": ["батл нет", "близзард"], "minecraft": ["майнкрафт", "майн"], "counter strike": ["кс", "контра", "кэс"],
    "dota": ["дота"], "grand theft auto": ["гта", "ге те а"], "league of legends": ["лига легенд", "лол"],
    "valorant": ["валорант"], "fortnite": ["фортнайт"], "rust": ["раст"], "tiktok": ["тикток"],
}
LATIN = {"a": "а", "b": "б", "c": "к", "d": "д", "e": "е", "f": "ф", "g": "г", "h": "х", "i": "и", "j": "дж", "k": "к",
         "l": "л", "m": "м", "n": "н", "o": "о", "p": "п", "q": "к", "r": "р", "s": "с", "t": "т", "u": "у", "v": "в",
         "w": "в", "x": "кс", "y": "и", "z": "з"}
DIGRAPHS = (("sch", "ш"), ("sh", "ш"), ("ch", "ч"), ("ph", "ф"), ("th", "т"), ("ck", "к"), ("kh", "х"), ("oo", "у"),
            ("ee", "и"), ("ou", "у"), ("qu", "кв"), ("zh", "ж"))
MAX_LEARNED = 300


def canon(text):
    text = str(text or "").lower().replace("ё", "е").replace("%", " процентов ")
    return " ".join(re.findall(r"[a-zа-я0-9.]+", text)).strip(" .")


def to_number(words):
    """«сорок пять» → 45, «сто» → 100, «40» → 40; иначе None."""
    if not words:
        return None
    if len(words) == 1 and words[0].isdigit():
        return int(words[0])
    if words == ["сто"]:
        return 100
    total = 0
    for i, w in enumerate(words):
        if w in TENS and i == 0:
            total += TENS[w]
        elif w in UNITS and (i == len(words) - 1) and (i == 0 or words[0] in TENS) and (i == 0 or UNITS[w] < 10):
            total += UNITS[w]
        else:
            return None
    return total


def phon(text):
    """Ключ для сравнения «как звучит»: латиница → русская запись, цифры словами → цифры, пустые различия сглажены."""
    tokens = canon(text).split()
    words = [ROMAN.get(w, w) if len(tokens) > 1 else w for w in tokens]
    # цифры словами («гта пять» → «гта 5»)
    out, i = [], 0
    while i < len(words):
        for size in (2, 1):
            n = to_number(words[i:i + size]) if i + size <= len(words) else None
            if n is not None and not words[i].isdigit():
                out.append(str(n))
                i += size
                break
        else:
            out.append(words[i])
            i += 1
    text = " ".join(out)
    for src, dst in DIGRAPHS:
        text = text.replace(src, dst)
    text = "".join(LATIN.get(c, c) for c in text)
    text = text.replace("й", "и").replace("э", "е").replace("ъ", "").replace("ь", "").replace("ы", "и").replace("я", "иа")
    text = re.sub(r"(.)\1+", r"\1", text)                      # двойные буквы: «касса» = «каса»
    return re.sub(r"[^а-я0-9 ]", "", text).strip()


def acronym(name):
    words = [w for w in canon(name).split() if w not in ("the", "of", "and", "for")]
    if len(words) < 3:
        return ""
    letters = "".join(w[0] for w in words if not w.isdigit() and w not in ROMAN)
    tail = [ROMAN.get(w, w) for w in words if w.isdigit() or w in ROMAN]
    return (letters + " " + " ".join(tail)).strip() if len(letters) >= 2 else ""


class Hit:
    def __init__(self, tool, args, speak=False, kind=""):
        self.tool, self.args, self.speak, self.kind = tool, args, speak, kind

    def __repr__(self):
        return f"Hit({self.tool}, {self.args})"


class FastPath:
    def __init__(self, catalog, config=None, learned_path=None):
        self.catalog, self.config = catalog, config
        self.learned_path = learned_path or paths.DATA / "aliases.json"
        raw = read_json(self.learned_path, {})
        self.learned = {str(k): str(v) for k, v in raw.items() if isinstance(v, str)}
        self._stamp, self._index = None, {}

    # ---------- громкость, звук, музыка ----------
    def system_command(self, words):
        t = " ".join(words)
        for rule in self._rules:
            m = rule[0].match(t)
            if m:
                hit = rule[1](m)
                if hit:
                    return hit
        return None

    @staticmethod
    def _level(group):
        if group in ("максимум", "максимальную", "максимальная", "полную", "полная", "на максимум", "на полную"):
            return 100
        if group in ("минимум", "минимальную", "минимальная", "на минимум"):
            return 0
        if group in ("половину", "пополам", "на половину", "половина"):
            return 50
        return to_number(group.split())

    def _rand_number(self, m):
        lo, hi = self._level(m.group(1)), self._level(m.group(2))
        if lo is None or hi is None:
            return None
        return Hit("random_pick", {"kind": "number", "low": lo, "high": hi}, True, "random")

    def _awake(self, m):
        minutes = 0
        if m.group(3):
            minutes = 30 if m.group(3) == "полчаса" else 60
        elif m.group(2):
            n = self._level(m.group(1))
            if n is None or n <= 0:
                return None
            minutes = n * 60 if m.group(2).startswith("час") else n
        return Hit("keep_awake", {"action": "on", "minutes": minutes}, True, "awake")

    def _power_later(self, m):
        verb = {"выключи": "shutdown", "перезагрузи": "restart", "усыпи": "sleep"}[m.group(1)]
        if m.group(3) is None and m.group(4) is None:
            return None
        if m.group(4):
            minutes = 30 if m.group(4) == "полчаса" else 60
        else:
            n = self._level(m.group(2))
            if n is None or n <= 0:
                return None
            minutes = n * 60 if m.group(3).startswith("час") else n
        return Hit("power", {"action": verb, "minutes": minutes}, True, "power")

    def _build_rules(self):
        number = r"((?:сто|ноль|один|одна|два|две|три|четыре|пять|шесть|семь|восемь|девять|десять|одиннадцать|двенадцать|тринадцать|" \
                 r"четырнадцать|пятнадцать|шестнадцать|семнадцать|восемнадцать|девятнадцать|двадцать|тридцать|сорок|пятьдесят|" \
                 r"шестьдесят|семьдесят|восемьдесят|девяносто)(?: (?:один|одна|два|две|три|четыре|пять|шесть|семь|восемь|девять))?|\d{1,3})"
        word = r"(максимум|максимальную|минимум|минимальную|полную|половину|пополам)"
        pct = r"(?: процентов| процента| процент)?"
        vol = r"(?:громкость|звук|громкость звука)"
        set_v = r"(?:(?:сделай|поставь|установи|выставь|включи|поставь мне|сделай мне) )?"
        up = r"(?:громче|погромче|прибавь(?: звук| громкость)?|увеличь(?: звук| громкость)?|добавь(?: звук| громкость)?|подними(?: звук| громкость)?|сделай громче)"
        down = r"(?:тише|потише|убавь(?: звук| громкость)?|уменьши(?: звук| громкость)?|опусти(?: звук| громкость)?|сделай тише)"

        def lvl(m):
            n = self._level(m.group(1))
            return Hit("set_volume", {"level": n}, True, "volume") if n is not None and 0 <= n <= 100 else None

        def step(sign):
            def run(m):
                tail = (m.group(1) or "").strip()
                if tail and tail.isdigit():
                    amount = int(tail)
                elif tail:
                    amount = to_number(tail.split())
                else:
                    amount = None
                if tail and amount is None:
                    return None
                if amount is None:
                    amount = 25 if m.groupdict().get("big") else 5 if m.groupdict().get("little") else 10
                return Hit("set_volume", {"change": sign * min(amount, 100)}, True, "volume") if amount else None
            return run

        return [
            (re.compile(rf"^{set_v}{vol}(?: на| в| до)? {number}{pct}$"), lvl),
            (re.compile(rf"^{set_v}{vol}(?: на| в| до)? {word}$"), lvl),
            (re.compile(rf"^(?:сделай |поставь )?(?:на )?{word} {vol}$"), lvl),
            (re.compile(rf"^(?:сделай |поставь )?{vol} на максимум$"), lambda m: Hit("set_volume", {"level": 100}, True, "volume")),
            (re.compile(rf"^(?:чуть|немного|слегка|капельку) (?:{up})$"), lambda m: Hit("set_volume", {"change": 5}, True, "volume")),
            (re.compile(rf"^(?:чуть|немного|слегка|капельку) (?:{down})$"), lambda m: Hit("set_volume", {"change": -5}, True, "volume")),
            (re.compile(rf"^(?:намного|сильно|значительно) (?:{up})$"), lambda m: Hit("set_volume", {"change": 25}, True, "volume")),
            (re.compile(rf"^(?:намного|сильно|значительно) (?:{down})$"), lambda m: Hit("set_volume", {"change": -25}, True, "volume")),
            (re.compile(rf"^(?:{up})(?: на {number}{pct})?$"), step(1)),
            (re.compile(rf"^(?:{down})(?: на {number}{pct})?$"), step(-1)),
            (re.compile(r"^(?:какая|сколько|скажи) (?:сейчас )?(?:громкость|звук)(?: сейчас)?$"), lambda m: Hit("set_volume", {}, True, "volume")),
            (re.compile(r"^(?:выключи|отключи|убери|вырубай|заглуши|отрубай) (?:звук|громкость|весь звук)$|^(?:без звука|мьют|замьють|тишина)$"),
             lambda m: Hit("mute", {"enable": True}, False, "mute")),
            (re.compile(r"^(?:включи|верни|включай|включи обратно|верни обратно) (?:звук|громкость)(?: обратно)?$|^(?:размьють|анмьют)$"),
             lambda m: Hit("mute", {"enable": False}, False, "mute")),
            (re.compile(r"^(?:пауза|поставь на паузу|на паузу|останови музыку|поставь музыку на паузу|пауза музыке|пауза музыка)$"),
             lambda m: Hit("media_key", {"action": "play_pause"}, False, "media")),
            (re.compile(r"^(?:продолжи|возобнови|продолжай) (?:музыку|воспроизведение|песню|трек)$"),
             lambda m: Hit("media_key", {"action": "play_pause"}, False, "media")),
            (re.compile(r"^(?:(?:включи|поставь|переключи|давай) )?(?:следующий|следующую|другой|другую|новый|новую) (?:трек|песню|песня|композицию)$|^(?:следующий|следующая) (?:трек|песня)$|^переключи (?:трек|песню)$|^скипни$|^скип$"),
             lambda m: Hit("media_key", {"action": "next"}, False, "media")),
            (re.compile(r"^(?:покажи |дай |включи |собери |запусти |скажи |прочитай )?(?:мне )?(?:сводку|сводка|утреннюю сводку|что нового|почему нет сводки|где сводка)(?: сейчас| на сегодня)?$"),
             lambda m: Hit("show_briefing", {}, False, "device")),
            (re.compile(r"^(?:включи|открой|запусти|поставь|давай)(?: мне)? (?:яндекс[ .-]?музык\w+|мою волну|мою яндекс волну)$|^(?:яндекс[ .-]?музыка|моя волна)$"),
             lambda m: Hit("yandex_music", {"what": "wave"}, True, "music")),
            (re.compile(r"^(?:включи|поставь|запусти|давай|включай)(?: мне)? (?:(?:мою |мои )?(?:понравивш\w+|любим\w+|лайкнут\w+|избранн\w+)(?: музык\w+| песни| песен| треки| треков)?|"
                        r"(?:то|все|всё),? (?:что|которое) мне (?:понравилось|нравится)|что мне (?:понравилось|нравится)|мне нравится|мою музыку|мои треки)$|"
                        r"^(?:включи|открой) (?:яндекс[ .-]?музык\w+) (?:мне нравится|понравивш\w+|любим\w+)$"),
             lambda m: Hit("yandex_music", {"what": "liked"}, True, "music")),
            (re.compile(r"^(?:продолжи|продолжай|возобнови|досмотри|включи)(?: мне)?(?: смотреть)? (?:(?:мой |тот |наш )?(?:последний |прошлый )?(?:фильм|сериал)|(?:то,? )?(?:что|который) я (?:смотрел|смотрела)(?: вчера)?)(?: с того же места| с того места,? ?(?:где (?:я )?остановился)?| на том же месте)?$|"
                        r"^(?:продолжи|продолжай|возобнови|досмотри)(?: смотреть)?(?: (?:фильм|сериал|кино))? с того (?:же )?места,? ?(?:где (?:я )?остановился)?$"),
             lambda m: Hit("continue_watching", {"what": "film"}, True, "watch") if not re.match(r"включи (?:мне )?(?:фильм|сериал)$", m.string) else None),
            (re.compile(r"^(?:(?:продолжи|продолжай|возобнови|досмотри)(?: мне)? (?:последнее |прошлое |то )?|включи (?:мне )?(?:последнее |прошлое ))видео(?: с того же места)?$"),
             lambda m: Hit("continue_watching", {"what": "video"}, True, "watch")),
            (re.compile(r"^(?:продолжи|продолжай) смотреть$"),
             lambda m: Hit("continue_watching", {"what": "any"}, True, "watch")),
            (re.compile(r"^(?:что|какой фильм|какой сериал) я (?:смотрел|смотрела)(?: вчера| недавно| последним)?$"),
             lambda m: Hit("continue_watching", {"what": "show"}, True, "watch")),
            (re.compile(r"^(?:который час|сколько (?:сейчас )?времени|скажи время|сколько натикало|время)$"),
             lambda m: Hit("clock", {"part": "time"}, True, "clock")),
            (re.compile(r"^(?:какое (?:сегодня )?число|какая (?:сегодня )?дата|какое сегодня число|скажи дату|дата)$"),
             lambda m: Hit("clock", {"part": "date"}, True, "clock")),
            (re.compile(r"^(?:какой (?:сегодня )?день(?: недели)?|какой день сегодня)$"),
             lambda m: Hit("clock", {"part": "weekday"}, True, "clock")),
            (re.compile(r"^(?:подбрось|брось|кинь|кидай) (?:монетку|монету)$|^орел или решка$"),
             lambda m: Hit("random_pick", {"kind": "coin"}, True, "random")),
            (re.compile(r"^(?:брось|кинь|кидай|подбрось) (?:кубик|кость)$"),
             lambda m: Hit("random_pick", {"kind": "dice"}, True, "random")),
            (re.compile(rf"^(?:случайное )?число от {number} до {number}$"),
             lambda m: self._rand_number(m)),
            (re.compile(r"^(включи|запусти|подключи|выключи|отключи|останови) (?:мой |личный )?(?:vpn|впн)$"),
             lambda m: Hit("vpn", {"enable": m.group(1) in ("включи", "запусти", "подключи")}, True, "vpn")),
            (re.compile(r"^(?:работает ли|как там|что с|статус) (?:мой |личный )?(?:vpn|впн)$|^(?:vpn|впн) (?:работает|включен|включён)$"),
             lambda m: Hit("vpn", {}, True, "vpn")),
            (re.compile(r"^(?:запусти|включи|начни|начинай|давай) (?:уборку|пылесос|робот[- ]?пылесос)$|^(?:пропылесось|пылесос поехали|пылесос за работу)$"),
             lambda m: Hit("home", {"device": "пылесос", "action": "start"}, True, "home")),
            (re.compile(r"^(?:останови|выключи|заверши|хватит) (?:уборку|пылесос|робот[- ]?пылесос)$|^пылесос стоп$"),
             lambda m: Hit("home", {"device": "пылесос", "action": "stop"}, True, "home")),
            (re.compile(r"^(?:поставь )?(?:пылесос|уборку) на паузу$|^пауза пылесос$"),
             lambda m: Hit("home", {"device": "пылесос", "action": "pause"}, True, "home")),
            (re.compile(r"^(?:пылесос|робот[- ]?пылесос) (?:домой|на базу|на станцию|на зарядку)$|^(?:отправь|верни|отправь домой) (?:пылесос|робота[- ]?пылесос)(?: домой| на базу| на станцию| на зарядку)?$"),
             lambda m: Hit("home", {"device": "пылесос", "action": "home"}, True, "home")),
            (re.compile(r"^(?:найди|где) (?:мой |робот[- ]?)?пылесос$"),
             lambda m: Hit("home", {"device": "пылесос", "action": "find"}, True, "home")),
            (re.compile(r"^(?:какой )?заряд (?:у )?пылесоса$|^что с пылесосом$|^как (?:там )?пылесос$"),
             lambda m: Hit("home", {"device": "пылесос", "action": "status"}, True, "home")),
            (re.compile(r"^(?:как|что с|статус) (?:мой |наш )?(?:сервер|сервером|убунту)$|^(?:сервер|убунту) (?:работает|жив)$|^состояние сервера$"),
             lambda m: Hit("server_status", {}, True, "server")),
            (re.compile(r"^(?:выключи|погаси|отключи) (?:экран|монитор|дисплей)$"),
             lambda m: Hit("display_off", {}, False, "display")),
            (re.compile(rf"^не давай (?:компьютеру |пк |ноутбуку )?(?:засыпать|уснуть|спать)(?: (?:на )?{number} (минуту|минуты|минут|час|часа|часов)|(?: на)? (полчаса|час))?$"),
             lambda m: self._awake(m)),
            (re.compile(r"^(?:можно засыпать|отмени не давай засыпать|верни сон|отбой сну)$"),
             lambda m: Hit("keep_awake", {"action": "off"}, True, "awake")),
            (re.compile(r"^(?:прокрути|пролистай|листай|скролль|крути) (?:страницу |вкладку )?(вниз|вверх)$|^(вниз|вверх)$"),
             lambda m: Hit("scroll", {"direction": "down" if "вниз" in m.string else "up"}, False, "scroll")),
            (re.compile(r"^(?:прокрути |пролистай |перейди )?(?:в начало|наверх)(?: страницы)?$"),
             lambda m: Hit("scroll", {"direction": "top"}, False, "scroll")),
            (re.compile(r"^(?:прокрути |пролистай |перейди )?(?:в конец|в самый низ|вниз до конца)(?: страницы)?$"),
             lambda m: Hit("scroll", {"direction": "bottom"}, False, "scroll")),
            (re.compile(r"^(?:какие|покажи) (?:у меня )?списки$"),
             lambda m: Hit("lists", {"action": "all"}, True, "lists")),
            (re.compile(r"^(?:что (?:у меня )?в списке|покажи список|прочитай список) ?(покупок|дел|задач|продуктов)?$"),
             lambda m: Hit("lists", {"action": "show", "list": m.group(1) or "дела"}, True, "lists")),
            (re.compile(r"^добавь в список (покупок|дел|задач|продуктов) (.{2,80})$"),
             lambda m: Hit("lists", {"action": "add", "list": m.group(1), "item": m.group(2)}, True, "lists")),
            (re.compile(r"^добавь (.{2,60}) в список (покупок|дел|задач|продуктов)$"),
             lambda m: Hit("lists", {"action": "add", "list": m.group(2), "item": m.group(1)}, True, "lists")),
            (re.compile(r"^(?:вычеркни|убери из списка|удали из списка) (.{2,60}?)(?: из списка(?: покупок| дел)?)?$"),
             lambda m: Hit("lists", {"action": "remove", "list": "покупки" if "покуп" in m.string else "дела", "item": m.group(1)}, True, "lists")),
            (re.compile(rf"^(?:включи )?(?:фокус|помодоро)(?: на {number} (минут|минуты|минуту))?$"),
             lambda m: Hit("focus_session", {"minutes": (self._level(m.group(1)) if m.group(1) else 25) or 25}, True, "focus")),
            (re.compile(r"^(?:останови|выключи|отмени) (?:фокус|помодоро)$"),
             lambda m: Hit("focus_session", {"action": "stop"}, True, "focus")),
            (re.compile(r"^сколько (?:дней )?до нового года$"),
             lambda m: Hit("days_until", {"date": f"{datetime.date.today().year + 1}-01-01"}, True, "clock")),
            (re.compile(r"^какие (?:есть )?обновления(?: программ)?$|^что можно обновить$"),
             lambda m: Hit("app_updates", {"action": "list"}, True, "updates")),
            (re.compile(r"^(?:выключи|выруби|вырубай|отключи|заверши работу)(?: мне)? (?:компьютер|комп|пк|ноутбук|ноут|систему|работу)$"),
             lambda m: Hit("power", {"action": "shutdown"}, False, "power")),
            (re.compile(r"^(?:перезагрузи|перезапусти|рестарт)(?: мне)? (?:компьютер|комп|пк|ноутбук|ноут)$"),
             lambda m: Hit("power", {"action": "restart"}, False, "power")),
            (re.compile(r"^(?:усыпи(?: мне)? (?:компьютер|комп|пк|ноутбук|ноут)|переведи в сон|отправь в сон|в спящий режим|спящий режим)$"),
             lambda m: Hit("power", {"action": "sleep"}, False, "power")),
            (re.compile(r"^(?:заблокируй|залочь)(?: компьютер| комп| пк| экран| ноутбук| ноут)?$"),
             lambda m: Hit("power", {"action": "lock"}, False, "power")),
            (re.compile(r"^(?:отмени|отмена|отключи|убери) (?:выключение|перезагрузку|отложенное выключение)$"),
             lambda m: Hit("power", {"action": "cancel"}, True, "power")),
            (re.compile(rf"^(выключи|перезагрузи|усыпи)(?: мне)?(?: компьютер| комп| пк| ноутбук| ноут)? через (?:{number} (минуту|минуты|минут|час|часа|часов)|(полчаса|час))$"),
             lambda m: self._power_later(m)),
            (re.compile(r"^(?:закрой|закрывай|закрыть) (?:эту |текущую |активную )?вкладку$"),
             lambda m: Hit("browser_tabs", {"action": "close_current"}, False, "tabs")),
            (re.compile(r"^(?:закрой|закрывай|закрыть|убери) (?:все|всё|любые) (?:мои |открытые |лишние )?вкладки(?: в (?:браузере|хроме|эдже))?$"),
             lambda m: Hit("browser_tabs", {"action": "close_all"}, False, "tabs")),
            (re.compile(r"^(?:закрой|закрывай|убери) (?:все |все остальные |остальные |другие |прочие )(?:остальные |другие |прочие )?вкладки(?:, | )?(?:кроме этой|кроме текущей)?$|^оставь (?:только )?(?:эту|текущую) вкладку$|^закрой все кроме этой вкладки$"),
             lambda m: Hit("browser_tabs", {"action": "close_others"}, False, "tabs") if "кроме" in m.string or "остальн" in m.string or "друг" in m.string or "проч" in m.string or m.string.startswith("оставь") else Hit("browser_tabs", {"action": "close_all"}, False, "tabs")),
            (re.compile(r"^(?:какие|покажи|что за|скажи) (?:у меня )?(?:открыты )?вкладки(?: открыты)?$"),
             lambda m: Hit("browser_tabs", {"action": "list"}, True, "tabs")),
            (re.compile(r"^(?:включи |включи режим |режим )?(?:не беспокоить|без уведомлений|тишина уведомлений)$|^(?:выключи|отключи) уведомления$"),
             lambda m: Hit("notifications", {"state": "off"}, True, "device")),
            (re.compile(r"^(?:включи|верни|включай) уведомления$|^(?:выключи|отключи) (?:режим )?не беспокоить$"),
             lambda m: Hit("notifications", {"state": "on"}, True, "device")),
            (re.compile(r"^(?:что|чем) я (?:делал|занимался|открывал)(?: (сегодня|вчера|на этой неделе))?$|^(?:покажи )?(?:журнал|историю) (?:действий|за сегодня)$"),
             lambda m: Hit("recall_activity", {"when": {"вчера": "yesterday", "на этой неделе": "week"}.get(m.group(1) or "", "today")}, True, "memory")),
            (re.compile(r"^запомни (?:эту )?(?:страницу|сайт|вкладку) (?:как |под названием |под именем )?(.{2,30})$"),
             lambda m: Hit("bookmark", {"action": "save", "name": m.group(1).strip()}, True, "memory")),
            (re.compile(r"^(?:какие|покажи|список) (?:у меня )?закладки$"),
             lambda m: Hit("bookmark", {"action": "list"}, True, "memory")),
            (re.compile(r"^(?:покажи |открой |дай )?(?:мой (?:пк|компьютер|комп)|характеристики(?: компьютера| пк)?|статистику(?: компьютера| пк)?|"
                        r"загрузку(?: компьютера| пк)?)$|^(?:что у меня за (?:комп|компьютер|железо|пк)|как загружен (?:компьютер|комп|пк))$"),
             lambda m: Hit("pc_report", {"part": "all"}, True, "device")),
            (re.compile(r"^(?:включи|выключи|отключи) (вайфай|wifi|wi fi|блютуз|bluetooth|блютус)$"),
             lambda m: Hit("radio", {"kind": "bluetooth" if m.group(1)[:3] in ("блю", "blu") else "wifi",
                                     "state": "on" if m.string.startswith("включи") else "off"}, True, "device")),
            (re.compile(r"^(?:режим |включи режим |включи )?(?:экономии энергии|экономии заряда|энергосбережения)$"), lambda m: Hit("power_plan", {"plan": "saver"}, True, "device")),
            (re.compile(r"^(?:включи |режим )(?:высокой производительности|максимальной производительности|производительности)$"),
             lambda m: Hit("power_plan", {"plan": "high"}, True, "device")),
            (re.compile(r"^(?:создай |открой )?(?:новый|ещё один|еще один) рабочий стол$"), lambda m: Hit("virtual_desktop", {"action": "new"}, True, "device")),
            (re.compile(r"^(?:перейди |переключись )?(?:на )?(?:следующий) рабочий стол$"), lambda m: Hit("virtual_desktop", {"action": "next"}, True, "device")),
            (re.compile(r"^(?:перейди |переключись )?(?:на )?(?:предыдущий|прошлый) рабочий стол$"), lambda m: Hit("virtual_desktop", {"action": "previous"}, True, "device")),
            (re.compile(r"^(?:открой |покажи )?историю буфера(?: обмена)?$"), lambda m: Hit("shortcut", {"name": "clipboard_history"}, True, "device")),
            (re.compile(r"^(?:отмени (?:последнее|последнее действие|это действие)|верни назад)$"), lambda m: Hit("shortcut", {"name": "undo"}, True, "device")),
            (re.compile(r"^(?:верни|открой) закрытую вкладку$"), lambda m: Hit("shortcut", {"name": "reopen_tab"}, True, "device")),
            (re.compile(r"^(?:сделай |сними )?(?:скриншот|снимок экрана|скрин)(?: экрана)?$"), lambda m: Hit("screen", {"action": "screenshot"}, True, "device")),
            (re.compile(r"^(?:включи |сделай |поставь )?(?:тёмную|темную|темный|тёмный) (?:тему|режим)$"), lambda m: Hit("screen", {"action": "dark"}, True, "device")),
            (re.compile(r"^(?:включи |сделай |поставь )?(?:светлую|светлый) (?:тему|режим)$"), lambda m: Hit("screen", {"action": "light"}, True, "device")),
            (re.compile(r"^(?:сделай |поставь )?яркость(?: на| в| до)? " + number + pct + "$"),
             lambda m: Hit("screen", {"action": "brightness", "level": to_number(m.group(1).split())}, True, "device") if to_number(m.group(1).split()) is not None else None),
            (re.compile(r"^(?:сделай )?(?:ярче|поярче|добавь яркость|увеличь яркость|прибавь яркость)$"), lambda m: Hit("screen", {"action": "brightness", "change": 15}, True, "device")),
            (re.compile(r"^(?:сделай )?(?:темнее|потемнее|тусклее|убавь яркость|уменьши яркость|убери яркость)$"), lambda m: Hit("screen", {"action": "brightness", "change": -15}, True, "device")),
            (re.compile(r"^(?:(?:включи|поставь|верни|давай) )?(?:предыдущий|предыдущую|прошлый|прошлую|прежний) (?:трек|песню|песня|композицию)$|^(?:предыдущий|предыдущая) (?:трек|песня)$"),
             lambda m: Hit("media_key", {"action": "previous"}, False, "media")),
        ]

    @property
    def _rules(self):
        if not hasattr(self, "_rule_cache"):
            self._rule_cache = self._build_rules()
        return self._rule_cache

    # ---------- программы ----------
    def _aliases(self, item):
        name = item["name"]
        base = re.sub(r"[\(\[].*?[\)\]]", " ", name)
        variants = {canon(name), canon(base)}
        short = re.sub(r"\b(launcher|client|edition|desktop|app|beta|setup|portable|для windows|x64|x86)\b", " ", canon(base))
        variants.add(" ".join(short.split()))
        if acronym(base):
            variants.add(acronym(base))
        low = canon(base)
        for hint, spoken in SPOKEN.items():
            if re.search(rf"(?<![a-zа-я0-9]){re.escape(hint)}(?![a-zа-я0-9])", low):
                rest = re.sub(re.escape(hint), "", low).strip()
                for s in spoken:
                    variants.add(s)
                    if rest:
                        variants.add((s + " " + rest).strip())      # «гта 5» из «grand theft auto 5»
        return {phon(v) for v in variants if len(v) >= 2 and phon(v)}

    def _items_index(self):
        items = [i for i in self.catalog.all() if i.get("name") and i.get("run")]
        stamp = (len(items), items[0]["name"] if items else "", items[-1]["name"] if items else "")
        if stamp == self._stamp:
            return self._index
        index = {}
        for item in items:
            for key in self._aliases(item):
                index.setdefault(key, {})[item["name"]] = item
        self._stamp, self._index = stamp, index
        return index

    def resolve_app(self, phrase):
        """Название программы по тому, как её назвали, или None, если не уверены."""
        key = phon(phrase)
        if len(key) < 2:
            return None
        learned = self.learned.get(key)
        index = self._items_index()
        if learned:
            for item in self.catalog.all():
                if item.get("name") == learned:
                    return item["name"]
        found = index.get(key)
        if found:
            if len(found) == 1:
                return next(iter(found))
            fewest = sorted(found, key=lambda n: len(canon(n).split()))     # «Steam» и «Steam Link» на «стим»: берём самое короткое, если оно одно такое
            if len(canon(fewest[0]).split()) < len(canon(fewest[1]).split()):
                return fewest[0]
            return None                                                      # два равных совпадения: пусть решает нейросеть
        if len(key) >= 5:
            close = difflib.get_close_matches(key, list(index), 2, 0.9)
            if close and (len(close) == 1 or difflib.SequenceMatcher(None, key, close[1]).ratio() < 0.8):
                names = index[close[0]]
                if len(names) == 1:
                    return next(iter(names))
        return None

    def _strip(self, words):
        while words and words[0] in FILLERS:
            words = words[1:]
        while words and words[-1] in FILLERS:
            words = words[:-1]
        return words

    scenarios = None                                        # core.scenarios.Scenarios, ставит main

    def scenario_command(self, words):
        """«очистка», «запусти режим кино»: имя сценария пользователя, сказанное целиком."""
        if self.scenarios is None:
            return None
        text = " ".join(words)
        for lead in ("запусти сценарий", "запусти режим", "включи режим", "включи сценарий", "сценарий", "режим", "запусти", "включи", "давай"):
            if text.startswith(lead + " "):
                text = text[len(lead) + 1:]
                break
        sc = self.scenarios.get(text) if text else None
        if not sc or any(s.get("tool") in ("cleanup_quick", "cleanup_deep", "security_scan") for s in sc.get("steps", [])):
            return None                                     # с очисткой и проверкой нужен разговор: этим занимается нейросеть
        return Hit("run_scenario", {"name": sc["name"]}, True, "scenario")

    def app_command(self, words):
        text = " ".join(words)
        verb = next((v for v in OPEN_VERBS if text.startswith(v + " ")), None)
        rest = words[len(verb.split()):] if verb else words
        rest = [w for w in rest if w not in APP_WORDS and w not in FILLERS]
        if not rest or len(rest) > 6:
            return None
        name = self.resolve_app(" ".join(rest))
        if not name:
            return None
        if not verb and len(phon(" ".join(rest))) < 4:
            return None                                     # голое слово без «открой» — только если оно достаточно длинное
        return Hit("open_app", {"name": name}, False, "app")

    # ---------- вход ----------
    def match(self, text):
        if self.config is not None and not self.config.get("fast_commands", True):
            return None
        words = self._strip(canon(text).split())
        if not words or len(words) > 9:
            return None
        try:
            return self.scenario_command(words) or self.system_command(words) or self.app_command(words)
        except Exception:
            log.exception("быстрый путь")
            return None

    def learn(self, text, program):
        """Нейросеть поняла, какую программу имели в виду: запоминаем, как её назвали."""
        words = self._strip(canon(text).split())
        verb = next((v for v in OPEN_VERBS if " ".join(words).startswith(v + " ")), None)
        if not verb:
            return
        rest = [w for w in words[len(verb.split()):] if w not in APP_WORDS and w not in FILLERS]
        key = phon(" ".join(rest))
        if not rest or len(rest) > 4 or len(key) < 3 or self.learned.get(key) == program:
            return
        if self.resolve_app(" ".join(rest)):
            return                                          # и так понимаем
        if len(self.learned) >= MAX_LEARNED:
            self.learned.pop(next(iter(self.learned)))
        self.learned[key] = program
        try:
            write_json(self.learned_path, self.learned)
        except OSError:
            log.exception("не записал выученные названия")
