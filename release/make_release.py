"""Сборка файлов релиза: dist/Jay-update.zip (обновление), dist/stage (для установщика), dist/SHA256SUMS.txt.

  python release/make_release.py 6.14       собрать zip и папку stage; версия должна совпадать с app/VERSION
  python release/make_release.py --sums     после сборки Jay-Setup.exe: посчитать контрольные суммы
"""
import hashlib
import shutil
import sys
import zipfile
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")       # на Windows консоль сборщика не cp1252: русский текст не должен ронять сборку
    except Exception:
        pass

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
SKIP_DIRS = {"__pycache__", "tests", ".pytest_cache"}
SKIP_SUFFIX = {".pyc", ".pyo"}


def app_files():
    for path in sorted((ROOT / "app").rglob("*")):
        rel = path.relative_to(ROOT)
        if path.is_file() and not (set(rel.parts) & SKIP_DIRS) and path.suffix not in SKIP_SUFFIX:
            yield path, rel


def build(version):
    current = (ROOT / "app" / "VERSION").read_text(encoding="utf-8").strip()
    if current != version.lstrip("vV"):
        sys.exit(f"Версия в app/VERSION ({current}) не совпадает с {version}. Исправь VERSION и повтори.")
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir()
    with zipfile.ZipFile(DIST / "Jay-update.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for path, rel in app_files():
            z.write(path, rel.as_posix())
    stage = DIST / "stage"
    for path, rel in app_files():
        (stage / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, stage / rel)
    shutil.copytree(ROOT / "installer", stage / "installer")
    print("собрано:", DIST / "Jay-update.zip")


def sums():
    lines = []
    for name in ("Jay-Setup.exe", "Jay-update.zip"):
        file = DIST / name
        if file.exists():
            lines.append(f"{hashlib.sha256(file.read_bytes()).hexdigest()}  {name}")
    (DIST / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "--sums":
        sums()
    elif len(sys.argv) == 2:
        build(sys.argv[1])
    else:
        sys.exit(__doc__)
