import json
import os
import subprocess
import threading
from pathlib import Path

IS_WINDOWS = os.name == "nt"
NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
BELOW_NORMAL = 0x00004000 if IS_WINDOWS else 0      # тяжёлые фоновые задачи не отнимают процессор у голоса и окна


def read_json(path: Path, default):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):                      # нет файла, битый JSON, мусорные байты
        return default
    if isinstance(default, (dict, list)) and not isinstance(value, type(default)):
        return default                                 # файл правили руками или он обрезан: форма не та, живём с запасным значением
    return value


def user_home() -> Path:
    """Домашняя папка пользователя (одна функция вместо четырёх копий)."""
    return Path(os.environ.get("USERPROFILE", str(Path.home())))


def human_size(n) -> str:
    """«1,5 КБ», «300 МБ», «5,0 ГБ»; None — «—»."""
    if n is None:
        return "—"
    n = float(n)
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if n < 1024 or unit == "ТБ":
            text = f"{n:.0f}" if unit == "Б" or n >= 100 else f"{n:.1f}".replace(".", ",")
            return f"{text} {unit}"
        n /= 1024


def write_json(path: Path, value) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def oem_encoding():
    """Кодовая страница консольных программ (на русской Windows cp866)."""
    if IS_WINDOWS:
        try:
            import ctypes
            return f"cp{ctypes.windll.kernel32.GetOEMCP()}"
        except (AttributeError, OSError):
            pass
    return "cp866"


def decode_output(raw: bytes) -> str:
    """Вывод программы: сначала UTF-8 (так отвечает PowerShell, мы это просим), иначе кодовая страница консоли.
    Раньше третьей попыткой была cp1251, но cp866 разбирает любые байты, и она никогда не срабатывала."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode(oem_encoding(), "replace")


def run(args, timeout=10, low=False):
    """Запуск без консольного окна. Возвращает (код, вывод). low=True: пониженный приоритет."""
    p = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=NO_WINDOW | (BELOW_NORMAL if low else 0))
    return p.returncode, decode_output(p.stdout + p.stderr)


def powershell(script: str, timeout=10, low=False):
    script = "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + script
    return run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], timeout, low)


class CancelToken:
    """Отмена запроса и озвучки из другого потока."""

    def __init__(self):
        self._event = threading.Event()
        self._callbacks = []
        self._lock = threading.Lock()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def on_cancel(self, fn) -> None:
        with self._lock:
            if not self._event.is_set():
                self._callbacks.append(fn)
                return
        fn()

    def cancel(self) -> None:
        with self._lock:
            self._event.set()
            callbacks, self._callbacks = self._callbacks, []
        for fn in callbacks:
            try:
                fn()
            except Exception:
                pass
