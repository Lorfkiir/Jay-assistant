"""Медиа, заметки, калькулятор, поиск файлов: небольшие полезные инструменты."""
import ast
import operator
import os
import time
from pathlib import Path

from core.util import powershell

from .win import VK

MEDIA = {"play_pause": "play_pause", "play": "play_pause", "pause": "play_pause", "toggle": "play_pause",
         "next": "next", "previous": "previous", "prev": "previous", "stop": "stop"}

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv,
        ast.USub: operator.neg, ast.UAdd: operator.pos}

NOW_PLAYING = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime]
$await = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Wait($op, $type) { $t = $await.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(-1) | Out-Null; $t.Result }
$mgr = Wait ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
$s = $mgr.GetCurrentSession()
if (-not $s) { 'nothing'; exit }
$p = Wait ($s.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties])
$st = $s.GetPlaybackInfo().PlaybackStatus
"$($p.Artist) | $($p.Title) | $st | $($s.SourceAppUserModelId)"
"""


def calc(expr: str):
    """Безопасный калькулятор: только числа и арифметика."""
    text = str(expr).lower().replace(",", ".").replace("×", "*").replace("÷", "/").replace("^", "**").replace(" ", "")
    text = text.replace("x", "*") if "x" in text and "0x" not in text else text

    def ev(node, depth=0):
        if depth > 20:
            raise ValueError("слишком сложно")
        if isinstance(node, ast.Expression):
            return ev(node.body, depth + 1)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            a, b = ev(node.left, depth + 1), ev(node.right, depth + 1)
            if isinstance(node.op, ast.Pow) and abs(b) > 100:
                raise ValueError("слишком большая степень")
            return _OPS[type(node.op)](a, b)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.operand, depth + 1))
        raise ValueError("только числа и арифметика")

    value = ev(ast.parse(text, mode="eval"))
    return round(value, 8) if isinstance(value, float) else value


def register(reg, backend, memory, apps, config, sleep=time.sleep, home=None, hooks=None):
    hooks = hooks if hooks is not None else {}
    s, n = "string", "number"
    home = Path(home) if home else Path.home()
    notes_file = home / "Documents" / "Jay-заметки.txt"

    def media_key(action):
        key = MEDIA.get(str(action).lower().strip())
        if not key:
            return "Ошибка: action = play_pause, next, previous или stop."
        backend.press(VK[key])
        return {"play_pause": "Нажал плей/паузу.", "next": "Следующий трек.", "previous": "Предыдущий трек.",
                "stop": "Остановил."}[key]

    def play_music(app=""):
        """Включить музыку: если плеер не запущен, открыть его и нажать play."""
        prefs = memory.prefs()
        wanted = app.strip() or prefs.get("музыкальный плеер", "") or prefs.get("музыка", "")
        if "яндекс" in wanted.lower() and "музык" in wanted.lower() and hooks.get("yandex"):
            return hooks["yandex"]("wave")                  # любимый плеер — Яндекс Музыка: сайт и «Моя волна»
        state = playing()
        if state:
            return f"Музыка уже играет: {state}."          # play/pause — переключатель: нажали бы и поставили на паузу
        if wanted:
            result = apps.open(wanted)
            sleep(4)
            backend.press(VK["play_pause"])
            return f"{result} Нажал плей."
        backend.press(VK["play_pause"])
        return "Нажал плей. Если музыка не пошла, скажи, в какой программе её включать."

    def playing():
        """Что играет прямо сейчас («артист — трек») или '' если ничего не играет / не удалось узнать."""
        try:
            code, out = powershell(NOW_PLAYING, timeout=15)
        except Exception:
            return ""
        line = (out or "").strip().splitlines()[-1] if (out or "").strip() else ""
        parts = (line.split("|") + ["", "", "", ""])[:4]
        if code != 0 or not line or line == "nothing" or parts[2].strip() != "Playing":
            return ""
        return f"{parts[0].strip() + ' — ' if parts[0].strip() else ''}{parts[1].strip()}".strip(" —") or "что-то"

    def now_playing():
        code, out = powershell(NOW_PLAYING, timeout=15)
        line = (out or "").strip().splitlines()[-1] if (out or "").strip() else ""
        if code != 0 or not line or line == "nothing":
            return "Сейчас ничего не играет."
        artist, title, status, source = (line.split("|") + ["", "", "", ""])[:4]
        state = {"Playing": "играет", "Paused": "на паузе"}.get(status.strip(), status.strip())
        return f"{(artist + ' — ' if artist.strip() else '') + title.strip()} ({state}, {source.strip()})"

    def note(text):
        notes_file.parent.mkdir(parents=True, exist_ok=True)
        with open(notes_file, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%d.%m.%Y %H:%M')}  {' '.join(str(text).split())}\n")
        return "Записал."

    def read_notes(count=10):
        if not notes_file.exists():
            return "Заметок пока нет."
        lines = notes_file.read_text(encoding="utf-8").splitlines()[-int(count):]
        return "\n".join(lines) or "Заметок пока нет."

    def calculate(expression):
        try:
            return f"{expression} = {calc(expression)}"
        except (ValueError, SyntaxError, ZeroDivisionError, OverflowError) as e:
            return f"Не смог посчитать: {e}"

    def find_file(name, open_it=False):
        """Ищет файл по части имени в Рабочем столе, Документах, Загрузках, Изображениях, Видео, Музыке."""
        needle = " ".join(str(name).lower().split())
        if not needle:
            return "Ошибка: нужно имя файла."
        found, started = [], time.monotonic()
        for folder in ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"):
            root = home / folder
            for base, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if not d.startswith((".", "$")) and d.lower() not in ("node_modules", "venv", "__pycache__")]
                for f in files:
                    if needle in f.lower():
                        found.append(Path(base) / f)
                if len(found) >= 8 or time.monotonic() - started > 8:
                    break
            if len(found) >= 8 or time.monotonic() - started > 8:
                break
        if not found:
            return f"Файл «{name}» не нашёл."
        found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        if open_it:
            backend.launch(str(found[0]))
            return f"Открыл {found[0].name}."
        return "Нашёл: " + "; ".join(str(p) for p in found[:5])

    reg.add("media_key", "Кнопки плеера: play/pause, следующий, предыдущий трек, стоп. Работает с любой музыкой и видео", media_key,
            {"action": (s, "play_pause, next, previous, stop", True)})
    reg.add("play_music", "Включить музыку: открывает плеер (если нужно) и нажимает play", play_music,
            {"app": (s, "программа для музыки; пусто - из предпочтений или просто нажать play", False)}, timeout=25)
    reg.add("now_playing", "Что сейчас играет и играет ли", now_playing, timeout=20)
    reg.add("add_note", "Быстро записать заметку в файл Документы/Jay-заметки.txt", note, {"text": (s, "текст заметки", True)})
    reg.add("read_notes", "Прочитать последние заметки", read_notes, {"count": (n, "сколько заметок, по умолчанию 10", False)})
    reg.add("calculate", "Точно посчитать арифметику (скобки, степень, проценты вручную)", calculate,
            {"expression": (s, "выражение, например (12+8)*3", True)})
    reg.add("find_file", "Найти файл по части имени в личных папках и при желании открыть", find_file,
            {"name": (s, "часть имени файла", True), "open_it": ("boolean", "открыть самый свежий", False)}, timeout=15)
