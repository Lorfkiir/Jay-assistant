"""Локальный протокол Xiaomi miIO (UDP 54321): управление устройствами в одной сети с компьютером без облака.

Нужны адрес устройства и токен (32 символа из Mi Home / выгрузки токенов). Сообщения шифруются AES-128-CBC,
ключ - md5(токен), вектор - md5(ключ + токен). Токен лежит в хранилище ключей (в Windows зашифрован DPAPI)."""
import hashlib
import itertools
import json
import socket
import struct
import time

PORT = 54321
HELLO = bytes.fromhex("21310020") + b"\xff" * 28


class MiioError(Exception):
    pass


class MiioTimeout(MiioError):
    """Устройство не отвечает совсем: пробовать другие команды бессмысленно."""


def _cipher(token: bytes):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = hashlib.md5(token).digest()
    iv = hashlib.md5(key + token).digest()
    return Cipher(algorithms.AES(key), modes.CBC(iv))


def encrypt(token: bytes, data: bytes) -> bytes:
    pad = 16 - len(data) % 16
    enc = _cipher(token).encryptor()
    return enc.update(data + bytes([pad]) * pad) + enc.finalize()


def decrypt(token: bytes, data: bytes) -> bytes:
    dec = _cipher(token).decryptor()
    raw = dec.update(data) + dec.finalize()
    pad = raw[-1] if raw else 0
    return raw[:-pad] if 1 <= pad <= 16 else raw


def build_packet(token: bytes, device_id: bytes, stamp: int, payload: bytes) -> bytes:
    body = encrypt(token, payload)
    head = struct.pack(">2sH4s4sI", b"\x21\x31", 32 + len(body), b"\0\0\0\0", device_id, stamp)
    return head + hashlib.md5(head + token + body).digest() + body


def parse_packet(token: bytes, packet: bytes) -> bytes:
    if len(packet) < 32 or packet[:2] != b"\x21\x31":
        raise MiioError("неожиданный ответ устройства")
    length = struct.unpack(">H", packet[2:4])[0]
    body = packet[32:length]
    if hashlib.md5(packet[:16] + token + body).digest() != packet[16:32]:
        raise MiioError("ответ не прошёл проверку (неверный токен?)")
    return decrypt(token, body) if body else b""


class Device:
    def __init__(self, ip: str, token_hex: str, timeout: float = 3.0, sock_factory=None):
        try:
            self.token = bytes.fromhex(token_hex.strip())
        except ValueError:
            raise MiioError("токен должен состоять из 32 символов 0-9 и a-f") from None
        if len(self.token) != 16:
            raise MiioError("токен должен состоять из 32 символов 0-9 и a-f")
        self.ip, self.timeout = ip, timeout
        self._factory = sock_factory or (lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        self._ids = itertools.count(int(time.time()) % 100000 + 1)
        self.device_id, self._delta = None, 0

    def _exchange(self, sock, data: bytes, tries: int = 3) -> bytes:
        """UDP иногда теряет пакеты: до трёх попыток."""
        for attempt in range(tries):
            sock.sendto(data, (self.ip, PORT))
            try:
                return sock.recvfrom(4096)[0]
            except socket.timeout:
                continue
            except OSError as e:
                raise MiioTimeout("нет связи с устройством: " + str(e)[:80]) from None
        raise MiioTimeout("устройство не отвечает: проверь адрес и что оно включено")

    def call(self, method: str, params=None):
        sock = self._factory()
        sock.settimeout(self.timeout)
        try:
            hello = self._exchange(sock, HELLO)
            if len(hello) < 32:
                raise MiioError("устройство ответило неправильно")
            self.device_id = hello[8:12]
            stamp = struct.unpack(">I", hello[12:16])[0] + 1
            payload = json.dumps({"id": next(self._ids), "method": method, "params": params if params is not None else []}).encode()
            reply = parse_packet(self.token, self._exchange(sock, build_packet(self.token, self.device_id, stamp, payload)))
        finally:
            sock.close()
        try:
            data = json.loads(reply.rstrip(b"\0").decode("utf-8", "replace"))
        except ValueError:
            raise MiioError("устройство прислало непонятный ответ") from None
        if not isinstance(data, dict):
            raise MiioError("устройство прислало непонятный ответ")
        if data.get("error"):
            err = data["error"]
            raise MiioError(str(err.get("message", err) if isinstance(err, dict) else err)[:120])
        return data.get("result")
