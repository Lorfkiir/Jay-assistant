"""VPN-подписка: разбор любого формата в список серверов и сборка конфигурации для xray.

Подписки бывают разные, поэтому вход принимается в любом виде:
  * ссылка на подписку (https://...) - содержимое скачивает вызывающий код, сюда приходит текст;
  * текст подписки: base64 со списком ссылок, обычный список ссылок, Clash/Mihomo YAML,
    sing-box JSON, JSON xray (один конфиг, список конфигов или просто outbounds);
  * одна или несколько ссылок vless:// vmess:// trojan:// ss://, вставленных напрямую.

Всё приводится к одному промежуточному виду (Spec - словарь с плоскими полями), а из него
строится outbound xray. Так для каждого формата нужен только свой «читатель», а сборка одна.
Чего xray не умеет (hysteria2, tuic, wireguard...) - пропускается с понятной причиной.
Модуль чистый: сети и процессов тут нет, поэтому он целиком проверяется тестами.
"""
import base64
import binascii
import hashlib
import json
import re
import urllib.parse
from dataclasses import dataclass, field

MAX_SERVERS = 12                      # больше одновременно не держим: каждый сервер - свой локальный порт и своя проверка
MAX_TEXT = 4_000_000                  # подписка в несколько мегабайт - уже не подписка
BAD_HOSTS = {"", "0.0.0.0", "127.0.0.1", "localhost", "::1", "::"}
HOST_OK = re.compile(r"^[A-Za-z0-9._:\-\[\]]+$")
SUPPORTED = ("vless", "vmess", "trojan", "shadowsocks")
# xray отвергает ВЕСЬ конфиг из-за одного неизвестного значения, поэтому всё, что идёт в конфиг, проверяем по спискам
SS_METHODS = {"aes-128-gcm", "aes-256-gcm", "chacha20-ietf-poly1305", "chacha20-poly1305", "xchacha20-ietf-poly1305",
              "xchacha20-poly1305", "2022-blake3-aes-128-gcm", "2022-blake3-aes-256-gcm", "2022-blake3-chacha20-poly1305",
              "none", "plain"}
FLOWS = {"xtls-rprx-vision", "xtls-rprx-vision-udp443"}
FINGERPRINTS = {"chrome", "firefox", "safari", "ios", "android", "edge", "360", "qq", "random", "randomized", "randomizedalpn", "randomizednoalpn", "unsafe"}


@dataclass
class Server:
    name: str
    proto: str
    host: str
    port: int
    outbound: dict                    # готовый outbound xray без тега
    key: str = ""                     # устойчивый идентификатор: переживает обновление подписки

    def public(self) -> dict:
        """То, что можно показать в окне: без паролей и идентификаторов."""
        return {"key": self.key, "name": self.name, "proto": self.proto}


@dataclass
class Parsed:
    servers: list = field(default_factory=list)
    skipped: dict = field(default_factory=dict)       # причина -> сколько штук

    def skip(self, why: str):
        self.skipped[why] = self.skipped.get(why, 0) + 1


# ---------------------------------------------------------------- вспомогательное

def b64decode(text: str) -> bytes:
    """base64 в любом виде: обычный и url-safe, с переводами строк и без выравнивания «=»."""
    text = re.sub(r"\s+", "", text or "")
    text = text.replace("-", "+").replace("_", "/")
    text += "=" * (-len(text) % 4)
    return base64.b64decode(text, validate=False)


def clean_name(name, fallback: str) -> str:
    name = re.sub(r"[\x00-\x1f\x7f]", "", str(name or "")).strip()
    return (name or fallback)[:60]


def to_int(value, default=0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def first(params: dict, *names, default=""):
    for n in names:
        v = params.get(n)
        if v not in (None, ""):
            return v
    return default


def truthy(value) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------- Spec -> outbound xray

NETWORKS = {"tcp": "tcp", "raw": "tcp", "ws": "ws", "websocket": "ws", "grpc": "grpc", "gun": "grpc",
            "httpupgrade": "httpupgrade", "xhttp": "xhttp", "splithttp": "xhttp",
            "h2": "h2", "http": "h2"}


def stream_settings(spec: dict) -> dict:
    """Транспорт и защита соединения (TLS / Reality) по плоскому описанию."""
    network = NETWORKS.get(str(spec.get("network") or "tcp").lower())
    if network is None:
        raise ValueError(f"транспорт «{spec.get('network')}» не поддерживается")
    s = {"network": network}
    path, host = spec.get("path") or "", spec.get("host_header") or ""
    if network == "ws":
        s["wsSettings"] = {"path": path or "/", **({"headers": {"Host": host}} if host else {})}
    elif network == "grpc":
        s["grpcSettings"] = {"serviceName": spec.get("service") or path, "multiMode": spec.get("mode") == "multi"}
    elif network == "httpupgrade":
        s["httpupgradeSettings"] = {"path": path or "/", **({"host": host} if host else {})}
    elif network == "xhttp":
        s["xhttpSettings"] = {"path": path or "/", **({"host": host} if host else {}),
                              **({"mode": spec["mode"]} if spec.get("mode") else {})}
    elif network == "h2":
        s["httpSettings"] = {"path": path or "/", **({"host": [h for h in host.split(",") if h]} if host else {})}
    elif network == "tcp" and spec.get("header_type") == "http":
        s["tcpSettings"] = {"header": {"type": "http", "request": {
            "path": [p for p in (path or "/").split(",") if p],
            "headers": {"Host": [h for h in host.split(",") if h]} if host else {}}}}

    security = str(spec.get("security") or "none").lower()
    if security == "tls":
        s["security"] = "tls"
        tls = {"serverName": spec.get("sni") or host or spec["host"], "allowInsecure": bool(spec.get("insecure"))}
        if str(spec.get("fp") or "").lower() in FINGERPRINTS:
            tls["fingerprint"] = str(spec["fp"]).lower()
        if spec.get("alpn"):
            tls["alpn"] = spec["alpn"]
        s["tlsSettings"] = tls
    elif security == "reality":
        if not spec.get("pbk"):
            raise ValueError("у Reality нет публичного ключа")
        s["security"] = "reality"
        s["realitySettings"] = {"serverName": spec.get("sni") or spec["host"], "fingerprint": str(spec.get("fp") or "").lower() if str(spec.get("fp") or "").lower() in FINGERPRINTS else "chrome",
                                "publicKey": spec["pbk"], "shortId": spec.get("sid") or "", "spiderX": spec.get("spx") or ""}
    else:
        s["security"] = "none"
    return s


def build_outbound(spec: dict) -> dict:
    """Spec -> outbound xray. ValueError с русским текстом, если чего-то не хватает."""
    proto, host, port = spec["proto"], spec["host"], spec["port"]
    if proto == "vless":
        if not spec.get("id"):
            raise ValueError("нет идентификатора пользователя")
        user = {"id": spec["id"], "encryption": spec.get("encryption") or "none"}
        if spec.get("flow") in FLOWS:
            user["flow"] = spec["flow"]
        settings = {"vnext": [{"address": host, "port": port, "users": [user]}]}
    elif proto == "vmess":
        if not spec.get("id"):
            raise ValueError("нет идентификатора пользователя")
        settings = {"vnext": [{"address": host, "port": port, "users": [
            {"id": spec["id"], "alterId": to_int(spec.get("aid")), "security": spec.get("vmess_security") or "auto"}]}]}
    elif proto == "trojan":
        if not spec.get("password"):
            raise ValueError("нет пароля")
        settings = {"servers": [{"address": host, "port": port, "password": spec["password"]}]}
    elif proto == "shadowsocks":
        if not spec.get("method") or not spec.get("password"):
            raise ValueError("нет шифра или пароля")
        if str(spec["method"]).lower() not in SS_METHODS:
            raise ValueError(f"шифр {spec['method']} не поддерживается")
        spec = {**spec, "method": str(spec["method"]).lower()}
        settings = {"servers": [{"address": host, "port": port, "method": spec["method"], "password": spec["password"]}]}
    else:
        raise ValueError(f"протокол «{proto}» не поддерживается")
    return {"protocol": proto, "settings": settings, "streamSettings": stream_settings(spec)}


def make_key(proto: str, host: str, port: int, ident: str) -> str:
    return hashlib.sha1(f"{proto}|{host.lower()}|{port}|{ident}".encode("utf-8")).hexdigest()[:12]


def add_spec(result: Parsed, spec: dict, name: str):
    """Проверить Spec, собрать outbound и добавить сервер; всё негодное уходит в «пропущено»."""
    host = str(spec.get("host") or "").strip()
    port = to_int(spec.get("port"))
    if host.lower() in BAD_HOSTS or not HOST_OK.match(host):
        return result.skip("служебная строка или неверный адрес")      # «Осталось 20 ГБ» и подобное
    if not 1 <= port <= 65535:
        return result.skip("неверный порт")
    spec = {**spec, "host": host, "port": port}
    for field_ in ("id", "password", "method", "sni", "pbk", "sid", "spx", "path", "host_header", "service", "flow", "fp"):
        if spec.get(field_) is not None:
            spec[field_] = str(spec[field_])                       # YAML отдаёт числа числами, а xray ждёт строки
    try:
        outbound = build_outbound(spec)
    except ValueError as e:
        return result.skip(str(e))
    ident = spec.get("id") or spec.get("password") or ""
    result.servers.append(Server(clean_name(name, f"{host}:{port}"), spec["proto"], host, port, outbound,
                                 make_key(spec["proto"], host, port, ident)))


# ---------------------------------------------------------------- читатели: ссылки

def spec_from_params(proto: str, host: str, port, params: dict) -> dict:
    """Общая часть vless:// и trojan://: параметры строки запроса -> Spec."""
    alpn = [a for a in str(first(params, "alpn")).split(",") if a]
    default_security = "tls" if proto == "trojan" else "none"
    return {"proto": proto, "host": host, "port": port,
            "network": first(params, "type", default="tcp"), "security": first(params, "security", default=default_security),
            "sni": first(params, "sni", "peer", "serverName"), "fp": first(params, "fp"), "alpn": alpn,
            "insecure": truthy(first(params, "allowInsecure", "insecure", default="0")),
            "pbk": first(params, "pbk"), "sid": first(params, "sid"), "spx": first(params, "spx"),
            "path": first(params, "path"), "host_header": first(params, "host"),
            "service": first(params, "serviceName"), "mode": first(params, "mode"),
            "header_type": first(params, "headerType"), "flow": first(params, "flow"),
            "encryption": first(params, "encryption", default="none")}


def split_link(link: str):
    """Ссылка -> (пользователь, хост, порт, параметры, имя). Понимает IPv6 в скобках и «%»-коды."""
    parts = urllib.parse.urlsplit(link)
    user = urllib.parse.unquote(parts.username or "") if parts.username is not None else ""
    if parts.password is not None:                                   # trojan://user:pass@... - пароль целиком
        user = f"{user}:{urllib.parse.unquote(parts.password)}"
    params = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query, keep_blank_values=False).items()}
    try:
        port = parts.port
    except ValueError:
        port = None
    return user, parts.hostname or "", port, params, urllib.parse.unquote(parts.fragment)


def read_vmess_link(link: str, result: Parsed):
    body, _, fragment = link[len("vmess://"):].partition("#")       # часть панелей дописывает имя после «#» или параметры после «?»
    body = body.split("?", 1)[0]
    try:
        data = json.loads(b64decode(body).decode("utf-8", "replace"))
        if not isinstance(data, dict):
            raise ValueError
    except (ValueError, binascii.Error):
        return result.skip("повреждённая ссылка vmess")
    net = str(data.get("net") or "tcp")
    spec = {"proto": "vmess", "host": data.get("add"), "port": data.get("port"), "id": data.get("id"),
            "aid": data.get("aid"), "vmess_security": data.get("scy") or "auto", "network": net,
            "security": "tls" if str(data.get("tls") or "").lower() in ("tls", "1", "true") else "none",
            "sni": data.get("sni") or "", "fp": data.get("fp") or "",
            "alpn": [a for a in str(data.get("alpn") or "").split(",") if a],
            "path": data.get("path") or "", "host_header": data.get("host") or "",
            "service": data.get("path") if net in ("grpc", "gun") else "", "header_type": data.get("type") or "",
            "insecure": truthy(data.get("allowInsecure", 0))}
    add_spec(result, spec, data.get("ps") or urllib.parse.unquote(fragment))


def read_ss_link(link: str, result: Parsed):
    """Shadowsocks: SIP002 (ss://base64(метод:пароль)@хост:порт) и старая форма (всё в base64)."""
    body = link[len("ss://"):]
    body, _, fragment = body.partition("#")
    name = urllib.parse.unquote(fragment)
    body, _, query = body.partition("?")
    if "plugin=" in query:
        return result.skip("shadowsocks с плагином не поддерживается")
    try:
        if "@" in body:
            userinfo, _, hostport = body.rpartition("@")
            userinfo = urllib.parse.unquote(userinfo)
            if ":" not in userinfo:                                  # base64 от «метод:пароль»
                userinfo = b64decode(userinfo).decode("utf-8")
        else:
            decoded = b64decode(body).decode("utf-8")
            userinfo, _, hostport = decoded.rpartition("@")
        method, _, password = userinfo.partition(":")
        host, _, port = hostport.rstrip("/").rpartition(":")
        host = host.strip("[]")
    except (ValueError, binascii.Error):
        return result.skip("повреждённая ссылка ss")
    add_spec(result, {"proto": "shadowsocks", "host": host, "port": port, "method": method, "password": password}, name)


def read_link(link: str, result: Parsed):
    scheme = link.split("://", 1)[0].lower()
    if scheme == "vmess":
        return read_vmess_link(link, result)
    if scheme == "ss":
        return read_ss_link(link, result)
    if scheme in ("vless", "trojan"):
        user, host, port, params, name = split_link(link)
        spec = spec_from_params(scheme, host, port, params)
        spec["id" if scheme == "vless" else "password"] = user
        return add_spec(result, spec, name)
    result.skip(f"протокол {scheme} не поддерживается")


# ---------------------------------------------------------------- читатели: Clash, sing-box, xray

def read_clash(text: str, result: Parsed):
    import yaml

    class Loader(yaml.SafeLoader):
        """Числа остаются строками: «password: 0123» и «short-id: 01234567» нельзя превращать в числа (теряются нули, 01234567 - восьмеричное)."""

    Loader.yaml_implicit_resolvers = {
        k: [(tag, rx) for tag, rx in v if tag not in ("tag:yaml.org,2002:int", "tag:yaml.org,2002:float")]
        for k, v in yaml.SafeLoader.yaml_implicit_resolvers.items()}
    try:
        data = yaml.load(text, Loader=Loader)  # noqa: S506 - безопасный загрузчик, наследник SafeLoader
    except yaml.YAMLError:
        return result.skip("повреждённый YAML")
    items = data.get("proxies") if isinstance(data, dict) else None
    for p in items or []:
        if not isinstance(p, dict):
            continue
        kind = {"ss": "shadowsocks"}.get(str(p.get("type", "")).lower(), str(p.get("type", "")).lower())
        if kind not in SUPPORTED:
            result.skip(f"протокол {p.get('type')} не поддерживается")
            continue
        ws, grpc = p.get("ws-opts") or {}, p.get("grpc-opts") or {}
        reality, h2 = p.get("reality-opts") or {}, p.get("h2-opts") or {}
        net = str(p.get("network") or "tcp")
        if net == "ws" and ws.get("v2ray-http-upgrade"):
            net = "httpupgrade"
        headers = ws.get("headers") or {}
        host_header = headers.get("Host") or headers.get("host") or p.get("host") or ""
        path = ws.get("path") or ""
        if net == "h2":
            path = h2.get("path") or ""
            host_header = ",".join(h2.get("host") or []) if isinstance(h2.get("host"), list) else (h2.get("host") or "")
        elif net == "http":                                                # в Clash это TCP с HTTP-маскировкой, не h2
            http = p.get("http-opts") or {}
            net = "tcp"
            path = ",".join(http.get("path") or []) if isinstance(http.get("path"), list) else (http.get("path") or "")
            hh = (http.get("headers") or {}).get("Host") or []
            host_header = ",".join(hh) if isinstance(hh, list) else str(hh)
        elif net in ("httpupgrade", "xhttp"):
            opts = p.get("http-upgrade-opts") or p.get("xhttp-opts") or {}
            path, host_header = opts.get("path") or "", opts.get("host") or host_header
        security = "reality" if reality else ("tls" if p.get("tls") or kind == "trojan" else "none")
        spec = {"proto": kind, "host": p.get("server"), "port": p.get("port"), "id": p.get("uuid"),
                "password": p.get("password"), "method": p.get("cipher"), "aid": p.get("alterId"),
                "vmess_security": p.get("cipher") or "auto", "flow": p.get("flow") or "",
                "network": net, "security": security,
                "sni": p.get("servername") or p.get("sni") or "", "fp": p.get("client-fingerprint") or "",
                "alpn": [str(a) for a in (p.get("alpn") or [])],
                "insecure": bool(p.get("skip-cert-verify")), "pbk": reality.get("public-key") or "",
                "sid": str(reality.get("short-id") or ""), "path": path, "host_header": str(host_header or ""),
                "service": grpc.get("grpc-service-name") or "", "header_type": "http" if p.get("network") == "http" else ""}
        if p.get("plugin"):
            result.skip("shadowsocks с плагином не поддерживается")
            continue
        add_spec(result, spec, p.get("name"))


def read_singbox(data: dict, result: Parsed):
    for o in data.get("outbounds") or []:
        if not isinstance(o, dict):
            continue
        kind = str(o.get("type", "")).lower()
        if kind in ("selector", "urltest", "direct", "block", "dns", "fallback", "loadbalance"):
            continue                                                 # служебные, не серверы
        if kind not in SUPPORTED:
            result.skip(f"протокол {kind} не поддерживается")
            continue
        tls, tr = o.get("tls") or {}, o.get("transport") or {}
        reality = tls.get("reality") or {}
        headers = tr.get("headers") or {}
        host_header = headers.get("Host") or tr.get("host") or ""
        if isinstance(host_header, list):
            host_header = ",".join(host_header)
        net = {"http": "h2"}.get(str(tr.get("type") or "tcp"), str(tr.get("type") or "tcp"))
        spec = {"proto": kind, "host": o.get("server"), "port": o.get("server_port"), "id": o.get("uuid"),
                "password": o.get("password"), "method": o.get("method"), "aid": o.get("alter_id"),
                "vmess_security": o.get("security") or "auto", "flow": o.get("flow") or "",
                "network": net, "security": "reality" if reality.get("enabled") else ("tls" if tls.get("enabled") else "none"),
                "sni": tls.get("server_name") or "", "fp": (tls.get("utls") or {}).get("fingerprint") or "",
                "alpn": [str(a) for a in (tls.get("alpn") or [])], "insecure": bool(tls.get("insecure")),
                "pbk": reality.get("public_key") or "", "sid": str(reality.get("short_id") or ""),
                "path": tr.get("path") or "", "host_header": str(host_header), "service": tr.get("service_name") or ""}
        if o.get("plugin"):
            result.skip("shadowsocks с плагином не поддерживается")
            continue
        add_spec(result, spec, o.get("tag"))


def endpoint_of(outbound: dict):
    """Адрес, порт и идентификатор из готового outbound xray (для ключа и проверки)."""
    s = outbound.get("settings") or {}
    for group in (s.get("vnext"), s.get("servers")):
        if group and isinstance(group[0], dict):
            g = group[0]
            users = g.get("users") or [{}]
            ident = users[0].get("id") or g.get("password") or ""
            return str(g.get("address") or ""), to_int(g.get("port")), str(ident)
    return str(s.get("address") or ""), to_int(s.get("port")), str(s.get("id") or "")


def read_xray_json(data, result: Parsed):
    """Готовые конфиги xray: берём outbound-ы нужных протоколов как есть (только белый список протоколов)."""
    configs = data if isinstance(data, list) else [data]
    for cfg in configs:
        if not isinstance(cfg, dict):
            continue
        for o in cfg.get("outbounds") or []:
            if not isinstance(o, dict):
                continue
            proto = str(o.get("protocol", "")).lower()
            if proto in ("freedom", "blackhole", "dns", "loopback"):
                continue
            if proto not in SUPPORTED:
                result.skip(f"протокол {proto} не поддерживается")
                continue
            host, port, ident = endpoint_of(o)
            if host.lower() in BAD_HOSTS or not HOST_OK.match(host) or not 1 <= port <= 65535:
                result.skip("служебная строка или неверный адрес")
                continue
            clean = {k: v for k, v in o.items() if k in ("protocol", "settings", "streamSettings")}
            clean["protocol"] = proto
            ss = dict(clean.get("streamSettings") or {})
            ss.pop("sockopt", None)                       # dialerProxy ссылается на outbound, которого в нашем конфиге нет; interface/mark - вмешательство в систему
            for tls_key in ("tlsSettings", "realitySettings"):
                if isinstance(ss.get(tls_key), dict):
                    ss[tls_key] = {k: v for k, v in ss[tls_key].items() if k != "certificates"}   # пути к файлам на диске не нужны
            if ss:
                clean["streamSettings"] = ss
            result.servers.append(Server(clean_name(cfg.get("remarks") or o.get("tag"), f"{host}:{port}"), proto, host, port,
                                         clean, make_key(proto, host, port, ident)))


# ---------------------------------------------------------------- вход

def parse_subscription(text: str, _depth=0) -> Parsed:
    """Любой текст подписки -> Parsed(servers, skipped). Ничего не бросает: плохой ввод даёт пустой список."""
    result = Parsed()
    text = (text or "").strip().lstrip("﻿")
    if not text or len(text) > MAX_TEXT:
        return result
    if text[0] in "{[":
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if isinstance(data, dict) and any(isinstance(o, dict) and "type" in o for o in data.get("outbounds") or []):
            read_singbox(data, result)
        elif data is not None:
            read_xray_json(data, result)
    elif re.search(r"^\s*proxies\s*:", text, re.M):
        read_clash(text, result)
    elif "://" in text:
        for line in re.split(r"[\r\n]+|\s+(?=[A-Za-z][A-Za-z0-9+.-]*://)", text):     # пробелы внутри имени («#US Server 1») не режут ссылку
            line = line.strip()
            if "://" in line:
                try:
                    read_link(line.strip(), result)
                except (ValueError, KeyError, TypeError):            # одна кривая ссылка не должна ронять весь список
                    result.skip("повреждённая ссылка")
    elif _depth == 0:                                                # скорее всего base64 со списком ссылок
        try:
            decoded = b64decode(text).decode("utf-8", "replace")
        except (ValueError, binascii.Error):
            return result
        return parse_subscription(decoded, 1)
    # убрать повторы (в подписках они часто) и ограничить число серверов
    seen, unique = set(), []
    for s in result.servers:
        if s.key not in seen:
            seen.add(s.key)
            unique.append(s)
    result.servers = unique[:MAX_SERVERS]
    return result


def describe_skips(result: Parsed) -> str:
    return "; ".join(f"{why}: {n}" for why, n in result.skipped.items())


# ---------------------------------------------------------------- конфигурация xray

def build_xray_config(servers: list, ports: list, user: str, password: str, loglevel="warning") -> dict:
    """Один процесс xray на все серверы: у каждого сервера свой локальный HTTP-вход (127.0.0.1:порт, с логином и паролем),
    правило маршрутизации «вход N -> сервер N». Запасной выход - blackhole: что не подошло, никуда не уйдёт
    (иначе xray отправил бы такой трафик через первый outbound или напрямую).
    Ничего не трогает в системе: ни системный прокси, ни маршруты, ни сетевые адаптеры."""
    inbounds, outbounds, rules = [], [{"tag": "block", "protocol": "blackhole"}], []
    for i, (server, port) in enumerate(zip(servers, ports)):
        inbounds.append({"tag": f"in{i}", "listen": "127.0.0.1", "port": port, "protocol": "http",
                         "settings": {"accounts": [{"user": user, "pass": password}], "allowTransparent": False}})
        outbounds.append({**server.outbound, "tag": f"out{i}"})
        rules.append({"type": "field", "inboundTag": [f"in{i}"], "outboundTag": f"out{i}"})
    return {"log": {"loglevel": loglevel}, "inbounds": inbounds, "outbounds": outbounds,
            "routing": {"domainStrategy": "AsIs", "rules": rules}}
