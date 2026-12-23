"""Закрытые данные сборки не лежат в репозитории и необязательны для работы."""
import base64
import json
import zlib
from pathlib import Path

from core import private, sources

ROOT = Path(__file__).resolve().parents[1]


def test_load_missing_or_broken(tmp_path):
    assert private.load(tmp_path / "no.dat") == {}
    (tmp_path / "bad.dat").write_text("не base64!!", encoding="utf-8")
    assert private.load(tmp_path / "bad.dat") == {}


def test_load_roundtrip(tmp_path):
    blob = base64.b64encode(zlib.compress(json.dumps({"blocked": ["x"]}).encode()))
    (tmp_path / "p.dat").write_bytes(blob)
    assert private.load(tmp_path / "p.dat") == {"blocked": ["x"]}


def test_news_has_defaults_without_private_file():
    from tools import news
    assert set(news.CATEGORIES) >= {"world", "tech", "science", "business", "sport", "games", "culture", "health", "top"}
    assert all(news.FEEDS[c] for c in news.CATEGORIES)
    assert sources.blocked("https://example.com") is False


def test_repo_does_not_contain_private_lists():
    """Названия закрытых источников не должны появляться в файлах репозитория (кроме открытого набора по умолчанию)."""
    needles = ["ny" + "times", "me" + "duza", "aljaz" + "eera", "tech" + "crunch", "arstech" + "nica"]
    for path in list((ROOT / "app").rglob("*.py")) + list((ROOT / "docs").glob("*")) + [ROOT / "README.md", ROOT / "app" / "config.yaml"]:
        if path.suffix in (".png", ".pyc"):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        for needle in needles:
            assert needle not in text, (path.name, needle)
    assert "private.dat" in (ROOT / ".gitignore").read_text(encoding="utf-8")
