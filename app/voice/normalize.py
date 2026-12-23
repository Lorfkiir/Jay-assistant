"""Подготовка текста к озвучке: числа, время, даты, проценты, градусы, валюта, ссылки, остатки разметки.
Нейронный голос плохо читает цифры и символы, поэтому всё превращается в слова. На экране текст не меняется."""
import re

ONES_M = ["ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять", "десять", "одиннадцать",
          "двенадцать", "тринадцать", "четырнадцать", "пятнадцать", "шестнадцать", "семнадцать", "восемнадцать",
          "девятнадцать"]
TENS = ["", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто"]
HUNDREDS = ["", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот"]
GROUPS = [("тысяча", "тысячи", "тысяч", "f"), ("миллион", "миллиона", "миллионов", "m"),
          ("миллиард", "миллиарда", "миллиардов", "m"), ("триллион", "триллиона", "триллионов", "m")]


def _below_1000(n: int, gender: str = "m") -> list:
    words = []
    if n >= 100:
        words.append(HUNDREDS[n // 100])
        n %= 100
    if n >= 20:
        words.append(TENS[n // 10])
        n %= 10
        if n:
            words.append(_one(n, gender))
    elif n:
        words.append(_one(n, gender) if n < 3 else ONES_M[n])
    return words


def _one(n, gender):
    if n == 1:
        return {"m": "один", "f": "одна", "n": "одно"}[gender]
    if n == 2:
        return "две" if gender == "f" else "два"
    return ONES_M[n]


def plural(n: int, forms) -> str:
    n = abs(n) % 100
    if 10 < n < 20:
        return forms[2]
    return forms[{1: 0, 2: 1, 3: 1, 4: 1}.get(n % 10, 2)]


def number(n: int, gender: str = "m") -> str:
    if n < 0:
        return "минус " + number(-n, gender)
    if n == 0:
        return "ноль"
    if n >= 10 ** 15:
        return " ".join(ONES_M[int(d)] for d in str(n))
    parts, chunks = [], []
    while n:
        chunks.append(n % 1000)
        n //= 1000
    for i in range(len(chunks) - 1, -1, -1):
        chunk = chunks[i]
        if not chunk:
            continue
        if i == 0:
            parts += _below_1000(chunk, gender)
        else:
            one, two, five, g = GROUPS[i - 1]
            if i == 1 and chunk == 1:
                parts.append(one)                              # «тысяча», а не «одна тысяча»
            else:
                parts += _below_1000(chunk, g) + [plural(chunk, (one, two, five))]
    return " ".join(parts)


DAYS_N = ["", "первое", "второе", "третье", "четвёртое", "пятое", "шестое", "седьмое", "восьмое", "девятое", "десятое",
          "одиннадцатое", "двенадцатое", "тринадцатое", "четырнадцатое", "пятнадцатое", "шестнадцатое", "семнадцатое",
          "восемнадцатое", "девятнадцатое", "двадцатое", "двадцать первое", "двадцать второе", "двадцать третье",
          "двадцать четвёртое", "двадцать пятое", "двадцать шестое", "двадцать седьмое", "двадцать восьмое",
          "двадцать девятое", "тридцатое", "тридцать первое"]
MONTHS = ["", "января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября",
          "декабря"]
ORD_G = {1: "первого", 2: "второго", 3: "третьего", 4: "четвёртого", 5: "пятого", 6: "шестого", 7: "седьмого",
         8: "восьмого", 9: "девятого", 10: "десятого", 11: "одиннадцатого", 12: "двенадцатого", 13: "тринадцатого",
         14: "четырнадцатого", 15: "пятнадцатого", 16: "шестнадцатого", 17: "семнадцатого", 18: "восемнадцатого",
         19: "девятнадцатого"}
TENS_G = {2: "двадцатого", 3: "тридцатого", 4: "сорокового", 5: "пятидесятого", 6: "шестидесятого", 7: "семидесятого",
          8: "восьмидесятого", 9: "девяностого"}


def year_words(y: int, case: str = "gen") -> str:
    """Год порядковым числом: родительный («двадцать шестого года»), предложный («в двадцать шестом году»)."""
    words = _year_gen(y)
    if case == "prep":
        return re.sub(r"ого\b", "ом", re.sub(r"его\b", "ем", words))
    return words


def _year_gen(y: int) -> str:
    rest = y % 100
    base = y - rest
    if rest == 0:
        return {2000: "двухтысячного", 1900: "тысяча девятисотого", 1800: "тысяча восьмисотого"}.get(y, number(y))
    if rest < 20:
        last = ORD_G[rest]
    elif rest % 10 == 0:
        last = TENS_G[rest // 10]
    else:
        last = TENS[rest // 10] + " " + ORD_G[rest % 10]
    return (number(base) + " " if base else "") + last


def date_words(d: int, m: int, y: int) -> str:
    if not (1 <= d <= 31 and 1 <= m <= 12):
        raise ValueError
    text = f"{DAYS_N[d]} {MONTHS[m]}"
    if y:
        text += f" {year_words(y)} года"
    return text



FEM = ("минут", "секунд", "недел", "копе", "штук")
# единицы: (один, два-четыре, пять и больше, род)
UNIT = {
    "км/ч": ("километр в час", "километра в час", "километров в час", "m"),
    "м/с": ("метр в секунду", "метра в секунду", "метров в секунду", "m"),
    "км": ("километр", "километра", "километров", "m"), "кг": ("килограмм", "килограмма", "килограммов", "m"),
    "см": ("сантиметр", "сантиметра", "сантиметров", "m"), "мм": ("миллиметр", "миллиметра", "миллиметров", "m"),
    "мс": ("миллисекунда", "миллисекунды", "миллисекунд", "f"), "гб": ("гигабайт", "гигабайта", "гигабайт", "m"),
    "мб": ("мегабайт", "мегабайта", "мегабайт", "m"), "кб": ("килобайт", "килобайта", "килобайт", "m"),
    "тб": ("терабайт", "терабайта", "терабайт", "m"), "гц": ("герц", "герца", "герц", "m"),
    "квт": ("киловатт", "киловатта", "киловатт", "m"), "вт": ("ватт", "ватта", "ватт", "m"),
    "мин": ("минута", "минуты", "минут", "f"), "сек": ("секунда", "секунды", "секунд", "f"),
    "руб": ("рубль", "рубля", "рублей", "m"), "₽": ("рубль", "рубля", "рублей", "m"),
    "млн": ("миллион", "миллиона", "миллионов", "m"), "млрд": ("миллиард", "миллиарда", "миллиардов", "m"),
    "тыс": ("тысяча", "тысячи", "тысяч", "f"),
    "коп": ("копейка", "копейки", "копеек", "f"), "%": ("процент", "процента", "процентов", "m"),
    "$": ("доллар", "доллара", "долларов", "m"), "долл": ("доллар", "доллара", "долларов", "m"),
    "€": ("евро", "евро", "евро", "m"), "°": ("градус", "градуса", "градусов", "m"),
    "°c": ("градус Цельсия", "градуса Цельсия", "градусов Цельсия", "m"),
    "°с": ("градус Цельсия", "градуса Цельсия", "градусов Цельсия", "m"),
}
UNIT_RE = "|".join(sorted((re.escape(k) for k in UNIT), key=len, reverse=True))
NUM = r"(-?\d(?:[\d ]*\d)?)(?:[.,](\d{1,2}))?"
MONTH_RE = "|".join(m for m in MONTHS if m)


def _gender_for(word: str) -> str:
    return "f" if word.lower().startswith(FEM) else "m"


def _decimal(whole: int, frac: str, neg=False) -> str:
    f = int(frac)
    tail = "десятых" if len(frac) == 1 else "сотых"
    if f % 10 == 1 and f % 100 != 11:
        tail = "десятая" if len(frac) == 1 else "сотая"
    elif f % 10 in (2, 3, 4) and f % 100 not in (12, 13, 14):
        tail = "десятых" if len(frac) == 1 else "сотых"
    cel = "целая" if whole % 10 == 1 and whole % 100 != 11 else "целых"
    return ("минус " if neg else "") + f"{number(whole, 'f')} {cel} {number(f, 'f')} {tail}"


def _say(raw, frac, unit=None, after=""):
    neg = raw.startswith("-")
    digits = raw.lstrip("-").replace(" ", "")
    if len(digits) > 15:
        return " ".join(ONES_M[int(d)] for d in digits)
    n = int(digits)
    if unit:
        forms = UNIT[unit.lower()] if unit.lower() in UNIT else UNIT[unit]
        if frac:
            return _decimal(n, frac, neg) + " " + forms[1]
        return ("минус " if neg else "") + number(n, forms[3]) + " " + plural(n, forms[:3])
    if frac:
        return _decimal(n, frac, neg)
    word = after.lstrip().split(" ")[0] if after.strip() else ""
    gender = _gender_for(word) if word else "m"
    text = number(n, gender)
    if gender == "f" and n % 10 == 1 and n % 100 != 11 and re.match(r"[а-яё]+[ую]\b", word.lower()):
        text = text[:-4] + "одну"                       # «двадцать одну секунду» (винительный падеж)
    return ("минус " if neg else "") + text


def speakable(text: str) -> str:
    s = text
    s = re.sub(r"https?://\S+|www\.\S+", "ссылка", s)
    s = s.replace("\u2212", "-")                      # типографский минус: без него «−3°» читается как «три градуса»
    s = re.sub(r"(?<![\w])\+(?=\d)", "плюс ", s)
    s = re.sub(r"[`*_#>|~]+", " ", s)
    s = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]", "", s)

    def date(m):
        try:
            return date_words(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except (ValueError, IndexError):
            return m.group(0)

    s = re.sub(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b", date, s)
    s = re.sub(rf"\b(\d{{1,2}})\s+({MONTH_RE})\b",
               lambda m: f"{DAYS_N[int(m.group(1))]} {m.group(2)}" if 1 <= int(m.group(1)) <= 31 else m.group(0), s)
    s = re.sub(r"\b(?:в\s+)?(1[89]\d\d|20\d\d)\s+году\b",
               lambda m: ("в " if m.group(0).startswith("в") else "") + year_words(int(m.group(1)), "prep") + " году", s)
    s = re.sub(r"\b(1[89]\d\d|20\d\d)\s+года\b", lambda m: year_words(int(m.group(1))) + " года", s)

    def clock(m):
        h, mi = int(m.group(1)), int(m.group(2))
        base = number(h)
        if mi == 0:
            return base + " " + plural(h, ("час", "часа", "часов"))
        return base + (" ноль " if mi < 10 else " ") + number(mi, "f")

    s = re.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", clock, s)
    s = re.sub(r"\b\d+(?:\.\d+){2,}\b", lambda m: m.group(0).replace(".", " точка "), s)         # версии 1.2.3
    s = re.sub(r"\b([A-Za-z][\w+#-]*\s+)(\d+)\.(\d+)\b", r"\1\2 точка \3", s)                 # Python 3.12
    s = s.replace("№", "номер ").replace("&", " и ")
    # число + единица («5 кг», «-3°C», «20%», «100 ₽») и просто число
    s = re.sub(rf"(?<![\w.,]){NUM}(?:\s*({UNIT_RE})(?![\w])\.?)?",
               lambda m: _say(m.group(1), m.group(2), m.group(3), m.string[m.end():m.end() + 16]), s,
               flags=re.IGNORECASE)
    s = re.sub(r"\s*—\s*", " — ", s)
    s = re.sub(r"[()\[\]{}]", ", ", s)
    s = re.sub(r"\s+,", ",", s)
    s = re.sub(r",\s*,", ",", s)
    return re.sub(r"\s{2,}", " ", s).strip(" ,")
