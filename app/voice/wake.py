"""Обращение «Джей»: только первое слово (или второе после «эй», «слушай» и т.п.).

Это не распознавание намерений: проверяется только имя.
"""
import re

DEFAULTS = {"variants": ["джей", "джэй", "джай", "жей", "дэй", "гей", "jay", "j", "dj"],
            "not_names": ["дай", "дней", "джаз", "джем", "джип", "джин"],
            "prefixes": ["эй", "слушай", "привет", "окей", "ок", "ну", "а", "hey", "ok"]}


TAIL_SKIP = {"гей", "дэй", "дей"}                      # слишком похожи на обычные слова: в конце фразы именем не считаются
NOT_BEFORE = {"с", "со", "о", "об", "про", "для", "у", "к", "от", "на", "за", "как", "это", "тот", "такой", "мой", "твой", "наш", "ваш",
              "зовут", "звать", "называется", "имя", "по", "и", "или", "а", "но", "что", "кто", "где"}


def levenshtein(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        previous, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (x != y))
    return row[-1]


def _norm(word):
    return str(word).lower().replace("ё", "е")


class Wake:
    def __init__(self, settings=None):
        s = {**DEFAULTS, **(settings or {})}
        self.variants = {_norm(v) for v in s["variants"]}
        self.not_names = {_norm(v) for v in s["not_names"]}
        self.prefixes = {_norm(v) for v in s["prefixes"]}
        self.tail_names = {v for v in self.variants if len(v) >= 3 and v not in TAIL_SKIP}

    def is_name(self, word: str) -> bool:
        if word in self.variants:
            return True
        if word in self.not_names or len(word) < 3:
            return False
        # допуск в одну опечатку только для длинных вариантов: иначе «эй», «я», «дай» станут именем
        return any(len(v) >= 4 and levenshtein(word, v) <= 1 for v in self.variants)

    def _parse_tail(self, text, tokens):
        """Обращение в конце: «который час, Джей». Только точное имя и только после целой мысли (не «разговаривал с Джей»)."""
        if len(tokens) < 3 or tokens[-1][0] not in self.tail_names:
            return False, text.strip()
        before = tokens[-2][0]
        if before in NOT_BEFORE or before in self.variants:
            return False, text.strip()
        rest = text[:text.lower().replace("ё", "е").rfind(tokens[-1][0])]
        rest = rest.rstrip(" ,.!?…:;—–-\"«»").strip()
        if not re.search(r"\w", rest):
            return False, text.strip()
        return True, rest[:1].upper() + rest[1:]

    def parse(self, text: str):
        """(есть обращение, остаток фразы)."""
        tokens = [(_norm(m.group()), m.end()) for m in re.finditer(r"\w+", text or "")]
        if not tokens:
            return False, ""
        index = None
        if self.is_name(tokens[0][0]):
            index = 0
        elif len(tokens) > 1:
            first, second = tokens[0][0], tokens[1][0]
            if first in self.prefixes and self.is_name(second):
                index = 1
            elif first in ("д", "дж", "ди") and (self.is_name(second) or self.is_name(first + second)):
                index = 1
        if index is None:
            return self._parse_tail(text, tokens)
        while index + 1 < len(tokens) and tokens[index + 1][0] in self.variants:
            index += 1
        rest = text[tokens[index][1]:].lstrip(" ,.!?…:;—–-\"»").strip()
        if not re.search(r"\w", rest):
            rest = ""
        return True, rest[:1].upper() + rest[1:]
