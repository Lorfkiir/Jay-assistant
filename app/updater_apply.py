"""Замена программы на новую версию. Запускается отдельным процессом после выхода Джея (копией из папки кэша).
Только стандартная библиотека: работает, даже если сама папка app в этот момент переносится.

  python updater_apply.py <pid Джея> <папка Jay> <zip> <файл результата> [--tray]

Порядок: ждём выход Джея → закрываем «хвосты» его процессов → распаковываем в update.tmp → pip, если список библиотек изменился
(до замены: при сбое старая версия остаётся нетронутой) → app → app.old, новая → app → запускаем Джея → ждём отметку data/started.json
от новой версии. Если отметки нет (новая версия не стартовала), прежняя версия возвращается и запускается снова."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path


def log(home, text):
    line = time.strftime("%Y-%m-%dT%H:%M:%S ") + text + "\n"
    for target in (Path(home) / "logs" / "update.log", Path(os.environ.get("TEMP", home)) / "jay-update.log"):
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass


def wait_exit(pid, timeout=15.0):
    """Ждём, пока Джей закроется сам; потом закрываем принудительно."""
    def alive():
        if os.name == "nt":
            import ctypes
            k = ctypes.windll.kernel32
            h = k.OpenProcess(0x100000, False, int(pid))            # SYNCHRONIZE
            if not h:
                return False
            try:
                return k.WaitForSingleObject(h, 0) == 0x102          # WAIT_TIMEOUT: ещё жив
            finally:
                k.CloseHandle(h)
        try:
            os.kill(int(pid), 0)
            return True
        except OSError:
            return False

    end = time.time() + timeout
    while alive() and time.time() < end:
        time.sleep(0.25)
    if alive():
        return False
    return True


def retry(fn, tries=20, pause=0.5):
    """Антивирус и индексатор иногда секунду держат папку: пробуем снова."""
    last = None
    for _ in range(tries):
        try:
            return fn()
        except OSError as e:
            last = e
            time.sleep(pause)
    raise last


def extract(zip_path, dest):
    dest = Path(dest)
    if dest.exists():
        retry(lambda: shutil.rmtree(dest))
    dest.mkdir(parents=True)
    root = dest.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            name = info.filename
            if name.endswith("/"):
                continue
            target = (dest / name).resolve()
            if root not in target.parents or not name.startswith("app/"):
                raise ValueError("в архиве неожиданный путь: " + name)
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
    if not (dest / "app" / "main.py").exists():
        raise ValueError("в архиве нет app/main.py")


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest() if Path(path).exists() else ""


def launch(home, args=()):
    exe = Path(home) / "Jay.exe"
    if os.name == "nt" and exe.exists():
        subprocess.Popen([str(exe), *args], cwd=str(home), close_fds=True)
        return "Jay.exe"
    py = Path(home) / "venv" / ("Scripts/pythonw.exe" if os.name == "nt" else "bin/python")
    main = Path(home) / "app" / "main.py"
    if py.exists() and main.exists():
        subprocess.Popen([str(py), str(main), *args], cwd=str(main.parent), close_fds=True)
        return "python"
    return ""


def kill_stragglers(home):
    """Закрывает все процессы из окружения Джея и туннеля (кроме себя): они держат файлы и мешают переименованию папки."""
    if os.name != "nt":
        return
    h = str(home).replace("'", "''")
    script = ("Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne %d -and $_.ExecutablePath -and ("
              "$_.ExecutablePath.StartsWith('%s\\venv\\', 'OrdinalIgnoreCase') -or $_.ExecutablePath.StartsWith('%s\\data\\xray\\', 'OrdinalIgnoreCase')) } "
              "| ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" % (os.getpid(), h, h))
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, timeout=30, creationflags=0x08000000)
    except (OSError, subprocess.SubprocessError):
        pass


def marker(home):
    try:
        data = json.loads((Path(home) / "data" / "started.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def wait_started(home, version, since, timeout, tick=None):
    """Новая версия сама пишет data/started.json, когда дошла до работы. Ждём эту отметку."""
    end = time.time() + timeout
    while time.time() < end:
        m = marker(home)
        if m.get("version") == version and float(m.get("time", 0) or 0) >= since:
            return True
        if tick:
            tick()
        time.sleep(1.0)
    return False


def swap(app, old, new):
    """app → old, new → app, с повторами. Возвращает, перенесена ли прежняя папка."""
    if old.exists():
        retry(lambda: shutil.rmtree(old), tries=30)
    retry(lambda: os.replace(app, old), tries=40)
    try:
        retry(lambda: os.replace(new, app), tries=40)
    except OSError:
        os.replace(old, app)
        raise


class Locked(RuntimeError):
    pass


class Lock:
    """Один помощник за раз: повторный запуск пока идёт замена не должен мешать."""

    def __init__(self, home):
        self.path = Path(home) / "update.lock"

    def __enter__(self):
        try:
            if time.time() - self.path.stat().st_mtime < 1800:
                raise Locked("замена уже идёт")
        except OSError:
            pass
        self.path.write_text(str(os.getpid()), encoding="utf-8")
        return self

    def touch(self):
        try:
            os.utime(self.path)
        except OSError:
            pass

    def __exit__(self, *exc):
        self.path.unlink(missing_ok=True)


def apply(pid, home, zip_path, result_file, run_pip=True, relaunch=True, args=(), verify_timeout=90.0):
    home = Path(home)
    app, old, tmp = home / "app", home / "app.old", home / "update.tmp"
    result = {"ok": False, "error": "", "time": time.time()}
    swapped = locked = False
    try:
        with Lock(home) as lock:
            os.chdir(home)                                # сам процесс не должен стоять в app, который переименовываем
            log(home, f"обновление: {zip_path} (Джей pid {pid})")
            if not wait_exit(pid):
                log(home, "Джей не закрылся за 15 секунд")
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(int(pid)), "/F"], capture_output=True)
                    wait_exit(pid, 8)
            kill_stragglers(home)
            time.sleep(0.5)
            extract(zip_path, tmp)
            new_version = (tmp / "app" / "VERSION").read_text(encoding="utf-8").strip() if (tmp / "app" / "VERSION").exists() else ""
            if run_pip and file_hash(app / "requirements.txt") != file_hash(tmp / "app" / "requirements.txt"):
                lock.touch()
                log(home, "список библиотек изменился: pip install")                     # до замены: сбой pip оставит прежнюю версию целой
                py = home / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
                flags = 0x08000000 if os.name == "nt" else 0
                p = subprocess.run([str(py), "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "-r",
                                    str(tmp / "app" / "requirements.txt")], capture_output=True, timeout=900, creationflags=flags)
                if p.returncode != 0:
                    raise RuntimeError("pip: " + p.stdout.decode("utf-8", "replace")[-300:] + p.stderr.decode("utf-8", "replace")[-300:])
            swap(app, old, tmp / "app")
            swapped = True
            cfg_old = old / "config.yaml"
            if cfg_old.exists():                               # настройки пользователя живут в data/settings.json, а config.yaml — значения по умолчанию:
                shutil.copy2(cfg_old, app / "config.yaml.old")  # берём новый, а прежний кладём рядом на случай ручных правок
            started = time.time()
            if relaunch:
                (home / "data" / "started.json").unlink(missing_ok=True)
                log(home, "запуск: " + (launch(home, args) or "нечего запускать"))
                if not wait_started(home, new_version, started - 1, verify_timeout, tick=lock.touch):
                    raise RuntimeError(f"новая версия {new_version} не запустилась за {int(verify_timeout)} секунд")
            result["ok"] = True
            result["version"] = new_version
            log(home, "готово")
    except Exception as e:
        locked = isinstance(e, Locked)
        result["error"] = f"{type(e).__name__}: {e}"
        log(home, "сбой: " + result["error"])
        try:
            if swapped and old.exists():
                kill_stragglers(home)
                time.sleep(1.0)
                shutil.rmtree(app, ignore_errors=True)
                retry(lambda: os.replace(old, app), tries=40)
                log(home, "прежняя версия возвращена")
                if relaunch:
                    log(home, "запуск прежней: " + (launch(home, args) or "нечего запускать"))
        except Exception as e2:
            log(home, "откат не удался: " + str(e2))
    finally:
        if not locked:                                        # чужая замена в процессе: её временную папку и результат не трогаем
            shutil.rmtree(tmp, ignore_errors=True)
            try:
                Path(result_file).parent.mkdir(parents=True, exist_ok=True)
                Path(result_file).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
    if relaunch and not swapped and not locked and not result["ok"]:
        log(home, "запуск прежней: " + (launch(home, args) or "нечего запускать"))         # замена не началась (например, pip): Джея всё равно запускаем
    return result


if __name__ == "__main__":
    if len(sys.argv) < 5:
        sys.exit(__doc__)
    apply(int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4], args=[a for a in sys.argv[5:] if a == "--tray"])
