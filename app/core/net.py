"""Сетевые маршруты: прокси из настроек -> последний рабочий -> системные -> напрямую -> порты VPN.

Переменные окружения не изменяются; httpx создаётся с trust_env=False.
"""
import contextlib
import importlib.util
import logging
import socket
import threading
import time
import urllib.parse

import httpx

from . import paths
from .util import IS_WINDOWS, read_json, write_json

log = logging.getLogger("net")

DIRECT = ""
LOCAL_PORTS = ((10808, "socks5h"), (10809, "http"), (7890, "http"), (1080, "socks5h"))
HTTP2 = importlib.util.find_spec("h2") is not None
MAX_ROUTES = 5
PROBE_TTL = 30.0           # как долго помнить, открыт ли локальный порт VPN
NO_TUNNEL = ("vpnsub", "vpnbin")   # подписку и сам xray скачиваем в обход туннеля: его для этого ещё нет или он ею и питается
PREFER_DIRECT = ("rates", "weather", "web", "check")   # российские и обычные сайты: сначала напрямую, туннель только если не вышло
DIRECT_TTL = 600.0        # столько минут прямой путь считается рабочим после удачного запроса (только в памяти, после перезапуска заново)
DIRECT_RETRY = 300.0      # раз в 5 минут лёгкий прогрев пробует обойтись без туннеля: вдруг включён обычный VPN или регион открылся
DIRECT_LIMIT = 10.0       # прямой путь, пока не доказал работу, ждём недолго: дальше сразу туннель
TRIAL_TIMEOUT = 4.0
TUNNEL_WAIT = 8.0          # сколько ждать готовности туннеля в первом запросе после запуска
KEEPALIVE = 25.0           # соединения старше этого не переиспользуются (после сбоя VPN они мёртвые)


def normalize_proxy(url: str, default_scheme: str = "http") -> str:
    """Реестр Windows отдаёт socks:// и socks4://, а httpx/requests их не понимают."""
    url = (url or "").strip().rstrip("/")
    if not url:
        return DIRECT
    if "://" not in url:
        url = f"{default_scheme}://{url}"
    scheme, rest = url.split("://", 1)
    scheme = scheme.lower()
    if scheme in ("socks", "socks4", "socks4a", "socks5", "socks5h"):
        scheme = "socks5h"
    elif scheme not in ("http", "https"):
        scheme = "http"
    return f"{scheme}://{rest}"


def parse_proxy_server(value: str) -> list:
    """Разбор строки ProxyServer из реестра: 'host:port' или 'http=..;https=..;socks=..'."""
    value = (value or "").strip()
    if not value:
        return []
    if "=" not in value:
        return [normalize_proxy(value)]
    found = {}
    for item in value.split(";"):
        if "=" in item:
            kind, addr = item.split("=", 1)
            found[kind.strip().lower()] = addr.strip()
    result = []
    for kind in ("https", "http", "socks"):
        if found.get(kind):
            url = normalize_proxy(found[kind], "socks5h" if kind == "socks" else "http")
            if url not in result:
                result.append(url)
    return result


def system_proxies() -> list:
    if not IS_WINDOWS:
        return []
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
            if not winreg.QueryValueEx(key, "ProxyEnable")[0]:
                return []
            return parse_proxy_server(winreg.QueryValueEx(key, "ProxyServer")[0])
    except OSError:
        return []


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.15):
            return True
    except OSError:
        return False


def route_name(route: str) -> str:
    if not route:
        return "напрямую"
    parts = urllib.parse.urlsplit(route)
    host = parts.hostname or "?"
    return f"{parts.scheme}://{host}:{parts.port}" if parts.port else f"{parts.scheme}://{host}"


class NetError(Exception):
    """Ни один маршрут не сработал. Текст содержит причину по каждому."""

    def __init__(self, attempts):
        self.attempts = attempts
        text = "; ".join(f"{route_name(r)}: {why}" for r, why in attempts) or "нет доступных маршрутов"
        super().__init__(text)


class ApiError(Exception):
    def __init__(self, status: int, body: str, route: str):
        self.status, self.body, self.route = status, body, route
        super().__init__(f"HTTP {status} ({route_name(route)}): {body[:400]}")


def region_blocked(status: int, body: str) -> bool:
    low = body.lower()
    if status in (400, 403) and any(s in low for s in (
            "location is not supported", "unsupported_country", "country, region, or territory")):
        return True
    return status == 403 and ("<html" in low or "access denied" in low)


def explain(error: Exception) -> str:
    text = str(error)
    kind = type(error).__name__
    if "CERTIFICATE_VERIFY_FAILED" in text:
        return "ошибка проверки сертификата"
    if isinstance(error, httpx.ConnectTimeout):
        return "таймаут подключения"
    if isinstance(error, httpx.ReadTimeout):
        return "сервер не ответил вовремя"
    return f"{kind}: {text[:160]}" if text else kind


class Net:
    def __init__(self, get_proxy=lambda: "", state_path=None, system=system_proxies,
                 probe=port_open, local_ports=LOCAL_PORTS, tunnel=None):
        self.get_proxy, self.system, self.probe, self.local_ports = get_proxy, system, probe, local_ports
        self.tunnel = tunnel                      # личный туннель по VPN-подписке (core/tunnel.py) или None
        self.state_path = state_path or paths.DATA / "route.json"
        self.good = read_json(self.state_path, {})
        self.last_activity = 0.0
        self._clients = {}
        self._probed = {}
        self.direct_ok = {}                       # сервис -> до какого момента прямой путь считается рабочим
        self._trial_at = {}                       # сервис -> когда в последний раз пробовали идти напрямую вместо туннеля
        self._lock = threading.Lock()

    def routes(self, service: str, with_ports=False, trial=False) -> list:
        """Маршруты по порядку. Порты локальных VPN проверяются только по просьбе (with_ports): это лишние доли секунды на каждый запрос."""
        if service.startswith("local"):
            return [DIRECT]
        out = []
        extra = 0

        def add(r):
            if r not in out:
                out.append(r)

        tunnel_route = ""
        tunnel = self.tunnel
        if tunnel and service not in NO_TUNNEL and tunnel.enabled:
            if service not in PREFER_DIRECT:
                tunnel.wait_ready(TUNNEL_WAIT)    # первые секунды после запуска: туннель ещё поднимается, а запрос уже просится
            tunnel_route = tunnel.route()
            if tunnel_route:
                extra = 1
        # туннель первым, но если без него уже работало (обычный VPN, открытый регион), идём напрямую: двойной VPN только добавляет пинг
        direct_first = bool(tunnel_route) and self.direct_ok.get(service, 0.0) > time.monotonic()
        if tunnel_route and service not in PREFER_DIRECT and not direct_first and not trial:
            add(tunnel_route)
        if direct_first and self.good.get(service) is not None and not tunnel.owns(self.good[service]):
            add(self.good[service])
        manual = normalize_proxy(self.get_proxy())
        if manual:
            add(manual)
        if service in self.good and not (tunnel and tunnel.owns(self.good[service])):
            add(self.good[service])
        for r in self.system():
            add(r)
        add(DIRECT)
        if tunnel_route:
            add(tunnel_route)                     # для PREFER_DIRECT: после прямого; для остальных уже стоит первым
        if with_ports:
            for port, scheme in self.local_ports:
                r = f"{scheme}://127.0.0.1:{port}"
                if r not in out and self.port_is_open(port):
                    add(r)
        return out[:MAX_ROUTES + (1 if manual else 0) + extra]

    def port_is_open(self, port: int) -> bool:
        now = time.monotonic()
        cached = self._probed.get(port)
        if cached and now - cached[0] < PROBE_TTL:
            return cached[1]
        result = self.probe(port)
        self._probed[port] = (now, result)
        return result

    def evict(self, route: str, verify=True):
        """Выбросить соединения маршрута: после сбоя сети они считаются мёртвыми."""
        with self._lock:
            client = self._clients.pop((route, id(verify)), None)
        if client:
            try:
                client.close()
            except Exception:
                pass

    def client(self, route: str, verify=True) -> httpx.Client:
        key = (route, id(verify))
        with self._lock:
            if key not in self._clients:
                self._clients[key] = httpx.Client(
                    proxy=route or None, trust_env=False, http2=HTTP2, verify=verify,
                    limits=httpx.Limits(max_keepalive_connections=4, keepalive_expiry=KEEPALIVE),
                    follow_redirects=False)
            return self._clients[key]

    def remember(self, service: str, route: str):
        if self.tunnel and self.tunnel.owns(route):
            return                                # адрес туннеля меняется при каждом запуске и содержит пароль: на диск не пишем
        if self.tunnel and self.tunnel.enabled:
            self.direct_ok[service] = time.monotonic() + DIRECT_TTL
        if self.good.get(service) != route:
            self.good[service] = route
            try:
                write_json(self.state_path, self.good)
            except OSError:
                log.warning("маршрут не сохранён")
            log.info("рабочий маршрут %s: %s", service, route_name(route))

    def _route_iter(self, service, light=False):
        now = time.monotonic()
        trial = bool(self.tunnel and service not in NO_TUNNEL and service not in PREFER_DIRECT and self.tunnel.enabled
                     and self.direct_ok.get(service, 0.0) <= now and light and getattr(self.tunnel, "state", "ready") == "ready"
                     and (service not in self._trial_at or now - self._trial_at[service] > DIRECT_RETRY))
        if trial:
            self._trial_at[service] = now
        for r in self.routes(service, trial=trial):
            own = bool(self.tunnel and self.tunnel.owns(r))
            direct_probe = (trial or self.direct_ok.get(service, 0.0) > now) and not own and service not in PREFER_DIRECT and bool(self.tunnel and self.tunnel.enabled)
            yield r, (TRIAL_TIMEOUT if trial and r == DIRECT else DIRECT_LIMIT if direct_probe else None)    # прямой путь без туннеля ждём недолго
        for r in self.routes(service, with_ports=True):      # порты VPN — только когда обычные маршруты не помогли
            yield r, False

    def _open(self, service, method, url, timeout, verify, kw):
        attempts = []
        blocked = None
        deadline = time.monotonic() + timeout       # общий бюджет на перебор маршрутов
        tried = set()
        for route, short in self._route_iter(service, light=timeout <= 10):      # пробу «без туннеля» делает только лёгкий прогрев, не ответ пользователю
            if route in tried:
                continue
            tried.add(route)
            own_route = bool(self.tunnel and self.tunnel.owns(route))
            if attempts and time.monotonic() > deadline and not own_route:      # туннелю бюджет не режем: он как раз запасной после неудачного прямого
                break
            response = None
            for attempt in (1, 2):
                try:
                    client = self.client(route, verify)
                    limit = min(timeout, short) if short else timeout      # пробный заход напрямую недолгий
                    request = client.build_request(method, url, timeout=httpx.Timeout(limit, connect=3.0), **kw)
                    response = client.send(request, stream=True)
                    break
                except (httpx.TransportError, httpx.InvalidURL, ImportError, ValueError, OSError) as e:
                    stale = isinstance(e, (httpx.ReadError, httpx.RemoteProtocolError, httpx.WriteError, httpx.CloseError))
                    if stale or isinstance(e, httpx.ReadTimeout):
                        self.evict(route, verify)             # мёртвое соединение (смена VPN, сон): следующий запрос будет свежим
                    if stale and attempt == 1:                # мгновенный обрыв на старом соединении лечится одним повтором
                        log.info("%s через %s: соединение устарело, повторяю", service, route_name(route))
                        continue
                    if self.tunnel and self.tunnel.owns(route):
                        self.tunnel.nudge()               # туннель мог отвалиться: пусть проверит себя и при нужде сменит сервер
                    if self.good.get(service) == route:
                        self.good.pop(service, None)          # прежний прямой путь больше не работает: дальше туннель снова первый
                    if not own_route:
                        self.direct_ok.pop(service, None)
                    attempts.append((route, explain(e)))
                    log.info("%s через %s не удалось: %s", service, route_name(route), explain(e))
                    break
            if response is None:
                continue
            self.last_activity = time.monotonic()
            if response.status_code >= 400:
                try:
                    body = response.read().decode("utf-8", "replace")
                except httpx.HTTPError:
                    body = ""
                response.close()
                error = ApiError(response.status_code, body, route)
                if region_blocked(response.status_code, body) or response.status_code == 407:
                    blocked = error
                    if not own_route:
                        self.direct_ok.pop(service, None)
                    attempts.append((route, f"HTTP {response.status_code}: регион или прокси отклонён"))
                    continue
                self.remember(service, route)
                raise error
            self.remember(service, route)
            return response, route
        if blocked and len(attempts) == 1:
            raise blocked
        raise NetError(attempts)

    @contextlib.contextmanager
    def stream(self, service, method, url, timeout=20.0, verify=True, cancel=None, **kw):
        response, route = self._open(service, method, url, timeout, verify, kw)
        if cancel:
            cancel.on_cancel(response.close)
        try:
            yield response, route
        finally:
            response.close()

    def request(self, service, method, url, timeout=10.0, verify=True, **kw):
        """Обычный запрос. Возвращает (response с прочитанным телом, маршрут)."""
        with self.stream(service, method, url, timeout=timeout, verify=verify, **kw) as (response, route):
            try:
                response.read()
            except httpx.TransportError as e:
                raise NetError([(route, explain(e))]) from e
            return response, route

    def get_bytes(self, service, url, timeout=30.0, headers=None, limit=60_000_000, redirects=5):
        """Скачать файл целиком, идя по перенаправлениям вручную (только на https). Для подписки и xray."""
        for _ in range(redirects + 1):
            response, _route = self.request(service, "GET", url, timeout=timeout, headers=headers or {})
            if response.status_code in (301, 302, 303, 307, 308) and response.headers.get("location"):
                url = urllib.parse.urljoin(url, response.headers["location"])
                if not url.lower().startswith("https://"):
                    raise NetError([("", "перенаправление не на https")])
                continue
            if len(response.content) > limit:
                raise NetError([("", "файл слишком большой")])
            return response.content
        raise NetError([("", "слишком много перенаправлений")])

    def drop_routes(self, routes):
        """Закрыть соединения со старыми адресами туннеля (после перезапуска у него новый порт и пароль)."""
        with self._lock:
            dead = [k for k in self._clients if k[0] in set(routes)]
            clients = [self._clients.pop(k) for k in dead]
        for c in clients:
            try:
                c.close()
            except Exception:
                pass

    def close(self):
        with self._lock:
            for c in self._clients.values():
                c.close()
            self._clients.clear()
