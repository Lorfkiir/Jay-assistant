"""Замена программы на новую версию. Запускается отдельным процессом после выхода Джея (копией из папки кэша).
Только стандартная библиотека: работает, даже если сама папка app в этот момент переносится.

  python updater_apply.py <pid Джея> <папка Jay> <zip> <файл результата>

Порядок: ждём выход Джея → распаковываем в update.tmp → app → app.old, новая → app → переносим config.yaml →
pip, если список библиотек изменился → пишем результат (ok/ошибка) → запускаем Джея. При любом сбое прежняя версия возвращается."""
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


def launch(home):
    exe = Path(home) / "Jay.exe"
    if os.name == "nt" and exe.exists():
        os.startfile(str(exe))                                       # noqa: S606
        return "Jay.exe"
    py = Path(home) / "venv" / ("Scripts/pythonw.exe" if os.name == "nt" else "bin/python")
    main = Path(home) / "app" / "main.py"
    if py.exists() and main.exists():
        subprocess.Popen([str(py), str(main)], cwd=str(main.parent), close_fds=True)
        return "python"
    return ""


def apply(pid, home, zip_path, result_file, run_pip=True, relaunch=True):
    home = Path(home)
    app, old, tmp = home / "app", home / "app.old", home / "update.tmp"
    result = {"ok": False, "error": "", "time": time.time()}
    moved = False
    try:
        os.chdir(home)                                # на всякий случай: сам процесс не должен стоять в app, который переименовываем
        log(home, f"обновление: {zip_path} (Джей pid {pid})")
        if not wait_exit(pid):
            log(home, "Джей не закрылся за 15 секунд")
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(int(pid)), "/F"], capture_output=True)
                wait_exit(pid, 8)
        time.sleep(0.5)
        extract(zip_path, tmp)
        if old.exists():
            retry(lambda: shutil.rmtree(old))
        retry(lambda: os.replace(app, old))
        moved = True
        retry(lambda: os.replace(tmp / "app", app))
        cfg_old = old / "config.yaml"
        if cfg_old.exists():                                   # настройки пользователя живут в data/settings.json, а config.yaml — значения по умолчанию:
            shutil.copy2(cfg_old, app / "config.yaml.old")     # берём новый (новые сценарии, программы, слова), а прежний кладём рядом на случай ручных правок
        if run_pip and file_hash(old / "requirements.txt") != file_hash(app / "requirements.txt"):
            log(home, "список библиотек изменился: pip install")
            py = home / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            flags = 0x08000000 if os.name == "nt" else 0
            p = subprocess.run([str(py), "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "-r",
                                str(app / "requirements.txt")], capture_output=True, timeout=900, creationflags=flags)
            if p.returncode != 0:
                raise RuntimeError("pip: " + p.stdout.decode("utf-8", "replace")[-300:] + p.stderr.decode("utf-8", "replace")[-300:])
        result["ok"] = True
        result["version"] = (app / "VERSION").read_text(encoding="utf-8").strip() if (app / "VERSION").exists() else ""
        log(home, "готово")
    except Exception as e:
        result["error"] = f"{type(e).__name__}: {e}"
        log(home, "сбой: " + result["error"])
        try:
            if moved and old.exists():
                if app.exists():
                    shutil.rmtree(app, ignore_errors=True)
                os.replace(old, app)
                log(home, "прежняя версия возвращена")
        except Exception as e2:
            log(home, "откат не удался: " + str(e2))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            Path(result_file).parent.mkdir(parents=True, exist_ok=True)
            Path(result_file).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    if relaunch:
        log(home, "запуск: " + (launch(home) or "нечего запускать"))
    return result


if __name__ == "__main__":
    if len(sys.argv) < 5:
        sys.exit(__doc__)
    apply(int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4])
