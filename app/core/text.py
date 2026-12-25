"""Единая нормализация русского текста: раньше «ё→е, нижний регистр, только слова» было написано в десяти местах."""
import re

WORDS = re.compile(r"\w+")


def fold(text) -> str:
    """Нижний регистр, ё=е, пробелы схлопнуты: для сравнения имён и фраз."""
    return " ".join(str(text or "").lower().replace("ё", "е").split())


def words(text) -> str:
    """Только слова через пробел: «Яндекс.Музыка!» → «яндекс музыка»."""
    return " ".join(WORDS.findall(str(text or "").lower().replace("ё", "е")))
