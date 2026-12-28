"""Личный туннель Джея: его собственный трафик идёт через VPN-подписку пользователя, остальной компьютер не затронут.

Как это устроено:
  * подписка разбирается в список серверов (core/vpnsub.py);
  * запускается один процесс xray, у которого для каждого сервера свой локальный HTTP-вход 127.0.0.1:порт
    (с логином и паролем, чтобы им не мог пользоваться посторонний процесс на этом компьютере);
  * все серверы проверяются одновременно настоящим запросом, выбирается самый быстрый; если он отвалился -
    переключение на другой без перезапуска, просто другой порт;
  * сетевой слой Джея (core/net.py) ставит этот локальный адрес первым маршрутом - и больше ничего.
Системный прокси, маршруты, адаптеры, переменные окружения НЕ меняются, поэтому обычный VPN у человека
включается и выключается независимо: xray просто ходит в интернет так, как ходит компьютер в данный момент.
Подписка и список серверов лежат в хранилище ключей (в Windows зашифрованы DPAPI), не в config.yaml.
"""
import hashlib
import io
import json
import logging
import os
import platform
import re
import secrets
import socket
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx

from . import paths, vpnsub
from .util import BELOW_NORMAL, IS_WINDOWS, NO_WINDOW, read_json, run, write_json

log = logging.getLogger("tunnel")

PROBE_URL = "https://cp.cloudflare.com/generate_204"     # 204 без тела; тот же адрес проверяют сами клиенты VPN
PROBE_URLS = (PROBE_URL, "https://www.gstatic.com/generate_204")
PROBE_TIMEOUT = 6.0
WATCH = 180.0                 # как часто проверять, что выбранный сервер жив (одним лёгким запросом)
RETRY = 25.0                  # повтор после неудачи
REFRESH_EVERY = 6 * 3600      # подписку обновляем раз в 6 часов
NUDGE_GAP = 60.0              # не чаще: сигнал «сеть не работает» от сетевого слоя
MAX_SERVERS = vpnsub.MAX_SERVERS          # одна константа на подписку и туннель: каждый сервер — свой порт и своя проверка
PROBE_WORKERS = 4             # проверяем по несколько штук, а не пачкой в десяток: меньше всплесков трафика и пинга
START_WAIT = 20.0             # сколько ждать, пока xray откроет порты
XRAY_BASE = "https://github.com/XTLS/Xray-core/releases/latest/download/"
USER_AGENTS = ("v2rayN/7.0", "sing-box/1.9", "clash.meta")   # разные панели отдают разные форматы в зависимости от клиента


def xray_asset() -> str:
    return "Xray-windows-arm64-v8a.zip" if platform.machine().lower() in ("arm64", "aarch64") else "Xray-windows-64.zip"


def verify_digest(data: bytes, digest_text: str) -> bool:
    """Сверка SHA-256 с файлом .dgst, который выкладывает проект рядом с релизом."""
    m = re.search(r"(?i)sha-?2?-?256\s*=\s*([0-9a-f]{64})", digest_text or "")
    return bool(m) and hashlib.sha256(data).hexdigest() == m.group(1).lower()


def download_xray(get, folder: Path, progress=lambda text: None) -> Path:
    """Скачать xray с GitHub, сверить контрольную сумму и положить только xray.exe.
    get(url) -> bytes. Без совпадения суммы файл не запускается никогда."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    name = xray_asset()
    progress("скачиваю xray")
    archive = get(XRAY_BASE + name)
    digest = get(XRAY_BASE + name + ".dgst").decode("utf-8", "replace")
    if not verify_digest(archive, digest):
        raise RuntimeError("контрольная сумма xray не совпала, файл не используется")
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        member = next((n for n in z.namelist() if n.lower() in ("xray.exe", "xray")), None)
        if not member:
            raise RuntimeError("в архиве нет xray")
        target = folder / ("xray.exe" if IS_WINDOWS else "xray")
        tmp = target.with_name(target.name + ".part")
        tmp.write_bytes(z.read(member))                    # имя берём своё, из архива - только содержимое
    os.replace(tmp, target)
    return target


def validate_server(exe: Path, server, folder: Path) -> bool:
    """Проверка одного сервера самим xray (`run -test`): годится ли его описание. Нужна, когда общий запуск не удался:
    xray отвергает весь конфиг из-за одного непонятного ему сервера, и надо найти виноватого."""
    import subprocess

    path = Path(folder) / "check.json"
    try:
        path.write_text(json.dumps(vpnsub.build_xray_config([server], [free_ports(1)[0]], "t", "t")), encoding="utf-8")
        done = subprocess.run([str(exe), "run", "-test", "-c", str(path)], capture_output=True, timeout=10,
                              creationflags=NO_WINDOW, cwd=str(Path(exe).parent))
        return done.returncode == 0
    except Exception:
        return True                                         # проверить не вышло: не выбрасываем сервер зря
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def free_ports(count: int) -> list:
    """Свободные порты на 127.0.0.1. Сокеты держим открытыми, пока не набрали все, чтобы порты не повторились."""
    socks, ports = [], []
    try:
        for _ in range(count):
            s = socket.socket()
            s.bind(("127.0.0.1", 0))
            socks.append(s)
            ports.append(s.getsockname()[1])
    finally:
        for s in socks:
            s.close()
    return ports


def port_listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False


def probe_route(route: str):
    """Настоящий запрос через локальный вход: миллисекунды или None. Так проверяется весь путь до интернета.
    Адресов два: если провайдер или сервер режет один из них, второй всё равно покажет, что туннель жив."""
    for url in PROBE_URLS:
        started = time.monotonic()
        try:
            with httpx.Client(proxy=route, trust_env=False, timeout=PROBE_TIMEOUT) as client:
                if client.get(url).status_code in (200, 204):
                    return int((time.monotonic() - started) * 1000)
        except Exception:
            continue
    return None


def launch_xray(exe: Path, config_path: Path, log_path: Path):
    """Запуск без окна и с пониженным приоритетом; сообщения xray уходят в лог, а не в канал (иначе он может зависнуть)."""
    import subprocess

    log_path.parent.mkdir(parents=True, exist_ok=True)
    if log_path.exists() and log_path.stat().st_size > 1_000_000:
        log_path.unlink()
    out = open(log_path, "ab")
    try:
        return subprocess.Popen([str(exe), "run", "-c", str(config_path)], stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                                creationflags=NO_WINDOW | BELOW_NORMAL, cwd=str(exe.parent))
    finally:
        out.close()                                        # у дочернего процесса своя копия дескриптора


class Cancelled(Exception):
    """Запуск отменён: пока он шёл, подписку сменили или Джей закрывается. Не ошибка."""


class Tunnel:
    def __init__(self, config, keys, fetch, emit=lambda kind, data: None, folder=None, log_path=None,
                 launcher=launch_xray, prober=probe_route, downloader=download_xray, request=None, validator=validate_server):
        """config - объект с get(); keys - KeyStore; fetch(url, agent) -> текст подписки;
        request(url) -> bytes для скачивания xray; остальное подменяется в тестах."""
        self.config, self.keys, self.fetch, self.emit = config, keys, fetch, emit
        self.folder = Path(folder or paths.DATA / "xray")
        self.log_path = Path(log_path or paths.LOGS / "xray.log")
        self.state_path = self.folder / "state.json"
        self.launcher, self.prober, self.downloader, self.request, self.validator = launcher, prober, downloader, request, validator
        self.state, self.message = "off", ""
        self.servers, self.ping = [], {}
        self.active = None                              # Server, через которого идёт трафик
        self.user, self.password, self.ports, self.proc = "", "", [], None
        self.issued = set()                             # все маршруты, выданные этим туннелем (чтобы net их не запоминал на диск)
        self._lock = threading.RLock()
        self._wake, self._stop, self._thread = threading.Event(), threading.Event(), None
        self._last_nudge = 0.0
        self._recheck = False
        self._refresh_asked = False
        self._gen = 0                                   # растёт при каждой смене подписки/остановке: устаревший запуск сам себя отменяет
        self._starting_since = 0.0
        self.retire = lambda routes: None               # net подписывается: закрыть соединения со старыми адресами туннеля
        meta = read_json(self.state_path, {})
        self.updated = float(meta.get("updated", 0) or 0)
        self.last_good = str(meta.get("last_good", ""))
        self._has_sub = bool(self.keys.get("vpn_sub"))   # запоминаем: проверка идёт на каждый сетевой запрос, а ключи зашифрованы
        self._load_cache()

    # ------------------------------------------------------------ настройки и состояние

    @property
    def enabled(self) -> bool:
        return bool(self.config.get("vpn.enabled", False)) and self._has_sub

    def has_subscription(self) -> bool:
        return self._has_sub

    def _set(self, state: str, message: str = ""):
        changed = (state, message) != (self.state, self.message)
        if state == "starting" and self.state != "starting":
            self._starting_since = time.monotonic()
        self.state, self.message = state, message
        if changed:
            self.emit("vpn", self.status())

    def route(self) -> str:
        """Адрес локального входа выбранного сервера или пустая строка, если туннель сейчас не готов."""
        with self._lock:
            if self.state != "ready" or self.active is None or self.proc is None:
                return ""
            try:
                port = self.ports[self.servers.index(self.active)]
            except ValueError:
                return ""
            url = f"http://{self.user}:{self.password}@127.0.0.1:{port}"
            self.issued.add(url)
            return url

    def owns(self, route: str) -> bool:
        return route in self.issued

    def wait_ready(self, timeout: float) -> bool:
        """Подождать запуск (нужно в первые секунды после старта Джея). Если туннель не стартует - сразу False."""
        # ждём только первые секунды запуска: если туннель поднимается дольше (скачивает xray), запросы не должны каждый раз стоять
        end = self._starting_since + timeout
        while self.state == "starting" and time.monotonic() < end and not self._stop.is_set():
            time.sleep(0.1)
        return self.state == "ready"

    def status(self) -> dict:
        """Состояние для окна. Без адресов, паролей и идентификаторов."""
        with self._lock:
            return {"enabled": self.enabled, "has_sub": self.has_subscription(), "state": self.state, "message": self.message,
                    "count": len(self.servers), "active": self.active.name if self.active else "",
                    "selected": str(self.config.get("vpn.selected", "") or ""), "updated": self.updated,
                    "servers": [{**s.public(), "ms": self.ping.get(s.key)} for s in self.servers]}

    # ------------------------------------------------------------ кэш серверов

    def _load_cache(self):
        try:
            raw = json.loads(self.keys.get("vpn_servers") or "[]")
            self.servers = [vpnsub.Server(**d) for d in raw][:vpnsub.MAX_SERVERS]
        except (ValueError, TypeError):
            self.servers = []

    def _save_cache(self):
        try:
            self.keys.set("vpn_servers", json.dumps([s.__dict__ for s in self.servers], ensure_ascii=False))
            write_json(self.state_path, {"updated": self.updated, "last_good": self.last_good})
        except OSError:
            log.warning("список серверов не сохранён")

    # ------------------------------------------------------------ подписка

    def load_text(self, source: str) -> str:
        """Текст подписки: по ссылке (пробуем разных «клиентов») или то, что вставили как есть."""
        source = source.strip()
        if not re.match(r"(?i)^https?://\S+$", source):
            return source
        last, error = None, None
        for agent in USER_AGENTS:
            try:
                text = self.fetch(source, agent)
            except Exception as e:                                  # панель могла отказать только одному «клиенту»: пробуем следующего
                error = e
                continue
            if vpnsub.parse_subscription(text).servers:
                return text
            last = text
        if last is None and error is not None:
            raise error
        return last or ""

    def check_source(self, source: str) -> vpnsub.Parsed:
        """Разобрать подписку, ничего не меняя. ValueError с понятным текстом, если серверов нет."""
        source = (source or "").strip()
        if not source:
            raise ValueError("Подписка пустая")
        try:
            text = self.load_text(source)
        except Exception as e:
            raise ValueError(f"Не удалось скачать подписку: {str(e)[:150]}") from e
        parsed = vpnsub.parse_subscription(text)
        if not parsed.servers:
            why = vpnsub.describe_skips(parsed)
            raise ValueError("В подписке нет подходящих серверов" + (f" ({why})" if why else "") +
                             ". Поддерживаются VLESS, VMess, Trojan, Shadowsocks.")
        return parsed

    def set_subscription(self, source: str) -> dict:
        """Сохранить новую подписку (после проверки) и перезапустить туннель."""
        parsed = self.check_source(source)
        self.keys.set("vpn_sub", source.strip())
        self._has_sub = True
        self._apply(parsed)
        self.restart()
        return {"count": len(parsed.servers), "skipped": vpnsub.describe_skips(parsed)}

    def clear_subscription(self):
        self.keys.set("vpn_sub", "")
        self.keys.set("vpn_servers", "")
        self._has_sub = False
        with self._lock:
            self.servers, self.ping, self.active = [], {}, None
        self.updated, self.last_good = 0.0, ""
        self._save_cache()
        self.restart()

    def _apply(self, parsed: vpnsub.Parsed):
        with self._lock:
            self.servers, self.ping = self._limit(list(parsed.servers)), {}
            self.updated = time.time()
        self._save_cache()

    def _limit(self, servers):
        """Не больше MAX_SERVERS: выбранный человеком и последний рабочий остаются в списке всегда."""
        if len(servers) <= MAX_SERVERS:
            return servers
        keep = {str(self.config.get("vpn.selected", "") or ""), self.last_good}
        head = [s for s in servers if s.key in keep]
        rest = [s for s in servers if s.key not in keep]
        return (head + rest)[:MAX_SERVERS]

    def refresh(self):
        """Скачать подписку заново. Ошибка сети не ломает работу: остаётся прежний список."""
        parsed = self.check_source(self.keys.get("vpn_sub"))
        parsed.servers = self._limit(list(parsed.servers))
        with self._lock:
            same = [(s.key, s.outbound) for s in self.servers] == [(s.key, s.outbound) for s in parsed.servers]
            if same:
                for old, new in zip(self.servers, parsed.servers):
                    old.name = new.name                     # изменилось только название («Осталось N ГБ»): процесс и порты те же
                self.updated = time.time()
        if same:
            self._save_cache()
        else:
            self._stop_proc()                               # порядок, состав или параметры серверов изменились: порты и конфиг пересобираем
            self._apply(parsed)

    def request_refresh(self):
        self._refresh_asked = True
        self._wake.set()

    # ------------------------------------------------------------ xray

    def binary(self) -> Path:
        return self.folder / ("xray.exe" if IS_WINDOWS else "xray")

    def ensure_binary(self) -> Path:
        exe = self.binary()
        if exe.exists():
            return exe
        if not self.request:
            raise RuntimeError("нет xray и нечем его скачать")
        self._set("starting", "Скачиваю xray (один раз)")
        try:
            return self.downloader(self.request, self.folder)
        except Exception as e:
            raise RuntimeError(f"не удалось скачать xray ({str(e)[:120]}). Переустанови Джея через Jay-Setup.exe (xray внутри) "
                               f"или положи xray.exe в папку {self.folder}") from e

    def _kill_stale(self):
        """Если Джей раньше завершился аварийно, его xray мог остаться. Убиваем только процесс с этим PID и именем xray."""
        pid_file = self.folder / "xray.pid"
        try:
            pid = int(pid_file.read_text().strip())
        except (OSError, ValueError):
            return
        if IS_WINDOWS:
            try:
                run(["taskkill", "/F", "/PID", str(pid), "/FI", "IMAGENAME eq xray.exe"], timeout=8)
            except Exception:
                log.info("старый xray не завершён")
        try:
            pid_file.unlink()
        except OSError:
            pass

    def _start_proc(self):
        exe = self.ensure_binary()
        self._kill_stale()
        gen = self._gen
        servers = list(self.servers)
        ports = free_ports(len(servers))
        user, password = "jay", secrets.token_hex(12)
        cfg_path = self.folder / "config.json"
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps(vpnsub.build_xray_config(servers, ports, user, password)), encoding="utf-8")
        proc = self.launcher(exe, cfg_path, self.log_path)
        try:
            end = time.monotonic() + START_WAIT
            while not port_listening(ports[0]):
                if proc.poll() is not None or time.monotonic() > end:
                    raise RuntimeError("xray не запустился: " + self._log_tail())
                time.sleep(0.1)
        except Exception:
            self._terminate(proc)
            raise
        finally:
            try:
                cfg_path.unlink()                           # в конфиге данные доступа к серверам: после старта файл не нужен
            except OSError:
                pass
        try:
            (self.folder / "xray.pid").write_text(str(proc.pid))
        except OSError:
            pass
        with self._lock:
            if gen != self._gen or self._stop.is_set():
                cancelled = True                            # пока xray стартовал, подписку сменили или Джей закрывают
            else:
                cancelled = False
                if self.proc is not None:
                    self._terminate(self.proc)              # на всякий случай: двух процессов быть не должно
                self.proc, self.ports, self.user, self.password = proc, ports, user, password
                self.servers = servers
                self.active = None
        if cancelled:
            self._terminate(proc)
            try:
                (self.folder / "xray.pid").unlink()
            except OSError:
                pass
            raise Cancelled()

    def _start_with_pruning(self):
        """Запуск; если xray отверг конфиг, находим серверы, которые ему не нравятся, убираем их и пробуем ещё раз.
        Так один странный сервер в подписке не отключает остальные."""
        try:
            return self._start_proc()
        except Cancelled:
            raise
        except RuntimeError:
            if len(self.servers) < 2:
                raise
            exe = self.binary()
            good = [s for s in self.servers if self.validator(exe, s, self.folder)]
            if not good or len(good) == len(self.servers):
                raise                                       # виноватого не нашли: честная ошибка лучше угадывания
            log.warning("из подписки убраны серверы, которые xray не принял: %d", len(self.servers) - len(good))
            with self._lock:
                self.servers = good
            self._save_cache()
            return self._start_proc()

    def _log_tail(self) -> str:
        try:
            lines = self.log_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()
            return " | ".join(lines[-3:])[:300] or "в логе пусто"
        except OSError:
            return "лога нет"

    @staticmethod
    def _terminate(proc):
        if proc is None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def _stop_proc(self):
        with self._lock:
            proc, self.proc, self.active = self.proc, None, None
            self.ports = []
            retired, self.issued = list(self.issued), set()
        self._terminate(proc)
        if retired:
            self.retire(retired)
        try:
            (self.folder / "xray.pid").unlink()
        except OSError:
            pass

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    # ------------------------------------------------------------ выбор сервера

    def probe_all(self):
        """Проверить все серверы одновременно. Как только отвечает первый, туннель уже «готов»;
        когда ответили все, выбирается лучший: ручной выбор человека, если он работает, иначе самый быстрый."""
        with self._lock:
            servers, ports, user, password, gen = list(self.servers), list(self.ports), self.user, self.password, self._gen
        if not servers or not self.alive():
            return
        with ThreadPoolExecutor(max_workers=min(PROBE_WORKERS, len(servers))) as pool:
            pairs = sorted(zip(servers, ports), key=lambda sp: sp[0].key != self.last_good)          # прошлый рабочий сервер проверяем первым
            futures = {pool.submit(self.prober, f"http://{user}:{password}@127.0.0.1:{p}"): s for s, p in pairs}
            for future in as_completed(futures):
                server = futures[future]
                try:
                    ms = future.result()
                except Exception:
                    ms = None
                with self._lock:
                    if gen != self._gen:
                        return                              # пока проверяли, туннель перезапустили: результаты устарели
                    self.ping[server.key] = ms
                    if ms is not None and self.active is None:
                        self.active = server
                        self._set("ready", f"Работает через «{server.name}», {ms} мс")
        with self._lock:
            if gen != self._gen:
                return
            self._choose_best()
            remember = self.active.key if self.active else ""
        if remember:
            self.last_good = remember
            self._save_cache()
        self.emit("vpn", self.status())

    def _choose_best(self):
        """Итоговый выбор по всем результатам (вызывать под замком). Мёртвый сервер активным не остаётся никогда."""
        alive = [s for s in self.servers if self.ping.get(s.key) is not None]
        if not alive:
            self.active = None
            self._set("error", "Ни один сервер подписки не отвечает")
            return
        wanted = str(self.config.get("vpn.selected", "") or "")
        best = next((s for s in alive if s.key == wanted), None) or min(alive, key=lambda s: self.ping[s.key])
        self.active = best
        self._set("ready", f"Работает через «{best.name}», {self.ping[best.key]} мс")

    def nudge(self):
        """Сетевой слой сообщает: через туннель не получилось. Просим внеочередную проверку (не чаще раза в 15 с)."""
        now = time.monotonic()
        if self.state == "ready" and now - self._last_nudge > NUDGE_GAP:
            self._last_nudge = now
            self._recheck = True
            self._wake.set()

    def select(self, key: str):
        """Ручной выбор сервера; пустая строка - снова автоматически."""
        self.config.set("vpn.selected", key or "")
        with self._lock:
            target = next((s for s in self.servers if s.key == key), None)
            if target and self.ping.get(key) is not None and self.proc:
                self.active = target
                self._set("ready", f"Работает через «{target.name}», {self.ping[key]} мс")
        self._recheck = True
        self._wake.set()

    # ------------------------------------------------------------ основной цикл

    def step(self):
        """Один проход: привести туннель в рабочее состояние. Возвращает, через сколько секунд повторить (None - ждать сигнала)."""
        if not self.enabled:
            self._stop_proc()
            self._set("off", "")
            return None
        if not self.servers or self._refresh_asked or time.time() - self.updated > REFRESH_EVERY:
            self._refresh_asked = False
            try:
                self.refresh()
            except Exception as e:
                log.warning("подписка не обновлена: %s", e)
                self.updated = time.time() - REFRESH_EVERY + 900        # следующая попытка через 15 минут, а не каждую минуту
                if not self.servers:
                    self._set("error", str(e)[:200])
                    return RETRY * 2
        if not self.alive():
            self._stop_proc()
            self._set("starting", "Запускаю туннель")
            try:
                self._start_with_pruning()
            except Cancelled:
                return 0.0                                    # подписку сменили на ходу: сразу заново с новой
            except Exception as e:
                log.warning("туннель не запущен: %s", e)
                self._set("error", str(e)[:200])
                return RETRY
            self.probe_all()
        elif self._recheck or self.active is None:
            self._recheck = False
            self.probe_all()
        else:
            ms = self.prober(self.route())
            if ms is None:
                self.probe_all()                              # выбранный отвалился: заново выбираем из всех
            else:
                self.ping[self.active.key] = ms
        return WATCH if self.state == "ready" else RETRY

    def _main(self):
        delay = 0.0
        while not self._stop.is_set():
            self._wake.wait(delay)
            self._wake.clear()
            if self._stop.is_set():
                break
            try:
                delay = self.step()
            except Cancelled:
                delay = 0.0
            except Exception:
                log.exception("туннель")
                self._set("error", "Внутренняя ошибка туннеля, подробности в журнале")
                delay = RETRY
            if delay is None:
                delay = 3600.0

    def start(self):
        """Запуск фонового потока. Если подписки нет - поток просто спит и не стоит ничего."""
        if self._thread and self._thread.is_alive():
            return
        if self.enabled:
            self._set("starting", "Запускаю туннель")
        self._stop.clear()
        self._thread = threading.Thread(target=self._main, name="tunnel", daemon=True)
        self._thread.start()

    def restart(self):
        """Применить новые настройки: перезапуск туннеля (включили, выключили, сменили подписку)."""
        with self._lock:
            self._gen += 1
        self._stop_proc()
        self._set("starting" if self.enabled else "off", "Запускаю туннель" if self.enabled else "")
        self._wake.set()

    def stop(self):
        with self._lock:
            self._gen += 1
        self._stop.set()
        self._wake.set()
        self._stop_proc()
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=3)                    # поток мог как раз запускать xray: он увидит отмену и закроет процесс сам
        self._stop_proc()
