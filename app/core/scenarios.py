"""Сценарии: именованные наборы шагов («режим кино» = выключить звук, открыть плеер...).
Встроенные лежат в config.yaml, свои хранятся в scenarios.json и перекрывают их по имени.
Шаги - только безопасные инструменты из белого списка: ни удаления, ни очистки, ни ввода текста."""
import difflib
import json
import re
import threading

from . import paths
from .util import read_json, write_json

ALLOWED = ("open_app", "close_app", "open_website", "web_search", "set_volume", "mute", "media_key", "play_music",
           "show_desktop", "window_control", "arrange_windows", "audio_output", "vpn", "steam_big_picture",
           "open_system_tool", "set_timer", "open_file", "notifications", "power_plan", "screen",
           # шаги с проверкой человеком: осмотр показывается карточкой, удаление только после «да»
           "cleanup_quick", "cleanup_deep", "security_scan")
INTERACTIVE = ("cleanup_quick", "cleanup_deep")
MAX_STEPS = 12
# как человек называет такие шаги словами
STEP_WORDS = {
    "cleanup_quick": ("очистка", "очисти компьютер", "почисти компьютер", "очистить компьютер", "быстрая очистка", "очистка мусора",
                      "почисти мусор", "уборка"),
    "cleanup_deep": ("глубокая очистка", "очистка глубокая", "полная очистка", "глубокая уборка", "очисти полностью"),
    "security_scan": ("проверка на вирусы", "проверь на вирусы", "проверка компьютера", "проверка на вирус", "антивирус",
                      "проверь компьютер на вирусы", "проверка безопасности", "поиск вирусов"),
}


def key(name):
    return re.sub(r"\s+", " ", str(name).lower().replace("ё", "е")).strip()


def parse_step(text):
    """«open_app {"name":"Steam"}» или «set_volume {"level": 30}» или просто «show_desktop» -> {"tool","args"}."""
    if isinstance(text, dict):
        tool, args = str(text.get("tool", "")).strip(), text.get("args") or {}
    else:
        plain = key(str(text))
        named = next((t_ for t_, names in STEP_WORDS.items() if plain in names), None)
        if named:
            return {"tool": named, "args": {}}
        m = re.match(r"\s*([a-z_]+)\s*(.*)$", str(text), re.S)
        if not m:
            raise ValueError(f"не понял шаг «{text}»")
        tool, rest = m.group(1), m.group(2).strip()
        args = {}
        if rest:
            try:
                args = json.loads(rest)
            except ValueError:
                raise ValueError(f"аргументы шага «{tool}» должны быть в JSON") from None
    if tool not in ALLOWED:
        word = key(tool if isinstance(text, dict) else str(text))
        tool = next((t_ for t_, names in STEP_WORDS.items() if word in names), tool)
        args = args if tool in ALLOWED else {}
    if tool not in ALLOWED:
        raise ValueError(f"шаг «{tool}» нельзя в сценарии")
    if not isinstance(args, dict):
        raise ValueError(f"аргументы шага «{tool}» должны быть словарём")
    return {"tool": tool, "args": args}


class Scenarios:
    def __init__(self, config, path=None):
        self.config = config
        self.path = path or paths.DATA / "scenarios.json"
        self._lock = threading.RLock()
        data = read_json(self.path, {})
        self.user = data if isinstance(data, dict) else {}

    def all(self):
        with self._lock:
            out = {}
            for name, sc in (self.config.get("scenarios", {}) or {}).items():
                if isinstance(sc, dict):
                    out[key(name)] = {"name": str(name), "description": sc.get("description", ""), "steps": list(sc.get("steps", [])),
                                      "builtin": True}
            for k, sc in self.user.items():
                out[k] = {**sc, "builtin": False}
            return out

    def get(self, name):
        """По имени; терпим падежи и мелкие огрехи распознавания («очистку» = «очистка»)."""
        allv = self.all()
        k = key(name)
        if k in allv:
            return allv[k]
        for _ in range(3):
            for noise in ("сценарий ", "режим ", "запусти ", "включи "):
                if k.startswith(noise):
                    k = k[len(noise):].strip()
        if k in allv:
            return allv[k]
        stem = lambda s: s[:max(4, len(s) - 2)]
        same = [v for kk, v in allv.items() if len(k) >= 4 and stem(kk) == stem(k)]
        if len(same) == 1:
            return same[0]
        close = difflib.get_close_matches(k, list(allv), 1, 0.8)
        return allv[close[0]] if close else None

    def names(self):
        return [s["name"] for s in self.all().values()]

    def save(self, name, steps, description=""):
        name = " ".join(str(name).split())[:40]
        if not name:
            raise ValueError("у сценария должно быть имя")
        if not steps:
            raise ValueError("в сценарии нет шагов")
        if len(steps) > MAX_STEPS:
            raise ValueError(f"слишком много шагов, максимум {MAX_STEPS}")
        parsed = [parse_step(s) for s in steps]
        with self._lock:
            self.user[key(name)] = {"name": name, "description": " ".join(str(description).split())[:120], "steps": parsed}
            write_json(self.path, self.user)
        return name

    def delete(self, name):
        with self._lock:
            found = self.user.pop(key(name), None) is not None
            if found:
                write_json(self.path, self.user)
            return found

    def describe(self, sc):
        return {"name": sc["name"], "description": sc.get("description", ""), "builtin": sc.get("builtin", False),
                "steps": [f'{s["tool"]} {json.dumps(s["args"], ensure_ascii=False)}'.strip() if s.get("args") else s["tool"]
                          for s in sc["steps"]]}
