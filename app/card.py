"""Карточки в чате: проверка и очистка данных. Всё, что пришло от нейросети или из интернета, проходит здесь."""
import ipaddress
import math
import json
from urllib.parse import urlparse

from core import sources

ICONS = ("sun", "partly", "cloud", "rain", "snow", "storm", "fog")
DIRS = ("up", "down", "flat")


def _text(value, limit):
    return " ".join(str(value or "").split())[:limit]


def _web(value):
    """Только внешние http(s)-адреса: localhost и домашняя сеть в карточку (и в загрузку картинок) не попадают."""
    value = str(value or "").strip()
    if not value.startswith(("http://", "https://")) or len(value) >= 600:
        return ""
    try:
        host = (urlparse(value).hostname or "").lower()
    except ValueError:
        return ""
    if not host or host == "localhost" or host.endswith((".local", ".internal", ".localhost")):
        return ""
    try:
        if not ipaddress.ip_address(host).is_global:
            return ""
    except ValueError:
        pass
    return value


def _rate(r):
    """Строка курса: название, значение, изменение и (необязательно) ряд чисел для графика."""
    row = {"name": _text(r.get("name"), 20), "value": _text(r.get("value"), 20), "delta": _text(r.get("delta"), 14),
           "dir": r.get("dir") if r.get("dir") in DIRS else "flat"}
    spark = []
    for x in _list(r.get("spark"), 60):
        if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x):
            spark.append(round(float(x), 6))
    if len(spark) >= 4:
        row["spark"], row["span"] = spark, _text(r.get("span"), 10)
    return row


def _list(value, limit):
    return value[:limit] if isinstance(value, list) else []


def clean(data):
    """Словарь от нейросети -> безопасная карточка или None, если показывать нечего."""
    if not isinstance(data, dict):
        return None
    card = {"label": _text(data.get("label"), 30), "greeting": _text(data.get("greeting") or data.get("title"), 120)}
    wx = data.get("weather")
    if isinstance(wx, dict) and (wx.get("temp") or wx.get("text")):
        icon = str(wx.get("icon", "")).lower()
        card["weather"] = {"temp": _text(wx.get("temp"), 12), "text": _text(wx.get("text"), 80),
                           "icon": icon if icon in ICONS else "cloud", "city": _text(wx.get("city"), 40),
                           "details": _text(wx.get("details"), 100)}
    card["forecast"] = [{"day": _text(d.get("day"), 10), "icon": d.get("icon") if d.get("icon") in ICONS else "cloud",
                         "hi": _text(d.get("hi"), 8), "lo": _text(d.get("lo"), 8)}
                        for d in _list(data.get("forecast"), 7) if isinstance(d, dict) and d.get("day")]
    card["facts"] = [{"label": _text(f.get("label"), 40), "value": _text(f.get("value"), 120)}
                     for f in _list(data.get("facts"), 10) if isinstance(f, dict) and f.get("label") and f.get("value")]
    for key in ("rates", "crypto"):
        card[key] = [_rate(r) for r in _list(data.get(key), 8) if isinstance(r, dict) and r.get("name") and r.get("value")]
    card["items"] = [{"topic": _text(it.get("topic"), 30), "title": _text(it.get("title"), 160), "text": _text(it.get("text"), 320),
                      "source": _text(it.get("source"), 40), "url": _web(it.get("url")), "image": _web(it.get("image"))}
                     for it in _list(data.get("items"), 6) if isinstance(it, dict) and _text(it.get("title"), 160)
                     and not sources.blocked(str(it.get("url") or ""))]
    card["reminders"] = [r for r in (_text(x, 120) for x in _list(data.get("reminders"), 4)) if r]
    card["note"] = _text(data.get("note"), 300)
    card["heading"] = _text(data.get("heading"), 40)
    tip = data.get("tip") if isinstance(data.get("tip"), dict) else {}
    card["tip"] = {"kind": _text(tip.get("kind"), 24) or "Совет дня", "text": _text(tip.get("text"), 240)} if _text(tip.get("text"), 240) else None
    if not any(card.get(k) for k in ("weather", "forecast", "rates", "crypto", "facts", "items", "reminders")):
        return None
    return card


def from_json(raw):
    """Достаёт первый разбираемый JSON-объект из ответа модели (с ``` или без, с хвостом после него) и чистит."""
    text, dec = str(raw), json.JSONDecoder()
    pos = text.find("{")
    while pos != -1:
        try:
            obj, _ = dec.raw_decode(text, pos)
            if isinstance(obj, dict):
                found = clean(obj)
                if found:
                    return found
        except ValueError:
            pass
        pos = text.find("{", pos + 1)
    return None
