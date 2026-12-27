"""Обновление с GitHub: проверка последнего релиза, скачивание Jay-update.zip, проверка контрольной суммы, замена папки app.

Порядок: нашли релиз новее → скачали архив → сверили SHA-256 с SHA256SUMS.txt из того же релиза → проверили состав архива →
показали «Обновить». Замену делает отдельный скрипт после выхода Джея: прежняя папка app остаётся как app.old,
при сбое возвращается на место. Данные, ключи и настройки (папка data, config.yaml) не трогаются."""
import hashlib
import io
import json
import logging
import re
import shutil
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

from core import paths

log = logging.getLogger("update")

ZIP_NAME, SUMS_NAME = "Jay-update.zip", "SHA256SUMS.txt"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,40}/[A-Za-z0-9_.-]{1,100}$")
MAX_ZIP = 120_000_000


def parse_version(text):
    return tuple(int(x) for x in re.findall(r"\d+", str(text or "").lstrip("vV").split("-")[0])[:4])


class Updater:
    def __init__(self, net, config, version, home=None, cache=None, launch=None):
        self.net, self.config, self.version = net, config, version
        self.home = Path(home or paths.HOME)
        self.cache = Path(cache or paths.CACHE / "update")
        self.launch = launch or self._launch
        self.timeout = 15.0                       # при запуске ставят меньше: проверка не должна задерживать старт
        self.state = {"status": "idle", "version": "", "message": ""}
        self._zip = None
        self._lock = threading.Lock()

    # ---------- проверка ----------
    def repo(self):
        repo = str(self.config.get("update.repo", "") or "").strip()
        return repo if REPO_RE.match(repo) else ""

    def _json(self, url):
        data = self.net.get_bytes("update", url, timeout=self.timeout, headers={"Accept": "application/vnd.github+json", "User-Agent": "Jay-updater"},
                                  limit=2_000_000)
        return json.loads(data.decode("utf-8"))

    def check(self):
        """Ищет релиз новее. Возвращает состояние: off, uptodate, available, ready, error."""
        with self._lock:
            repo = self.repo()
            if not repo:
                return self._set("off", message="Адрес GitHub не задан")
            try:
                rel = self._json(f"https://api.github.com/repos/{repo}/releases/latest")
            except Exception as e:
                log.info("проверка обновления: %s", e)
                return self._set("error", message="Не удалось связаться с GitHub")
            if rel.get("draft") or rel.get("prerelease"):
                return self._set("uptodate", version=self.version)
            tag = str(rel.get("tag_name") or "")
            if not parse_version(tag) or parse_version(tag) <= parse_version(self.version):
                return self._set("uptodate", version=self.version)
            assets = {a.get("name"): a.get("browser_download_url") for a in rel.get("assets", []) if isinstance(a, dict)}
            if ZIP_NAME not in assets or SUMS_NAME not in assets:
                return self._set("error", version=tag.lstrip("vV"), message=f"В релизе нет файлов {ZIP_NAME} и {SUMS_NAME}")
            self._release = {"tag": tag.lstrip("vV"), "zip": assets[ZIP_NAME], "sums": assets[SUMS_NAME]}
            if self._zip and self._zip.exists() and self.state.get("version") == self._release["tag"] and self.state["status"] == "ready":
                return self.state
            return self._set("available", version=self._release["tag"])

    def download(self):
        """Скачивает и проверяет архив. Ничего не устанавливает."""
        with self._lock:
            rel = getattr(self, "_release", None)
            if not rel or self.state["status"] not in ("available", "error"):
                return self.state
            try:
                self.cache.mkdir(parents=True, exist_ok=True)
                sums = self.net.get_bytes("update", rel["sums"], timeout=max(self.timeout, 8.0), headers={"User-Agent": "Jay-updater"}, limit=100_000).decode("utf-8", "replace")
                expected = ""
                for line in sums.splitlines():
                    parts = line.split()
                    if len(parts) >= 2 and parts[-1].lstrip("*") == ZIP_NAME and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
                        expected = parts[0].lower()
                if not expected:
                    raise ValueError("в SHA256SUMS.txt нет суммы для архива")
                target = self.cache / f"Jay-update-{rel['tag']}.zip"
                if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == expected:
                    self._zip = target                                          # уже скачан раньше (фоновой проверкой): второй раз не качаем
                    return self._set("ready", version=rel["tag"])
                blob = self.net.get_bytes("update", rel["zip"], timeout=120.0, headers={"User-Agent": "Jay-updater"}, limit=MAX_ZIP)
                if hashlib.sha256(blob).hexdigest() != expected:
                    raise ValueError("контрольная сумма не совпала")
                self._verify_zip(blob, rel["tag"])
                part = target.with_suffix(".part")
                part.write_bytes(blob)
                part.replace(target)
                self._zip = target
                return self._set("ready", version=rel["tag"])
            except Exception as e:
                log.warning("скачивание обновления: %s", e)
                return self._set("error", version=rel["tag"], message="Обновление не скачалось или не прошло проверку")

    @staticmethod
    def _verify_zip(blob, tag):
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            names = z.namelist()
            if not names or any(n.startswith(("/", "\\")) or ".." in Path(n).parts or ":" in n or not n.startswith("app/") for n in names):
                raise ValueError("в архиве неожиданные пути")
            if "app/main.py" not in names or "app/VERSION" not in names:
                raise ValueError("в архиве нет программы")
            if sum(i.file_size for i in z.infolist()) > 400_000_000:
                raise ValueError("архив слишком большой")
            if z.read("app/VERSION").decode("utf-8").strip() != tag:
                raise ValueError("версия в архиве не совпадает с релизом")

    # ---------- установка ----------
    def settle(self):
        """Итог прошлой замены: считает неудачи подряд и чистит кэш. Вызывается и при запуске (до проверки обновлений), и из приложения:
        иначе откат новой версии зациклил бы запуск, потому что счётчик не успевал бы вырасти."""
        res = self.last_result()
        target = self.config.get("update.target", "")
        before = self.config.get("update.installed_from", "")
        self.config.set("update.installed_from", "")
        self.config.set("update.target", "")
        if not before and not target:
            return
        failed = (res and not res.get("ok")) or (target and self.version != target)
        if failed:
            count = int(self.config.get("update.fail_count", 0) or 0) + 1 if self.config.get("update.failed", "") == target else 1
            self.config.set("update.failed", target)
            self.config.set("update.fail_count", count)
            if count >= 3:
                why = str((res or {}).get("error", "")) or f"запущена версия {self.version}"
                self.config.set("update.notify", f"Обновление до {target} не получается, остаётся прежняя версия. Причина: {why[:300]}. "
                                "Подробности: C:\\Jay\\logs\\update.log. Можно скачать Jay-Setup.exe с GitHub и поставить поверх.")
        else:
            self.config.set("update.failed", "")
            self.config.set("update.fail_count", 0)
            for old in self.cache.glob("Jay-update-*.zip"):          # применённый архив больше не нужен
                try:
                    old.unlink()
                except OSError:
                    pass

    def install(self, pid, args=()):
        """Запускает отдельный процесс замены. Вызывающий после этого сам завершает Джея. args (например --tray) передаются новому запуску."""
        if self.state.get("status") != "ready" or not self._zip or not self._zip.exists():
            return False
        try:
            self.cache.mkdir(parents=True, exist_ok=True)
            helper = self.cache / "updater_apply.py"
            shutil.copy2(Path(__file__).with_name("updater_apply.py"), helper)
            self.result_file.unlink(missing_ok=True)
            self.launch([self._python(), str(helper), str(int(pid)), str(self.home), str(self._zip), str(self.result_file), *[a for a in args if a == "--tray"]])
        except Exception:
            log.exception("не удалось запустить замену")
            return False
        log.info("замена запущена")
        self.config.set("update.installed_from", self.version)
        self.config.set("update.target", self.state.get("version", ""))
        return True

    @property
    def result_file(self):
        return self.cache / "result.json"

    def last_result(self):
        """Итог прошлой замены (один раз): {'ok': bool, 'error': str, 'version': str} или None."""
        try:
            data = json.loads(self.result_file.read_text(encoding="utf-8"))
            self.result_file.unlink(missing_ok=True)
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def _python(self):
        """pythonw из окружения Джея: без чёрного окна."""
        exe = Path(sys.executable)
        w = exe.with_name("pythonw.exe")
        return str(w if w.exists() else exe)

    @staticmethod
    def _launch(args):
        # рабочий каталог — не <home>\app: Windows не даёт переименовать папку, которая чья-то текущая (и обновление всегда падало бы)
        import tempfile
        flags = 0
        if hasattr(subprocess, "DETACHED_PROCESS"):
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW      # без DETACHED_PROCESS: с ним PowerShell может не стартовать
        subprocess.Popen(args, creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         cwd=tempfile.gettempdir())

    def _set(self, status, version="", message=""):
        self.state = {"status": status, "version": version, "message": message}
        return self.state
