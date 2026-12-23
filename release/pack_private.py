"""Упаковывает закрытые данные (private.json: источники новостей и фильтр адресов) в одну строку для секрета GitHub JAY_PRIVATE.
  python release/pack_private.py путь/к/private.json      → печатает строку (вставить в Settings → Secrets → Actions → JAY_PRIVATE)
  python release/pack_private.py путь/к/private.json --local   → ещё и кладёт app/core/private.dat для запуска из исходников
Сам private.json в репозиторий НЕ добавляется (папка private/ и private.dat в .gitignore)."""
import base64
import json
import sys
import zlib
from pathlib import Path

src = Path(sys.argv[1])
blob = base64.b64encode(zlib.compress(json.dumps(json.loads(src.read_text(encoding="utf-8")), ensure_ascii=False).encode("utf-8"), 9)).decode()
if "--local" in sys.argv:
    (Path(__file__).resolve().parents[1] / "app" / "core" / "private.dat").write_text(blob, encoding="ascii")
print(blob)
