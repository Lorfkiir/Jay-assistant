"""Вход в аккаунт Xiaomi (Mi Home), чтобы получить список устройств с адресами и токенами. Нужен один раз: дальше Джей работает с устройствами
напрямую по локальной сети. Пароль нигде не сохраняется, он нужен только на время входа.

Xiaomi может потребовать подтверждение входа (код или капча): тогда возвращается ссылка, которую нужно открыть в браузере.
Внимание: сервер Xiaomi закрытый, формат может измениться; поэтому всегда можно добавить устройство вручную."""
import base64
import hashlib
import http.cookiejar
import json
import logging
import os
import random
import string
import time
import urllib.parse
import urllib.request

log = logging.getLogger("xiaomi")

REGIONS = {"cn": "Китай", "de": "Европа", "ru": "Россия", "sg": "Сингапур", "us": "США", "i2": "Индия"}
VACUUM_WORDS = ("vacuum", "roborock", "rockrobo", "robot.vacuum")
SWITCH_WORDS = ("plug", "switch", "outlet", "light", "lamp", "bulb")


class CloudError(Exception):
    pass


class NeedsApproval(CloudError):
    """Xiaomi просит подтвердить вход; url — страница подтверждения."""

    def __init__(self, url):
        self.url = url
        super().__init__("Xiaomi просит подтвердить вход")


def rc4(key: bytes, data: bytes) -> bytes:
    s = list(range(256))
    j = 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) % 256
        s[i], s[j] = s[j], s[i]
    out, i, j = bytearray(), 0, 0
    for byte in data:
        i = (i + 1) % 256
        j = (j + s[i]) % 256
        s[i], s[j] = s[j], s[i]
        out.append(byte ^ s[(s[i] + s[j]) % 256])
    return bytes(out)


def _skip_1024(key: bytes, data: bytes) -> bytes:
    return rc4(key, bytes(1024) + data)[1024:]


def encrypt_rc4(signed_nonce: str, text: str) -> str:
    return base64.b64encode(_skip_1024(base64.b64decode(signed_nonce), text.encode())).decode()


def decrypt_rc4(signed_nonce: str, payload: str) -> bytes:
    return _skip_1024(base64.b64decode(signed_nonce), base64.b64decode(payload))


def make_nonce(millis: int) -> str:
    return base64.b64encode(os.urandom(8) + (millis // 60000).to_bytes(4, "big")).decode()


def signed_nonce(ssecurity: str, nonce: str) -> str:
    return base64.b64encode(hashlib.sha256(base64.b64decode(ssecurity) + base64.b64decode(nonce)).digest()).decode()


def signature(url: str, method: str, snonce: str, params: dict) -> str:
    parts = [method.upper(), url.split("com", 1)[1].replace("/app/", "/")]
    parts += [f"{k}={v}" for k, v in params.items()]
    parts.append(snonce)
    return base64.b64encode(hashlib.sha1("&".join(parts).encode()).digest()).decode()


def encrypted_params(url: str, method: str, snonce: str, nonce: str, params: dict, ssecurity: str) -> dict:
    params = dict(params)
    params["rc4_hash__"] = signature(url, method, snonce, params)
    for key, value in list(params.items()):
        params[key] = encrypt_rc4(snonce, value)
    params.update({"signature": signature(url, method, snonce, params), "ssecurity": ssecurity, "_nonce": nonce})
    return params


def parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("&&&START&&&"):
        text = text[len("&&&START&&&"):]
    return json.loads(text)


def guess_kind(model: str) -> str:
    low = (model or "").lower()
    if "roborock.vacuum" in low or "rockrobo.vacuum" in low:
        return "vacuum"
    if low.startswith(("dreame.vacuum", "xiaomi.vacuum")):
        return "vacuum_miot"
    if any(w in low for w in VACUUM_WORDS):
        return ""                                                          # Viomi и другие роботы говорят на другом наречии: пока вручную нельзя
    if any(w in low for w in SWITCH_WORDS):
        return "switch"
    return ""


class Cloud:
    def __init__(self, opener=None, clock=time.time):
        self.jar = http.cookiejar.CookieJar()
        self.opener = opener or urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.agent = "Android-7.1.1-1.0.0-ONEPLUS A3010-136-" + "".join(random.choices(string.ascii_uppercase, k=13)) + " APP/xiaomi.smarthome APPV/62830"
        self.device_id = "".join(random.choices(string.ascii_lowercase, k=6))
        self.clock = clock
        self.ssecurity = self.user_id = self.token = ""

    def _open(self, url, data=None, headers=None, cookies=None):
        head = {"User-Agent": self.agent, "Content-Type": "application/x-www-form-urlencoded", **(headers or {})}
        if cookies:
            head["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
        request = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode() if data is not None else None, headers=head)
        try:
            with self.opener.open(request, timeout=20) as r:
                return r.read().decode("utf-8", "replace")
        except OSError as e:
            raise CloudError("нет связи с сервером Xiaomi: " + str(e)[:100]) from e

    def login(self, user: str, password: str):
        cookies = {"userId": user, "sdkVersion": "3.8.6", "deviceId": self.device_id}
        first = parse_json(self._open("https://account.xiaomi.com/pass/serviceLogin?sid=xiaomiio&_json=true", cookies=cookies))
        params = {"sid": "xiaomiio", "hash": hashlib.md5(password.encode()).hexdigest().upper(), "callback": "https://sts.api.io.mi.com/sts",
                  "qs": "%3Fsid%3Dxiaomiio%26_json%3Dtrue", "user": user, "_sign": first.get("_sign", ""), "_json": "true"}
        second = parse_json(self._open("https://account.xiaomi.com/pass/serviceLoginAuth2?" + urllib.parse.urlencode(params), data={}, cookies=cookies))
        if second.get("code") != 0:
            if second.get("notificationUrl"):
                raise NeedsApproval(second["notificationUrl"])
            code = second.get("code")
            if second.get("captchaUrl") or code == 87001:
                raise CloudError("Xiaomi требует капчу. Один раз войди в аккаунт в браузере на account.xiaomi.com, пройди проверку и повтори. "
                                 "Если не помогает, добавь устройство вручную по токену")
            raise CloudError({70016: "Неверный пароль Xiaomi", 70002: "Такого аккаунта Xiaomi нет: логин это ID, почта или номер телефона",
                              81003: "Xiaomi просит подтвердить вход по коду"}.get(code, f"Вход не удался (код {code}: {str(second.get('desc') or '')[:60]})"))
        if not second.get("location") or not second.get("ssecurity"):
            raise NeedsApproval(second.get("notificationUrl") or "https://account.xiaomi.com")
        self.ssecurity, self.user_id = second["ssecurity"], str(second.get("userId", ""))
        self._open(second["location"], cookies=cookies)                       # куки serviceToken приходят при переходе по ссылке входа
        for cookie in self.jar:
            if cookie.name == "serviceToken":
                self.token = cookie.value
        if not self.token:
            raise CloudError("Xiaomi не выдал токен сессии")

    def call(self, region: str, path: str, params: dict) -> dict:
        url = "https://" + ("" if region == "cn" else region + ".") + "api.io.mi.com/app" + path
        nonce = make_nonce(int(self.clock() * 1000))
        snonce = signed_nonce(self.ssecurity, nonce)
        fields = encrypted_params(url, "POST", snonce, nonce, params, self.ssecurity)
        cookies = {"userId": self.user_id, "yetAnotherServiceToken": self.token, "serviceToken": self.token, "locale": "en_GB",
                   "timezone": "GMT+03:00", "is_daylight": "0", "dst_offset": "0", "channel": "MI_APP_STORE"}
        text = self._open(url, data=fields, cookies=cookies, headers={"Accept-Encoding": "identity", "x-xiaomi-protocal-flag-cli": "PROTOCAL-HTTP2",
                                                                       "MIOT-ENCRYPT-ALGORITHM": "ENCRYPT-RC4"})
        try:
            return json.loads(decrypt_rc4(snonce, text).decode("utf-8", "replace"))
        except ValueError as e:
            raise CloudError("непонятный ответ Xiaomi") from e

    def devices(self, region: str) -> list:
        data = self.call(region, "/home/device_list", {"data": '{"getVirtualModel":false,"getHuamiDevices":0,"get_split_device":false,"support_smart_home":true}'})
        out = []
        for d in (data.get("result") or {}).get("list", []) or []:
            if d.get("token") and d.get("localip"):
                out.append({"name": str(d.get("name", ""))[:40], "ip": str(d["localip"]), "token": str(d["token"]), "model": str(d.get("model", "")),
                            "kind": guess_kind(str(d.get("model", "")))})
        return out


def fetch_devices(user: str, password: str, region: str, cloud=None) -> list:
    """Вход и список устройств региона. Проверяет все регионы, если выбран «все»."""
    cloud = cloud or Cloud()
    if not user or not password:
        raise CloudError("Введи логин и пароль Xiaomi")
    cloud.login(user.strip(), password)
    regions = list(REGIONS) if region == "all" else [region if region in REGIONS else "de"]
    found, seen, last_error = [], set(), None
    for r in regions:
        try:
            items = cloud.devices(r)
        except CloudError as e:
            last_error = e
            continue
        for d in items:
            key = (d["ip"], d["token"])
            if key not in seen:
                seen.add(key)
                found.append(d)
    if not found and last_error is not None and len(regions) == 1:
        raise last_error
    return found
