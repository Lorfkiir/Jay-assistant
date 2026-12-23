"""Установленные программы и игры: реестр, меню «Пуск», Steam, Epic."""
import logging
import os
import re
import threading
import time
from pathlib import Path

from . import paths
from .util import IS_WINDOWS, read_json, write_json

log = logging.getLogger("scanner")
SKIP = re.compile(r"uninstall|удал|readme|help|справк|redistributable|runtime|update", re.I)


def start_menu():
    found = []
    for env in ("ProgramData", "APPDATA"):
        root = Path(os.environ.get(env, "")) / "Microsoft/Windows/Start Menu/Programs"
        if os.environ.get(env) and root.is_dir():
            for file in root.rglob("*"):
                if file.suffix.lower() in (".lnk", ".url") and not SKIP.search(file.stem):
                    found.append({"name": file.stem, "run": str(file), "source": "start"})
    return found


def registry_programs():
    if not IS_WINDOWS:
        return []
    import winreg

    found = []
    path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive, view in ((winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
                       (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY), (winreg.HKEY_CURRENT_USER, 0)):
        try:
            with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, i)) as key:
                            name = winreg.QueryValueEx(key, "DisplayName")[0]
                            try:
                                icon = winreg.QueryValueEx(key, "DisplayIcon")[0]
                            except OSError:
                                icon = ""
                    except OSError:
                        continue
                    if SKIP.search(name):
                        continue
                    exe = icon.split(",")[0].strip('" ')
                    if not exe.lower().endswith(".exe") or SKIP.search(Path(exe).name):
                        exe = ""
                    found.append({"name": name, "run": exe, "source": "registry"})
        except OSError:
            continue
    return found


def vdf_values(text: str, key: str):
    return [v.replace("\\\\", "\\") for v in re.findall(rf'"{key}"\s+"((?:[^"\\]|\\.)*)"', text)]


def steam_games(root=None):
    if root is None:
        if not IS_WINDOWS:
            return []
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                root = winreg.QueryValueEx(key, "SteamPath")[0]
        except OSError:
            return []
    root = Path(root)
    libraries = [root]
    try:
        libraries += [Path(p) for p in vdf_values(
            (root / "steamapps/libraryfolders.vdf").read_text("utf-8", "replace"), "path")]
    except OSError:
        pass
    games = {}
    for library in libraries:
        for manifest in (library / "steamapps").glob("appmanifest_*.acf"):
            text = manifest.read_text("utf-8", "replace")
            ids, names = vdf_values(text, "appid"), vdf_values(text, "name")
            if ids and names and not SKIP.search(names[0]) and "steamworks" not in names[0].lower():
                games[ids[0]] = {"name": names[0], "run": f"steam://rungameid/{ids[0]}", "source": "steam"}
    return list(games.values())


def epic_games(folder=None):
    folder = Path(folder or Path(os.environ.get("ProgramData", "C:/ProgramData"))
                  / "Epic/EpicGamesLauncher/Data/Manifests")
    games = []
    for file in folder.glob("*.item") if folder.is_dir() else []:
        data = read_json(file, {})
        if data.get("DisplayName") and data.get("AppName"):
            exe = Path(data.get("LaunchExecutable") or "").name
            games.append({"name": data["DisplayName"], "source": "epic", "process": exe,
                          "run": f"com.epicgames.launcher://apps/{data['AppName']}?action=launch&silent=true"})
    return games


class Catalog:
    def __init__(self, path=None):
        self.path = path or paths.DATA / "programs.json"
        self.items = [i for i in read_json(self.path, []) if isinstance(i, dict) and i.get("name") and i.get("run")]
        self._lock = threading.Lock()

    def scan(self):
        started = time.monotonic()
        merged = {}
        # порядок = приоритет: игры, ярлыки, реестр
        for source in (steam_games, epic_games, start_menu, registry_programs):
            try:
                for item in source():
                    merged.setdefault(item["name"].lower(), item)
            except Exception:
                log.exception("сканирование %s", source.__name__)
        with self._lock:
            if merged:
                self.items = sorted(merged.values(), key=lambda i: i["name"].lower())
                write_json(self.path, self.items)
        log.info("найдено программ: %d за %.1f с", len(merged), time.monotonic() - started)

    def all(self):
        with self._lock:
            return list(self.items)
