"""Ключи API: отдельно от config.yaml, в Windows зашифрованы DPAPI текущего пользователя."""
import base64
import logging

from . import paths
from .util import IS_WINDOWS, read_json, write_json

log = logging.getLogger("keys")


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("n", wintypes.DWORD), ("p", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    src = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = Blob()
    crypt = ctypes.windll.crypt32
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("DPAPI: ошибка")
    try:
        return ctypes.string_at(out.p, out.n)
    finally:
        ctypes.windll.kernel32.LocalFree(out.p)


class KeyStore:
    def __init__(self, path=None):
        self.path = path or paths.DATA / "keys.json"

    def get(self, name: str) -> str:
        stored = read_json(self.path, {}).get(name, "")
        if not isinstance(stored, str):
            return ""
        if stored.startswith("dpapi:"):
            try:
                return _dpapi(base64.b64decode(stored[6:]), False).decode("utf-8")
            except Exception:
                log.exception("ключ %s не расшифрован", name)
                return ""
        return stored

    def stored(self, name: str) -> bool:
        return bool(read_json(self.path, {}).get(name))

    def unreadable(self, name: str) -> bool:
        """Ключ записан, но расшифровать не выходит (файл с другого компьютера или из-под другого пользователя Windows)."""
        return self.stored(name) and not self.get(name)

    def set(self, name: str, value: str) -> None:
        data = read_json(self.path, {})
        value = value.strip()
        if value and IS_WINDOWS:
            value = "dpapi:" + base64.b64encode(_dpapi(value.encode("utf-8"), True)).decode()
        if value:
            data[name] = value
        else:
            data.pop(name, None)
        write_json(self.path, data)
