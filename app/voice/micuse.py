"""Кто сейчас пользуется микрофоном. Windows сама ведёт учёт для значка «микрофон используется» в трее:
в реестре у каждой программы есть LastUsedTimeStart/Stop, и пока Stop меньше Start, программа микрофон держит."""
import logging
import os
import sys

log = logging.getLogger("micuse")

BASE = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"


def active_entries(entries, own=()):
    """entries: [(имя записи, start, stop)]. Возвращает имена программ, держащих микрофон, кроме своих."""
    own = [o.lower().replace("\\", "#").replace("/", "#") for o in own if o]
    busy = []
    for name, start, stop in entries:
        if not start or stop >= start:
            continue
        low = name.lower().replace("\\", "#").replace("/", "#")
        if any(o and o in low for o in own):
            continue
        busy.append(name)
    return busy


def pretty(name):
    """'C:#Program Files#Discord#Discord.exe' -> 'Discord.exe'; 'Microsoft.Teams_8wekyb3d8bbwe' -> как есть."""
    return name.replace("\\", "#").split("#")[-1] or name


def _read_entries():
    import winreg

    out = []

    def scan(root):
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, root)
        except OSError:
            return
        with key:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(key, i)
                except OSError:
                    break
                i += 1
                if sub == "NonPackaged":
                    continue
                try:
                    with winreg.OpenKey(key, sub) as k:
                        start = winreg.QueryValueEx(k, "LastUsedTimeStart")[0]
                        stop = winreg.QueryValueEx(k, "LastUsedTimeStop")[0]
                    out.append((sub, int(start), int(stop)))
                except (OSError, ValueError):
                    continue

    scan(BASE)
    scan(BASE + r"\NonPackaged")
    return out


def other_app_using_mic(own=()):
    """Имя программы, которая прямо сейчас пишет с микрофона (не Джей), или пустая строка."""
    if sys.platform != "win32":
        return ""
    try:
        busy = active_entries(_read_entries(), own)
    except Exception as e:
        log.debug("учёт микрофона недоступен: %s", e)
        return ""
    return pretty(busy[0]) if busy else ""


def own_markers(home):
    """Что считать «собой»: папка установки Джея и интерпретатор, из которого он запущен."""
    return [str(home), os.path.dirname(sys.executable), sys.executable]
