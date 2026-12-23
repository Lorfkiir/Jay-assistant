"""Файлы в личных папках: поиск, перенос, копирование, удаление в корзину (только после подтверждения),
отправка файла в чат. Всё ограничено папками пользователя и не трогает системные места."""
import datetime
import os
import shutil
import tempfile
import time
import urllib.parse
from pathlib import Path

from core.util import powershell

FOLDERS = {"загрузки": "Downloads", "downloads": "Downloads", "документы": "Documents", "documents": "Documents",
           "рабочий стол": "Desktop", "desktop": "Desktop", "картинки": "Pictures", "изображения": "Pictures",
           "фото": "Pictures", "pictures": "Pictures", "музыка": "Music", "music": "Music", "видео": "Videos",
           "videos": "Videos"}
TITLES = {"Downloads": "Загрузки", "Documents": "Документы", "Desktop": "Рабочий стол", "Pictures": "Изображения",
          "Music": "Музыка", "Videos": "Видео"}
KINDS = {
    "pdf": {".pdf"},
    "image": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic", ".svg"},
    "doc": {".doc", ".docx", ".txt", ".rtf", ".odt", ".md"},
    "table": {".xls", ".xlsx", ".csv", ".ods"},
    "presentation": {".ppt", ".pptx", ".odp"},
    "archive": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "video": {".mp4", ".mkv", ".avi", ".mov", ".webm"},
    "audio": {".mp3", ".wav", ".flac", ".m4a", ".ogg"},
    "installer": {".exe", ".msi"},
}
TEMP_EXT = {".crdownload", ".part", ".tmp", ".partial", ".download"}
MAX_FILES = 200
RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}   # имена, с которыми Windows не даёт создать папку
PLAN_TTL = 300
EVERYWHERE = {"везде", "все папки", "everywhere", "all", "везде и всюду", "на компьютере", "по всему компьютеру"}
SORT_DIRS = {"pdf": "PDF", "image": "Изображения", "doc": "Документы", "table": "Таблицы", "presentation": "Презентации",
             "archive": "Архивы", "video": "Видео", "audio": "Музыка", "installer": "Установщики"}
SKIP_DEEP = {"node_modules", ".git", "__pycache__", "venv", ".venv", "site-packages", "appdata"}
MAX_SCAN, DEEP_SECONDS, DEEP_DEPTH = 40000, 4.0, 4


def user_home():
    return Path(os.environ.get("USERPROFILE", str(Path.home())))


def roots(home=None):
    home = Path(home) if home else user_home()
    return [home / name for name in TITLES]


def allowed(path, home=None):
    """Путь лежит внутри одной из личных папок (после разворота ссылок и «..»)."""
    try:
        target = Path(path).resolve()
        return any(target == r.resolve() or r.resolve() in target.parents for r in roots(home))
    except (OSError, ValueError):
        return False


def human_size(n):
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024


def file_url(path, scheme="file"):
    return f"{scheme}:///" + urllib.parse.quote(str(path).replace("\\", "/"), safe="/:")


def path_from_url(url):
    return urllib.parse.unquote(url.split(":///", 1)[1]) if ":///" in url else url


def trash_windows(paths):
    """В корзину Windows (можно вернуть). Список путей передаётся файлом, чтобы не мучиться с кавычками."""
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write("\n".join(str(p) for p in paths))
        name = f.name
    try:
        script = ("Add-Type -AssemblyName Microsoft.VisualBasic;"
                  f"Get-Content -LiteralPath '{name.replace(chr(39), chr(39) * 2)}' -Encoding UTF8 | ForEach-Object {{"
                  "[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($_,'OnlyErrorDialogs','SendToRecycleBin')}")
        code, out = powershell(script, timeout=60)
        if code != 0:
            raise RuntimeError(out.strip()[:200])
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass


RISKY = {".py", ".pyw", ".url", ".chm", ".docm", ".xlsm", ".pptm", ".wsh", ".inf", ".application", ".appref-ms", ".settingcontent-ms", ".psm1", ".iso", ".vhd", ".vhdx", ".pif", ".gadget", ".cpl", ".msc", ".msp", ".ws", ".sct", ".dll", ".sys", ".exe", ".msi", ".bat", ".cmd", ".com", ".scr", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".lnk", ".reg", ".hta",
         ".jar", ".appx", ".msix"}


class Files:
    def __init__(self, backend, chat=lambda text: None, home=None, clock=time.time, trash=trash_windows, turns=None):
        self.turns = turns
        self.backend, self.chat, self.clock, self.trash = backend, chat, clock, trash
        self.home = Path(home) if home else user_home()
        self.plan = None

    # ---------- выбор ----------
    def folder(self, name):
        key = FOLDERS.get(" ".join(str(name).lower().split()))
        if not key:
            raise ValueError("Папка «%s» не из личных. Доступны: %s." % (name, ", ".join(TITLES.values())))
        return self.home / key

    def destination(self, name):
        """«Документы» или «Документы/Работа/2026»: первая часть из личных папок, остальное создаётся."""
        parts = [p for p in str(name).replace("\\", "/").split("/") if p.strip()]
        if not parts:
            raise ValueError("Не указана папка назначения.")
        base = self.folder(parts[0])
        for part in parts[1:]:
            part = part.strip()
            if part in (".", "..") or any(c in part for c in '<>:"|?*') or len(part) > 100 or part.endswith(".") \
                    or part.split(".")[0].upper() in RESERVED or any(ord(c) < 32 for c in part):
                raise ValueError(f"Недопустимое имя папки «{part}».")
            base = base / part
        return base

    def day_range(self, when):
        today = datetime.datetime.fromtimestamp(self.clock()).replace(hour=0, minute=0, second=0, microsecond=0)
        day = datetime.timedelta(days=1)
        ranges = {"today": (today, None), "yesterday": (today - day, today), "week": (today - 6 * day, None),
                  "month": (today - 29 * day, None), "older": (None, today - 30 * day), "any": (None, None)}
        if when not in ranges:
            raise ValueError("when = today, yesterday, week, month, older или any")
        lo, hi = ranges[when]
        return (lo.timestamp() if lo else None), (hi.timestamp() if hi else None)

    def _walk(self, base, deep):
        """Файлы папки; при deep — и из вложенных (неглубоко, с лимитами по числу файлов и времени)."""
        if not deep:
            try:
                yield from base.iterdir()
            except OSError:
                pass
            return
        started, seen = time.monotonic(), 0
        stack = [(base, 0)]
        while stack:
            folder, depth = stack.pop()
            try:
                entries = list(folder.iterdir())
            except OSError:
                continue
            for entry in entries:
                seen += 1
                if seen > MAX_SCAN or time.monotonic() - started > DEEP_SECONDS:
                    return
                try:
                    if entry.is_dir():
                        if depth < DEEP_DEPTH and entry.name.lower() not in SKIP_DEEP and not entry.name.startswith(".") and not entry.is_symlink():
                            stack.append((entry, depth + 1))
                        continue
                except OSError:
                    continue
                yield entry

    def select(self, folder, kind="any", when="any", name=""):
        everywhere = " ".join(str(folder).lower().split()) in EVERYWHERE
        bases = [r for r in roots(self.home)] if everywhere else [self.folder(folder)]
        exts = KINDS.get(kind)
        if kind not in ("any", "") and exts is None:
            raise ValueError("kind = " + ", ".join(["any"] + list(KINDS)))
        lo, hi = self.day_range(when)
        needle = " ".join(str(name).lower().split())
        now, found = self.clock(), []
        for base in bases:
            if not base.is_dir():
                continue
            for entry in self._walk(base, everywhere):
                try:
                    if not entry.is_file() or entry.name.startswith((".", "~")) or entry.suffix.lower() in TEMP_EXT:
                        continue
                    st = entry.stat()
                except OSError:
                    continue
                if now - st.st_mtime < 10:                       # ещё скачивается
                    continue
                if exts and entry.suffix.lower() not in exts:
                    continue
                if lo is not None and st.st_mtime < lo or hi is not None and st.st_mtime >= hi:
                    continue
                if needle and needle not in entry.name.lower():
                    continue
                found.append((entry, st))
        found.sort(key=lambda item: item[1].st_mtime, reverse=True)
        return found

    def line(self, entry, st):
        stamp = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%d.%m %H:%M")
        try:
            where = entry.parent.relative_to(self.home).as_posix()
        except ValueError:
            where = entry.parent.name
        return f"{entry.name} ({human_size(st.st_size)}, {stamp}, {where})"

    # ---------- инструменты ----------
    def files_find(self, folder="загрузки", kind="any", when="any", name="", limit=10):
        try:
            items = self.select(folder, kind, when, name)
        except ValueError as e:
            return f"Ошибка: {e}"
        if not items:
            return "Ничего не нашёл."
        shown = "; ".join(self.line(e, s) for e, s in items[:max(1, min(int(limit), 25))])
        return f"Нашёл {len(items)}: {shown}"

    def open_file(self, folder="загрузки", kind="any", when="any", name=""):
        """Открывает самый свежий подходящий файл из личной папки. Программы и скрипты не запускаются никогда."""
        try:
            items = self.select(folder, kind, when, name)
        except ValueError as e:
            return f"Ошибка: {e}"
        items = [(e, s) for e, s in items if Path(e.name).suffix.lower() not in RISKY]
        if not items:
            return "Подходящего файла не нашёл (программы и скрипты я не открываю)."
        entry = items[0][0]
        self.backend.launch(str(entry))
        more = f" Ещё подходящих: {len(items) - 1}." if len(items) > 1 else ""
        return f"Открыл «{entry.name}».{more}"

    def files_plan(self, action, folder, destination="", kind="any", when="any", name=""):
        if action not in ("move", "copy", "delete"):
            return "Ошибка: action = move, copy или delete."
        try:
            items = self.select(folder, kind, when, name)
            dest = self.destination(destination) if action != "delete" else None
        except ValueError as e:
            return f"Ошибка: {e}"
        if action != "delete" and not destination:
            return "Ошибка: нужна папка назначения."
        if not items:
            return "Подходящих файлов нет, ничего не делаю."
        if len(items) > MAX_FILES:
            return f"Подходит {len(items)} файлов, это слишком много. Уточни тип, дату или имя."
        self.plan = {"action": action, "dest": dest, "files": [e for e, _ in items], "until": self.clock() + PLAN_TTL,
                     "turn": self.turns() if self.turns else 0}
        verb = {"move": "перенести", "copy": "скопировать", "delete": "отправить в корзину"}[action]
        total = human_size(sum(s.st_size for _, s in items))
        sample = "; ".join(e.name for e, _ in items[:6]) + (f" и ещё {len(items) - 6}" if len(items) > 6 else "")
        target = f" в «{dest.relative_to(self.home)}»" if dest else ""
        return (f"План: {verb} {len(items)} файл(ов) ({total}){target}. Файлы: {sample}. Ничего ещё не сделано: "
                "перескажи это одной фразой и спроси, подтверждает ли пользователь. Только после явного «да» вызови files_confirm.")

    def files_sort(self, folder="загрузки", when="any"):
        """План разбора папки по типам: PDF, Изображения, Архивы… Файлы лежат прямо в папке; вложенное и программы не трогаем."""
        try:
            items = self.select(folder, "any", when, "")
            base = self.folder(folder)
        except ValueError as e:
            return f"Ошибка: {e}"
        moves, counts = [], {}
        for entry, _ in items:
            ext = entry.suffix.lower()
            label = ("pdf" if ext == ".pdf" else next((k for k, v in KINDS.items() if ext in v), None))
            if not label:
                continue
            moves.append((entry, base / SORT_DIRS[label]))
            counts[SORT_DIRS[label]] = counts.get(SORT_DIRS[label], 0) + 1
        if not moves:
            return "Разбирать нечего: подходящих файлов нет."
        if len(moves) > MAX_FILES * 3:
            return f"Файлов слишком много ({len(moves)}), разберём по частям: уточни, за какой период."
        self.plan = {"action": "sort", "moves": moves, "files": [m[0] for m in moves], "dest": base, "until": self.clock() + PLAN_TTL,
                     "turn": self.turns() if self.turns else 0}
        summary = ", ".join(f"{n}: {c}" for n, c in sorted(counts.items(), key=lambda x: -x[1]))
        return (f"План: разложить {len(moves)} файл(ов) из «{TITLES[FOLDERS[' '.join(str(folder).lower().split())]]}» по папкам внутри неё ({summary}). "
                "Остальное и вложенные папки не трогаю. Ничего ещё не сделано: перескажи одной фразой и спроси, подтверждает ли пользователь. "
                "Только после явного «да» вызови files_confirm.")

    def files_confirm(self):
        plan = self.plan
        if not plan:
            return "Нечего подтверждать: плана нет."
        if self.turns and self.turns() <= plan.get("turn", 0):
            return "Ошибка: нужно отдельное согласие человека. Перескажи план, спроси «подтверждаешь?» и вызови только после ответа «да»."
        self.plan = None
        if self.clock() > plan["until"]:
            return "План устарел (прошло больше 5 минут). Составь его заново."
        done, failed = 0, []
        if plan["action"] == "delete":
            alive = [f for f in plan["files"] if f.exists() and allowed(f, self.home)]
            try:
                if alive:
                    self.trash(alive)
                done = len(alive)
            except Exception as e:
                return f"Ошибка при удалении: {e}"
            return f"Отправил в корзину: {done}."
        dest = plan["dest"]
        dest.mkdir(parents=True, exist_ok=True)
        pairs = plan["moves"] if plan["action"] == "sort" else [(f, dest) for f in plan["files"]]
        for src, folder in pairs:
            try:
                if not src.exists() or not allowed(src, self.home):
                    continue
                folder.mkdir(parents=True, exist_ok=True)
                target = folder / src.name
                n = 2
                while target.exists():
                    target = folder / f"{src.stem} ({n}){src.suffix}"
                    n += 1
                (shutil.copy2 if plan["action"] == "copy" else shutil.move)(str(src), str(target))
                done += 1
            except OSError as e:
                failed.append(f"{src.name}: {e.strerror or e}")
        word = "Скопировал" if plan["action"] == "copy" else ("Разложил" if plan["action"] == "sort" else "Перенёс")
        tail = f" Не удалось: {'; '.join(failed[:3])}." if failed else ""
        return f"{word}: {done} в «{dest.relative_to(self.home)}».{tail}" if plan["action"] != "sort" else f"{word}: {done} по папкам.{tail}"

    def files_cancel(self):
        self.plan, had = None, self.plan is not None
        return "Отменил." if had else "Плана не было."

    def send_to_chat(self, folder="загрузки", kind="any", when="any", name=""):
        try:
            items = self.select(folder, kind, when, name)
        except ValueError as e:
            return f"Ошибка: {e}"
        if not items:
            return "Подходящего файла не нашёл."
        entry, st = items[0]
        self.chat(f"**{entry.name}** · {human_size(st.st_size)}\n"
                  f"[Открыть]({file_url(entry)}) · [Показать в папке]({file_url(entry.parent, 'folder')})")
        return f"Отправил в чат: {entry.name}."


def register(reg, backend, chat=lambda text: None, home=None, turns=None):
    s = "string"
    f = Files(backend, chat, home, turns=turns)
    where = "папка: загрузки, документы, рабочий стол, картинки, музыка, видео или «везде» (поиск по всем личным папкам, с вложенными)"
    kind = "тип: pdf, image, doc, table, presentation, archive, video, audio, installer или any"
    when = "когда менялся: today, yesterday, week, month, older, any"
    reg.add("files_find", "Найти файлы в личной папке (только просмотр)", f.files_find,
            {"folder": (s, where, False), "kind": (s, kind, False), "when": (s, when, False),
             "name": (s, "часть имени", False), "limit": ("integer", "сколько показать", False)})
    reg.add("open_file", "Открыть самый свежий подходящий файл из личной папки («открой последний PDF из загрузок», "
            "«открой тот документ про отчёт»). Программы и скрипты не открывает", f.open_file,
            {"folder": (s, where, False), "kind": (s, kind, False), "when": (s, when, False), "name": (s, "часть имени", False)})
    reg.add("files_plan", "Подготовить перенос, копирование или удаление файлов. Сам ничего не делает: после плана спроси "
            "подтверждение и вызови files_confirm", f.files_plan,
            {"action": (s, "move, copy или delete (в корзину)", True), "folder": (s, where, True),
             "destination": (s, "куда: папка или «Документы/Работа»; для delete не нужно", False),
             "kind": (s, kind, False), "when": (s, when, False), "name": (s, "часть имени", False)})
    reg.add("files_sort", "Подготовить разбор папки по типам файлов (PDF, Изображения, Архивы…) внутри неё. Сам ничего не делает: после плана "
            "спроси подтверждение и вызови files_confirm", f.files_sort,
            {"folder": (s, "обычно загрузки или рабочий стол", False), "when": (s, when, False)})
    reg.add("files_confirm", "Выполнить подготовленный план. Только после явного согласия пользователя", f.files_confirm, timeout=90)
    reg.add("files_cancel", "Отменить подготовленный план", f.files_cancel)
    reg.add("send_file_to_chat", "Найти самый свежий подходящий файл и показать в чате со ссылкой «Открыть»", f.send_to_chat,
            {"folder": (s, where, False), "kind": (s, kind, False), "when": (s, when, False), "name": (s, "часть имени", False)})
    return f
