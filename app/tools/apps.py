"""Открытие и закрытие программ. Закрытие - только точное совпадение."""
import difflib
import re
from pathlib import Path

from . import win

PROTECTED = {"explorer.exe", "csrss.exe", "winlogon.exe", "wininit.exe", "services.exe", "lsass.exe",
             "svchost.exe", "smss.exe", "dwm.exe", "system", "pythonw.exe", "python.exe", "jay.exe"}


def norm(name: str) -> str:
    return " ".join(re.findall(r"\w+", str(name).lower().replace("ё", "е")))


class Apps:
    def __init__(self, config, catalog, memory, backend=win):
        self.config, self.catalog, self.memory, self.win = config, catalog, memory, backend

    def from_config(self, wanted: str):
        for name, item in (self.config.get("apps", {}) or {}).items():
            if wanted in [norm(name)] + [norm(a) for a in item.get("aliases", [])]:
                return name, item
        return None

    def find(self, query: str):
        wanted = norm(query)
        if not wanted:
            return None
        hit = self.from_config(wanted)
        if hit:
            return {"name": hit[0], "run": hit[1].get("run", "")}
        items = [i for i in self.catalog.all() if i.get("run")]
        names = {norm(i["name"]): i for i in items}
        if wanted in names:
            return names[wanted]
        if len(wanted) >= 3:
            partial = sorted((n for n in names if re.search(rf"\b{re.escape(wanted)}", n)), key=len)
            if partial:
                return names[partial[0]]
        close = difflib.get_close_matches(wanted, list(names), 1, 0.8)
        return names[close[0]] if close else None

    def open(self, name: str) -> str:
        item = self.find(name)
        if not item:
            near = difflib.get_close_matches(norm(name), [norm(i["name"]) for i in self.catalog.all()], 3, 0.4)
            return f"Не нашёл программу «{name}»." + (f" Похожие: {', '.join(near)}." if near else "")
        self.win.launch(item["run"])
        self.memory.count_launch(item["name"])
        return f"Запустил: {item['name']}."

    def processes_for(self, name: str):
        wanted = norm(name)
        hit = self.from_config(wanted)
        if hit:
            return hit[0], [p.lower() for p in hit[1].get("processes", [])]
        for item in self.catalog.all():
            if norm(item["name"]) == wanted:
                exe = item.get("process") or (Path(item["run"]).name if item.get("run", "").lower().endswith(".exe")
                                               else "")
                return item["name"], [exe.lower()] if exe else []
        return None, [wanted + ".exe"]

    def close(self, name: str) -> str:
        title, candidates = self.processes_for(name)
        running = self.win.processes()
        targets = [p for p in candidates if p in running and p not in PROTECTED]
        if not targets:
            return f"Точного совпадения среди запущенных для «{name}» нет, ничего не закрыл."
        for process in targets:
            self.win.kill(process)
        return f"Закрыл: {title or name}."
