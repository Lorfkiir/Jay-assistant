"""Закрытые данные сборки: список новостных источников и фильтр адресов.
Лежат в файле core/private.dat, которого НЕТ в репозитории (он в .gitignore): при сборке релиза его создаёт GitHub Actions из секрета JAY_PRIVATE.
Нет файла (запуск из исходников) — работают открытые значения по умолчанию."""
import base64
import json
import zlib
from pathlib import Path

PATH = Path(__file__).with_name("private.dat")


def load(path=PATH):
    try:
        data = json.loads(zlib.decompress(base64.b64decode(Path(path).read_bytes())).decode("utf-8"))
    except (OSError, ValueError, zlib.error):
        return {}
    return data if isinstance(data, dict) else {}
