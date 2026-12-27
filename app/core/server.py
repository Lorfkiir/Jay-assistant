"""Управление своим Linux-сервером (Ubuntu) по SSH. Используется ssh.exe, который есть в Windows 10/11.

Вход только по ключу: пароли Джей не хранит и не спрашивает. Ключ создаётся кнопкой в настройках, публичную часть
нужно один раз добавить на сервер (ssh-copy-id или строка в ~/.ssh/authorized_keys).
Нейросеть не получает произвольную командную строку: только готовые действия, имена сервисов проходят проверку.
Всё, что меняет состояние сервера, выполняется после отдельного «да» в следующей реплике."""
import logging
import re
import shutil
from pathlib import Path

from .confirm import Pending
from .util import human_size, run, user_home

log = logging.getLogger("server")

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9@._:-]{0,63}$")
HOST_RE = re.compile(r"^[A-Za-z0-9._:-]{1,253}$")
USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")

OVERVIEW = (
    "echo UP=$(cut -d. -f1 /proc/uptime); echo LOAD=$(cut -d' ' -f1-3 /proc/loadavg); "
    "echo MEM=$(free -m | awk '/Mem:/{print $3\" \"$2}'); echo DISK=$(df -h / | awk 'NR==2{print $3\" \"$2\" \"$5}'); "
    "echo TEMP=$(cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null); "
    "echo FAILED=$(systemctl --failed --no-legend --plain 2>/dev/null | awk '{print $1}' | tr '\\n' ' '); "
    "echo REBOOT=$([ -f /var/run/reboot-required ] && echo 1 || echo 0)")
UPDATES = "apt list --upgradable 2>/dev/null | grep -c upgradable"

ACTIONS = {          # действие -> (шаблон команды, описание, таймаут)
    "restart": ("sudo -n systemctl restart {name}", "перезапустить сервис {name}", 40),
    "start": ("sudo -n systemctl start {name}", "запустить сервис {name}", 40),
    "stop": ("sudo -n systemctl stop {name}", "остановить сервис {name}", 40),
    "docker_restart": ("docker restart {name}", "перезапустить контейнер {name}", 60),
    "update": ("sudo -n apt-get update", "обновить список пакетов", 120),
    "upgrade": ("sudo -n DEBIAN_FRONTEND=noninteractive apt-get -y upgrade", "установить обновления пакетов", 600),
    "reboot": ("sudo -n systemctl reboot", "перезагрузить сервер", 20),
    "shutdown": ("sudo -n systemctl poweroff", "выключить сервер", 20),
}
NEEDS_NAME = {"restart", "start", "stop", "docker_restart"}


def ssh_exe() -> str:
    return shutil.which("ssh") or r"C:\Windows\System32\OpenSSH\ssh.exe"


def keygen_exe() -> str:
    return shutil.which("ssh-keygen") or r"C:\Windows\System32\OpenSSH\ssh-keygen.exe"


def explain(out: str) -> str:
    """Понятная причина вместо вывода ssh."""
    low = (out or "").lower()
    if "permission denied" in low:
        return "Сервер не принял ключ Джея. Добавь публичный ключ из настроек в ~/.ssh/authorized_keys на сервере."
    if "timed out" in low or "no route" in low:
        return "Сервер не отвечает: проверь адрес, порт и что он включён."
    if "refused" in low:
        return "Соединение отклонено: на сервере не запущен SSH или другой порт."
    if "could not resolve" in low or "name or service" in low:
        return "Не нашёл такой адрес сервера."
    if "host key verification failed" in low or "remote host identification has changed" in low:
        return "Отпечаток сервера изменился. Если ты его не менял, не подключайся; иначе удали его строку из .ssh\\known_hosts."
    if "a password is required" in low or "sudo:" in low:
        return "Для этого действия нужен sudo без пароля для этого пользователя."
    return (out or "").strip()[-300:] or "неизвестная ошибка"


def uptime_ru(seconds: int) -> str:
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    out = []
    if days:
        out.append(f"{days} дн.")
    if hours:
        out.append(f"{hours} ч")
    if minutes or not out:
        out.append(f"{minutes} мин")
    return " ".join(out)


class Server:
    def __init__(self, config, runner=run, turns=None, key_dir=None, find_ssh=ssh_exe, find_keygen=keygen_exe):
        self.config, self.runner = config, runner
        self.key_dir = Path(key_dir or (user_home() / ".ssh"))
        self.find_ssh, self.find_keygen = find_ssh, find_keygen
        self.pending = Pending(turns, 600)

    # ------------------------------------------------------------ настройки

    @property
    def key_path(self) -> Path:
        return self.key_dir / "jay_ed25519"

    def settings(self) -> dict:
        c = self.config
        return {"host": str(c.get("server.host", "") or ""), "user": str(c.get("server.user", "") or ""),
                "port": int(c.get("server.port", 22) or 22)}

    def configured(self) -> bool:
        s = self.settings()
        return bool(s["host"] and s["user"])

    def save(self, host, user, port) -> str:
        host, user = str(host or "").strip(), str(user or "").strip()
        try:
            port = int(port or 22)
        except (TypeError, ValueError):
            return "Порт должен быть числом."
        if not HOST_RE.match(host):
            return "Адрес сервера указан неверно."
        if not USER_RE.match(user):
            return "Имя пользователя указано неверно."
        if not 1 <= port <= 65535:
            return "Порт от 1 до 65535."
        self.config.set("server.host", host)
        self.config.set("server.user", user)
        self.config.set("server.port", port)
        return ""

    def public_key(self) -> str:
        try:
            return Path(str(self.key_path) + ".pub").read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def make_key(self) -> str:
        """Создать ключ, если его нет. Возвращает публичную часть."""
        if not self.public_key():
            self.key_dir.mkdir(parents=True, exist_ok=True)
            code, out = self.runner([self.find_keygen(), "-t", "ed25519", "-N", "", "-C", "jay", "-f", str(self.key_path)], timeout=20)
            if code != 0:
                raise RuntimeError("Не получилось создать ключ: " + out.strip()[-200:])
        return self.public_key()

    # ------------------------------------------------------------ выполнение

    def exec(self, command: str, timeout: float = 25):
        """(код, вывод). Ошибки соединения превращаются в понятный RuntimeError."""
        s = self.settings()
        if not (s["host"] and s["user"]):
            raise RuntimeError("Сервер не настроен: вкладка «Сервер» в настройках.")
        if not self.public_key():
            raise RuntimeError("Нет ключа: создай его во вкладке «Сервер».")
        args = [self.find_ssh(), "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ConnectionAttempts=1", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3",
                "-o", "StrictHostKeyChecking=accept-new", "-o", "LogLevel=ERROR",
                "-o", "IdentitiesOnly=yes", "-i", str(self.key_path), "-p", str(s["port"]), f"{s['user']}@{s['host']}", command]
        try:
            code, out = self.runner(args, timeout=timeout)
        except Exception as e:
            raise RuntimeError("Не получилось подключиться: " + str(e)[:150]) from e
        if code == 255:
            raise RuntimeError(explain(out))
        return code, out

    # ------------------------------------------------------------ чтение

    @staticmethod
    def parse_overview(out: str) -> dict:
        data = {}
        for line in out.splitlines():
            key, _, value = line.partition("=")
            if key in ("UP", "LOAD", "MEM", "DISK", "TEMP", "FAILED", "REBOOT"):
                data[key] = value.strip()
        return data

    def overview(self) -> str:
        code, out = self.exec(OVERVIEW)
        d = self.parse_overview(out)
        if not d:
            return "Сервер ответил, но данных нет: " + out.strip()[:200]
        parts = []
        if d.get("UP", "").isdigit():
            parts.append("работает " + uptime_ru(int(d["UP"])))
        if d.get("LOAD"):
            parts.append("нагрузка " + d["LOAD"])
        mem = d.get("MEM", "").split()
        if len(mem) == 2 and mem[1].isdigit() and int(mem[1]):
            used, total = int(mem[0]), int(mem[1])
            parts.append(f"память {used * 100 // total}% из {human_size(total * 1024 * 1024)}")
        disk = d.get("DISK", "").split()
        if len(disk) == 3:
            parts.append(f"диск занят {disk[2]} ({disk[0]} из {disk[1]})")
        if d.get("TEMP", "").isdigit():
            parts.append(f"температура {int(d['TEMP']) // 1000} °C")
        text = ", ".join(parts) + "."
        failed = d.get("FAILED", "").split()
        text += f" Упавшие сервисы: {', '.join(failed[:8])}." if failed else " Упавших сервисов нет."
        if d.get("REBOOT") == "1":
            text += " Нужна перезагрузка после обновлений."
        return text

    def updates(self) -> str:
        code, out = self.exec(UPDATES, timeout=60)
        n = out.strip().splitlines()[-1] if out.strip() else "0"
        return f"Доступно обновлений пакетов: {n}." if n.isdigit() else "Не удалось узнать про обновления."

    def services(self) -> str:
        code, out = self.exec("systemctl list-units --type=service --state=running --no-legend --plain | awk '{print $1}'")
        names = [n.removesuffix(".service") for n in out.split() if n.endswith(".service")]
        return f"Работает сервисов: {len(names)}. " + ", ".join(names[:25]) + ("…" if len(names) > 25 else "")

    def service(self, name: str) -> str:
        self._check_name(name)
        code, out = self.exec(f"systemctl is-active {name}")
        state = {"active": "работает", "inactive": "остановлен", "failed": "упал", "activating": "запускается"}.get(out.strip(), out.strip()[:40])
        return f"Сервис {name}: {state}."

    def docker(self) -> str:
        code, out = self.exec("docker ps --format '{{.Names}}: {{.Status}}'")
        if code != 0:
            return "Docker недоступен для этого пользователя."
        lines = [ln for ln in out.splitlines() if ln.strip()]
        return ("Контейнеры: " + "; ".join(lines[:15])) if lines else "Запущенных контейнеров нет."

    def logs(self, name: str, lines: int = 20) -> str:
        self._check_name(name)
        lines = max(1, min(int(lines or 20), 50))
        code, out = self.exec(f"journalctl -u {name} -n {lines} --no-pager -o cat")
        return out.strip()[-3000:] or "Журнал пуст."

    @staticmethod
    def _check_name(name: str):
        if not NAME_RE.match(str(name or "")):
            raise RuntimeError("Имя указано неверно.")

    # ------------------------------------------------------------ изменения: только после «да»

    def stage(self, action: str, name: str = "") -> str:
        if action not in ACTIONS:
            raise RuntimeError("Такого действия нет. Доступны: " + ", ".join(ACTIONS))
        if action in NEEDS_NAME:
            self._check_name(name)
        template, label, _ = ACTIONS[action]
        text = label.format(name=name)
        self.pending.arm((action, name))
        return f"Готов {text} на {self.settings()['host']}. Скажи «да», чтобы выполнить, или «отмена»."

    def confirm(self) -> str:
        payload, why = self.pending.take()
        if payload is None:
            return {"same_turn": "Жду ответа человека: «да» должен сказать он сам.", "expired": "Время ожидания вышло, подготовь действие заново."}.get(
                why, "Нечего выполнять.")
        action, name = payload
        template, label, timeout = ACTIONS[action]
        try:
            code, out = self.exec(template.format(name=name), timeout=timeout)
        except RuntimeError as e:
            if action in ("reboot", "shutdown") and any(m in str(e).lower() for m in ("closed by remote", "connection reset", "broken pipe")):
                return f"Команда отправлена: {label.format(name=name)}."       # сервер оборвал соединение сам, это норма при перезагрузке
            return str(e)
        if code != 0:
            return f"Не вышло: {explain(out)}"
        return f"Готово: {label.format(name=name)}."

    def cancel(self) -> str:
        had = bool(self.pending)
        self.pending.clear()
        return "Отменил." if had else "Нечего отменять."
