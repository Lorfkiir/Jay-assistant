"""Очистка системы: обычная и глубокая.

Безопасность:
 * Сначала только осмотр (scan), удаление — только по подтверждению (кнопка в карточке или голосовое «да»).
 * Пути берутся ТОЛЬКО из списка в этом файле. Ни нейросеть, ни человек голосом не указывают, что удалять.
 * Удаляются отдельные файлы внутри кэшей и временных папок; ссылки и точки соединения не открываются,
   сами корневые папки остаются. Занятые файлы пропускаются.
 * Всё «опасное» (корзина, точки восстановления, гибернация) выключено по умолчанию и голосом не выполняется:
   только галочкой и кнопкой в карточке.
 * Системные шаги (Windows\\Temp, кэш обновлений, DISM) идут через окно разрешения Windows (UAC), сам Джей прав администратора не получает.
"""
import re
import base64
import fnmatch
import glob
import logging
import os
import subprocess
import threading
import time
import uuid

from core.util import IS_WINDOWS, NO_WINDOW

log = logging.getLogger("cleanup")

SCAN_TTL = 600            # осмотр действует 10 минут
SCAN_BUDGET = 40.0        # секунд на весь осмотр
CAT_BUDGET = 8.0          # секунд на одну категорию; не успели — размер показывается как «не меньше»
DAY = 86400


def human(n):
    if n is None:
        return "—"
    n = float(n)
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if n < 1024 or unit == "ТБ":
            text = f"{n:.0f}" if unit == "Б" or n >= 100 else f"{n:.1f}".replace(".", ",")
            return f"{text} {unit}"
        n /= 1024


def prune_nested(paths):
    """Без дублей и без папок внутри других папок списка: иначе размер посчитается дважды."""
    unique = sorted({os.path.normpath(p) for p in paths}, key=len)
    kept = []
    for p in unique:
        if not any(p == k or p.startswith(k + os.sep) for k in kept):
            kept.append(p)
    return kept


class Cat:
    """Категория очистки."""

    def __init__(self, id, name, desc, paths=(), *, mode="quick", admin=False, risky=False, default=True,
                 min_age=0, kind="dir", files=None, info=False):
        self.id, self.name, self.desc, self.paths = id, name, desc, prune_nested(paths)
        self.mode, self.admin, self.risky, self.default = mode, admin, risky, default and not risky
        self.min_age, self.kind, self.files, self.info = min_age, kind, files, info
        self.size = 0
        self.count = 0
        self.partial = False       # не успели досчитать: размер «не меньше»
        self.known = True          # размер известен (у DISM нет)


def safe_temp(path):
    """%TEMP% берём, только если он похож на настоящую временную папку: иначе пользователь или программа могли
    направить его на что-то ценное, и «очистка Temp» стёрла бы лишнее."""
    path = (path or "").strip().rstrip("\\/")
    if not path:
        return ""
    parts = [p for p in re.split(r"[\\/]+", path) if p]
    if len(parts) < 2 or parts[-1].lower() not in ("temp", "tmp") or path.endswith(":"):
        return ""
    return path


class Env:
    """Откуда берутся папки. В тестах подменяется."""

    def __init__(self, vars=None, windows=IS_WINDOWS):
        e = vars if vars is not None else os.environ
        self.windows = windows
        self.local = e.get("LOCALAPPDATA", "")
        self.roaming = e.get("APPDATA", "")
        self.temp = safe_temp(e.get("TEMP", ""))
        self.windir = e.get("WINDIR", e.get("SystemRoot", r"C:\Windows"))
        self.drive = e.get("SystemDrive", "C:")
        self.program_data = e.get("ProgramData", r"C:\ProgramData")


def catalog(env: Env):
    L, R, T, W = env.local, env.roaming, env.temp, env.windir
    j = os.path.join

    def many(*patterns):
        found = []
        for p in patterns:
            found += glob.glob(p)
        return sorted(set(found))

    chromium = {
        "Chrome": j(L, "Google", "Chrome", "User Data"), "Edge": j(L, "Microsoft", "Edge", "User Data"),
        "Brave": j(L, "BraveSoftware", "Brave-Browser", "User Data"), "Яндекс": j(L, "Yandex", "YandexBrowser", "User Data"),
        "Vivaldi": j(L, "Vivaldi", "User Data")}
    browser = []
    for base in chromium.values():
        for sub in ("Cache", "Code Cache", "GPUCache"):
            browser += many(j(base, "Default", sub), j(base, "Profile *", sub), j(base, "Default", "Cache", "Cache_Data"))
    browser += many(j(L, "Mozilla", "Firefox", "Profiles", "*", "cache2"), j(R, "Opera Software", "Opera Stable", "Cache"),
                    j(R, "Opera Software", "Opera GX Stable", "Cache"), j(R, "Opera Software", "Opera GX Stable", "Code Cache"))
    cats = [
        Cat("temp", "Временные файлы", "Мусор программ в папке Temp старше суток", [T] if T else [], min_age=DAY),
        Cat("browsers", "Кэш браузеров", "Только кэш: пароли, куки, история и вкладки не трогаются", browser),
        Cat("shaders", "Кэш шейдеров", "Видеодрайвер пересоберёт его сам; первый запуск игр может быть чуть дольше",
            many(j(L, "D3DSCache"), j(L, "NVIDIA", "DXCache"), j(L, "NVIDIA", "GLCache"), j(L, "AMD", "DxCache"))),
        Cat("thumbs", "Кэш миниатюр и иконок", "Проводник создаст заново", [j(L, "Microsoft", "Windows", "Explorer")],
            files=("thumbcache_*.db", "iconcache_*.db")),
        Cat("crash", "Отчёты об ошибках", "Дампы и очереди отчётов Windows",
            many(j(L, "CrashDumps"), j(L, "Microsoft", "Windows", "WER", "ReportArchive"), j(L, "Microsoft", "Windows", "WER", "ReportQueue"))),
        Cat("apps", "Кэш Discord и Steam", "Только веб-кэш: сообщения, игры и сохранения не трогаются",
            many(j(R, "discord", "Cache"), j(R, "discord", "Code Cache"), j(R, "discord", "GPUCache"), j(L, "Steam", "htmlcache"))),
        Cat("recycle", "Корзина", "Удаляется безвозвратно. Проверь, что там нет нужного", kind="recycle", risky=True, default=False),
        # глубокая
        Cat("devcaches", "Кэши pip, npm, NuGet", "Скачаются заново при необходимости",
            [j(L, "pip", "Cache"), j(L, "npm-cache"), j(L, "NuGet", "v3-cache")], mode="deep"),
        Cat("wintemp", "Временные файлы Windows", "Папка Windows\\Temp, старше суток", [j(W, "Temp")], mode="deep", admin=True, min_age=DAY),
        Cat("wupdate", "Скачанные обновления", "Кэш Центра обновлений; уже установленное не затрагивается",
            [j(W, "SoftwareDistribution", "Download")], mode="deep", admin=True),
        Cat("dism", "Старые версии компонентов Windows", "Очистка хранилища WinSxS. Долго: от 5 до 15 минут, размер заранее неизвестен",
            kind="dism", mode="deep", admin=True),
        Cat("restore", "Старые точки восстановления", "Удаляется самая старая точка. Откатиться на неё уже не получится",
            kind="restore", mode="deep", admin=True, risky=True, default=False),
        Cat("hiber", "Файл гибернации", "Отключит гибернацию и быстрый запуск; вернуть можно командой powercfg -h on",
            [j(env.drive + os.sep, "hiberfil.sys")], kind="hiber", mode="deep", admin=True, risky=True, default=False),
        Cat("winold", "Windows.old", "Только для сведения: удалить можно в Параметры, Система, Память", [j(env.drive + os.sep, "Windows.old")],
            mode="deep", info=True, default=False),
    ]
    return cats


# ---------- безопасное удаление ----------
def is_link(entry_or_path):
    try:
        if hasattr(entry_or_path, "is_symlink"):
            if entry_or_path.is_symlink():
                return True
            st = entry_or_path.stat(follow_symlinks=False)
        else:
            if os.path.islink(entry_or_path):
                return True
            st = os.lstat(entry_or_path)
        return bool(getattr(st, "st_file_attributes", 0) & 0x400)      # точка повторного разбора (junction)
    except OSError:
        return True


def walk_files(root, min_age=0, name_patterns=None, now=None, deadline=None):
    """(путь, размер) для файлов под root; ссылки не открываются. name_patterns — только такие имена."""
    now = now or time.time()
    stack = [root]
    while stack:
        if deadline and time.monotonic() > deadline:
            return
        folder = stack.pop()
        try:
            with os.scandir(folder) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            try:
                if is_link(e):
                    continue
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                    continue
                if not e.is_file(follow_symlinks=False):
                    continue
                if name_patterns and not any(fnmatch.fnmatch(e.name.lower(), p) for p in name_patterns):
                    continue
                st = e.stat(follow_symlinks=False)
                if min_age and now - st.st_mtime < min_age:
                    continue
                yield e.path, st.st_size
            except OSError:
                continue


def remove_files(root, min_age=0, name_patterns=None, cancelled=lambda: False):
    """Удаляет файлы под root. Возвращает (освобождено, удалено, пропущено). Корень и ссылки остаются."""
    freed = removed = skipped = 0
    found = {}                                # папка -> время изменения ДО удаления файлов (удаление само обновляет его)
    if not name_patterns:
        stack = [root]
        while stack:                          # свой обход: ссылки и junction не открываем
            folder = stack.pop()
            try:
                with os.scandir(folder) as it:
                    for e in it:
                        if e.is_dir(follow_symlinks=False) and not is_link(e):
                            found[e.path] = e.stat(follow_symlinks=False).st_mtime
                            stack.append(e.path)
            except OSError:
                continue
    for path, size in list(walk_files(root, min_age, name_patterns)):
        if cancelled():
            break
        try:
            try:
                os.unlink(path)
            except PermissionError:
                os.chmod(path, 0o666)
                os.unlink(path)
            freed += size
            removed += 1
        except FileNotFoundError:
            continue                          # уже исчез сам
        except OSError:
            skipped += 1
    now = time.time()
    for p in sorted(found, key=len, reverse=True):              # сначала самые вложенные
        if cancelled():
            break
        if min_age and now - found[p] < min_age:
            continue                          # свежая папка могла быть создана только что
        try:
            os.rmdir(p)                       # только пустые
        except OSError:
            pass
    return freed, removed, skipped


# ---------- Windows-специфика ----------
def recycle_size():
    if not IS_WINDOWS:
        return 0
    import ctypes

    class Info(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("size", ctypes.c_longlong), ("items", ctypes.c_longlong)]

    info = Info()
    info.cb = ctypes.sizeof(info)
    if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) == 0:
        return int(info.size)
    return 0


def empty_recycle():
    import ctypes

    return ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x7) in (0, -2147418113)    # NOCONFIRMATION|NOPROGRESSUI|NOSOUND


ADMIN_STEPS = {
    "wintemp": "Clear-Dir '{WIN}\\Temp' 1",
    "wupdate": "$wu = (Get-Service wuauserv -ErrorAction SilentlyContinue).Status -eq 'Running'; "
               "if ($wu) {{ Stop-Service wuauserv -Force -ErrorAction SilentlyContinue }}; "
               "Clear-Dir '{WIN}\\SoftwareDistribution\\Download' 0; "
               "if ($wu) {{ Start-Service wuauserv -ErrorAction SilentlyContinue }}",
    "dism": "Dism.exe /Online /Cleanup-Image /StartComponentCleanup /NoRestart",
    "restore": "vssadmin delete shadows /for={DRIVE} /oldest /quiet",
    "hiber": "powercfg.exe -h off",
}


# Удаляет только файлы, не заходит в ссылки и junction; age — не трогать файлы моложе стольких суток
PS_HELPER = ("function Clear-Dir($p, $age) {{ Get-ChildItem -LiteralPath $p -Force -ErrorAction SilentlyContinue | ForEach-Object {{ "
             "if ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) {{ return }}; "
             "if ($_.PSIsContainer) {{ Clear-Dir $_.FullName $age }} "
             "elseif (-not $age -or $_.LastWriteTime -lt (Get-Date).AddDays(-$age)) "
             "{{ Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue }} }} }}")


def admin_script(ids, env):
    lines = ["$ErrorActionPreference = 'Continue'", PS_HELPER.format()]
    for i in ids:
        step = ADMIN_STEPS.get(i)
        if step:
            lines.append(step.format(WIN=env.windir, DRIVE=env.drive))
    return "\r\n".join(lines) + "\r\n"


def run_admin(script_text, workdir):
    """Выполнить скрипт с правами администратора через окно UAC. (успех, пояснение)."""
    if not IS_WINDOWS:
        return False, "Системная очистка работает только в Windows."
    # скрипт передаётся в команде (base64), а не файлом: пока Windows ждёт согласия, подменить на диске нечего
    encoded = base64.b64encode(script_text.encode("utf-16-le")).decode("ascii")
    outer = ("try { $p = Start-Process powershell.exe -Verb RunAs -Wait -PassThru -WindowStyle Hidden "
             f"-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-EncodedCommand','{encoded}'; exit $p.ExitCode }} catch {{ exit 1223 }}")
    try:
        code = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", outer],
                              creationflags=NO_WINDOW, timeout=1800).returncode
    except Exception as e:
        return False, str(e)
    if code == 1223:
        return False, "Windows не получила разрешение администратора."
    return code == 0, ""


class Cleaner:
    def __init__(self, env=None, show=lambda card: None, event=lambda data: None, workdir=".", admin_runner=run_admin,
                 clock=time.time, sizer=None, turns=None):
        self.env, self.show, self.event, self.workdir = env or Env(), show, event, workdir
        self.admin_runner, self.clock, self.turns = admin_runner, clock, turns
        self.recycle = recycle_size if sizer is None else sizer
        self.scans = {}
        self.current = None                # id последнего осмотра
        self.busy = threading.Lock()
        self.done_callbacks = []

    # ---------- осмотр ----------
    def scan(self, mode="quick"):
        mode = "deep" if str(mode).lower().startswith("d") else "quick"
        end = time.monotonic() + SCAN_BUDGET
        cats = [c for c in catalog(self.env) if mode == "deep" or c.mode == "quick"]
        for c in cats:
            self._measure(c, min(end, time.monotonic() + CAT_BUDGET))
            if time.monotonic() >= end:
                log.info("осмотр: общее время вышло на «%s»", c.name)
        cats = [c for c in cats if c.size > 0 or (mode == "deep" and c.kind in ("dism", "restore"))]
        sid = uuid.uuid4().hex[:8]
        scan = {"id": sid, "mode": mode, "time": self.clock(), "turn": self.turns() if self.turns else 0, "lock": threading.Lock(),
                "announce": False, "cats": {c.id: c for c in cats}, "order": [c.id for c in cats],
                "selected": {c.id for c in cats if c.default and not c.info}, "state": "found"}
        self.scans[sid] = scan
        self.current = sid
        for old in [k for k, v in self.scans.items() if self.clock() - v["time"] > SCAN_TTL * 3]:
            self.scans.pop(old, None)
        self.show(self.card(scan))
        return scan

    def _measure(self, c, deadline):
        self._measure_inner(c, deadline)
        if c.kind == "dir" and c.size > 0 and time.monotonic() >= deadline:
            c.partial = True

    def _measure_inner(self, c, deadline):
        if c.kind == "recycle":
            c.size = self.recycle()
        elif c.kind == "dism":
            c.known = False
            c.size = 0
        elif c.kind in ("restore",):
            c.known = False
        elif c.kind == "hiber":
            for p in c.paths:
                try:
                    c.size += os.path.getsize(p)
                except OSError:
                    pass
        else:
            for root in c.paths:
                if os.path.isfile(root):
                    continue
                if c.info:
                    c.size += sum(s for _, s in walk_files(root, deadline=deadline))
                    continue
                for _, size in walk_files(root, c.min_age, c.files, deadline=deadline):
                    c.size += size
                    c.count += 1

    def total(self, scan, ids=None):
        ids = scan["selected"] if ids is None else ids
        return sum(scan["cats"][i].size for i in ids if i in scan["cats"])

    def card(self, scan):
        cats = [scan["cats"][i] for i in scan["order"]]
        total = self.total(scan)
        return {"label": "Глубокая очистка" if scan["mode"] == "deep" else "Очистка", "greeting": f"Нашлось {human(total)}",
                "kind": "cleanup",
                "cleanup": {"scan_id": scan["id"], "mode": scan["mode"], "state": "found", "total": total,
                            "needs_admin": any(c.admin and c.id in scan["selected"] for c in cats),
                            "groups": [{"id": c.id, "name": c.name, "desc": c.desc,
                                        "size": ("≥ " if c.partial else "") + human(c.size) if c.known else "время зависит от ПК", "bytes": c.size if c.known else 0,
                                        "checked": c.id in scan["selected"], "risky": c.risky, "admin": c.admin, "info": c.info}
                                       for c in cats]}}

    def summary(self, scan):
        cats = [scan["cats"][i] for i in scan["order"] if not scan["cats"][i].info]
        parts = [f"{c.name} {human(c.size)}" for c in cats if c.known and c.size > 0][:6]
        extra = [c for c in cats if c.risky]
        text = f"Осмотр готов: можно освободить около {human(self.total(scan))} ({'; '.join(parts)})."
        if any(c.admin and c.id in scan["selected"] for c in cats):
            text += " Для системной части Windows спросит разрешение администратора."
        if extra:
            text += " Корзина, точки восстановления и гибернация отключены, включить их можно только галочкой в карточке."
        return text

    # ---------- выбор и запуск ----------
    def select(self, scan_id, ids):
        scan = self.scans.get(scan_id)
        if not scan:
            return False
        scan["selected"] = {i for i in ids if i in scan["cats"] and not scan["cats"][i].info}
        return True

    def fresh(self, scan_id=None):
        scan = self.scans.get(scan_id or self.current)
        if not scan or scan["state"] != "found" or self.clock() - scan["time"] > SCAN_TTL:
            return None
        return scan

    def cancel(self, scan_id=None):
        scan = self.scans.get(scan_id or self.current)
        if scan and scan["state"] == "found":
            scan["state"] = "cancelled"
            self.event({"scan_id": scan["id"], "state": "cancelled"})
            return True
        return False

    def run(self, scan_id=None, ids=None, voice=False, wait=0):
        """Запустить очистку. voice=True: только отмеченное по умолчанию и не рискованное (рискованное только кнопкой).
        Возвращает (ok, текст)."""
        scan = self.fresh(scan_id)
        if not scan:
            return False, "Осмотр устарел или не делался. Сначала нужно осмотреть систему заново."
        if voice and self.turns and self.turns() <= scan.get("turn", 0):
            # осмотр и удаление в одной реплике нейросеть сделать не может: между ними человек должен сам ответить «да»
            return False, "Удалять нельзя, пока человек не ответил на осмотр. Покажи итог и спроси «Чистить?»."
        if ids is not None:
            self.select(scan["id"], ids)
        chosen = [i for i in scan["order"] if i in scan["selected"]]
        if voice:
            chosen = [i for i in chosen if not scan["cats"][i].risky]
        if not chosen:
            return False, "Ничего не выбрано."
        if not self.busy.acquire(blocking=False):
            return False, "Очистка уже идёт."
        scan["state"] = "running"
        result = {}
        thread = threading.Thread(target=self._work, args=(scan, chosen, result), daemon=True)
        thread.start()
        if wait:
            thread.join(wait)
        with scan["lock"]:
            if result:
                return True, result["text"]              # ответ уйдёт нейросети: отдельно объявлять не нужно
            scan["announce"] = True                      # не успели: когда закончится, скажем сами
        return True, "Очистка идёт, скажу, когда закончу."

    def _work(self, scan, ids, result):
        try:
            self.event({"scan_id": scan["id"], "state": "running", "step": "Начинаю…"})
            rows, freed, skipped = [], 0, 0
            admin_ids = [i for i in ids if scan["cats"][i].admin]
            for i in ids:
                c = scan["cats"][i]
                if c.admin:
                    continue
                self.event({"scan_id": scan["id"], "state": "running", "step": c.name})
                got, skip = self._clean(c)
                freed += got
                skipped += skip
                rows.append({"name": c.name, "size": human(got), "note": f"пропущено занятых: {skip}" if skip else ""})
            if admin_ids:
                self.event({"scan_id": scan["id"], "state": "running", "step": "Жду разрешение Windows…"})
                before = {i: self._size_now(scan["cats"][i]) for i in admin_ids}
                ok, why = self.admin_runner(admin_script(admin_ids, self.env), self.workdir)
                for i in admin_ids:
                    c = scan["cats"][i]
                    if not ok:
                        rows.append({"name": c.name, "size": "—", "note": why or "не выполнено"})
                        continue
                    got = max(0, before[i] - self._size_now(c)) if c.known else 0
                    freed += got
                    rows.append({"name": c.name, "size": human(got) if c.known else "выполнено", "note": ""})
            scan["state"] = "done"
            text = f"Готово, освободил {human(freed)}." + (f" Пропущено занятых файлов: {skipped}." if skipped else "")
            if any(r["note"] == "Windows не получила разрешение администратора." for r in rows):
                text += " Системную часть не выполнил: не было разрешения администратора."
            result.update(text=text, freed=freed)
            self.event({"scan_id": scan["id"], "state": "done", "freed": human(freed), "rows": rows, "text": text})
            with scan["lock"]:
                speak = scan["announce"]
            for cb in (self.done_callbacks if speak else []):
                try:
                    cb(text)
                except Exception:
                    log.exception("после очистки")
        except Exception as e:
            log.exception("очистка")
            scan["state"] = "error"
            result.update(text=f"Очистка прервалась: {e}")
            self.event({"scan_id": scan["id"], "state": "error", "text": result["text"]})
        finally:
            self.busy.release()

    def _size_now(self, c):
        if c.kind == "hiber":
            return sum(os.path.getsize(p) for p in c.paths if os.path.exists(p))
        total = 0
        for root in c.paths:
            total += sum(s for _, s in walk_files(root, c.min_age, c.files))
        return total

    def _clean(self, c):
        """Обычные шаги без прав администратора. (освобождено, пропущено)."""
        if c.kind == "recycle":
            before = self.recycle()
            ok = empty_recycle() if IS_WINDOWS else False
            return (before if ok else 0), 0
        freed = skipped = 0
        for root in c.paths:
            if not os.path.isdir(root) or is_link(root):
                continue
            got, _, skip = remove_files(root, c.min_age, c.files)
            freed += got
            skipped += skip
        return freed, skipped

    # ---------- для нейросети ----------
    def scan_text(self, mode="quick"):
        scan = self.scan(mode)
        return self.summary(scan) + " Карточка показана в чате. Скажи человеку одной фразой, сколько нашлось, и спроси «Чистить?». Папки и файлы не перечисляй."

    def confirm_text(self):
        ok, text = self.run(voice=True, wait=20)
        return text

    def cancel_text(self):
        return "Очистка отменена." if self.cancel() else "Отменять нечего."
