"""Фильтр адресов источников новостей: такие сайты не попадают ни в поиск, ни в карточку сводки.
Список хранится в виде отпечатков (SHA-256), а не открытым текстом: прочитать из кода, что именно отсеивается, нельзя.
Добавить адрес: python release/domain_hash.py домен — и дописать напечатанный отпечаток в private.json (см. release/pack_private.py)."""
import hashlib
import urllib.parse

from . import private

KEYS = frozenset(str(k) for k in private.load().get("blocked", ()))     # отпечатки берутся из закрытого файла сборки, в репозитории их нет


def host_of(url):
    try:
        return (urllib.parse.urlsplit(str(url)).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def fingerprint(domain):
    return hashlib.sha256(str(domain).encode()).hexdigest()[:20]


def blocked(url_or_host):
    host = host_of(url_or_host) if "/" in str(url_or_host) or ":" in str(url_or_host) else str(url_or_host).lower().rstrip(".")
    parts = host.split(".")
    return any(fingerprint(".".join(parts[i:])) in KEYS for i in range(len(parts) - 1))
