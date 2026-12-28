"""Скачивает xray для установщика (с проверкой SHA-256) и кладёт xray.exe в dist/stage/extra.
Так VPN в Джее не зависит от доступа к GitHub при первом запуске."""
import hashlib
import io
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

BASE = "https://github.com/XTLS/Xray-core/releases/latest/download/"
NAME = "Xray-windows-64.zip"
OUT = Path(__file__).resolve().parents[1] / "dist" / "stage" / "extra"


def get(url):
    with urllib.request.urlopen(url, timeout=120) as r:
        return r.read()


def main():
    archive, digest = get(BASE + NAME), get(BASE + NAME + ".dgst").decode("utf-8", "replace")
    m = re.search(r"(?i)sha-?2?-?256\s*=\s*([0-9a-f]{64})", digest)
    if not m or hashlib.sha256(archive).hexdigest() != m.group(1).lower():
        sys.exit("контрольная сумма xray не совпала")
    OUT.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        (OUT / "xray.exe").write_bytes(z.read("xray.exe"))
    print("xray.exe положен в", OUT)


if __name__ == "__main__":
    main()
