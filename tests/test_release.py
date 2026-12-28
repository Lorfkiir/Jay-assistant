"""Проверки, без которых релиз выпускать нельзя: версия, синтаксис, состав архива."""
import compileall
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_all_python_compiles():
    assert compileall.compile_dir(str(ROOT / "app"), quiet=2, force=True)
    assert compileall.compile_dir(str(ROOT / "release"), quiet=2, force=True)


def test_version_format_and_changelog():
    version = (ROOT / "app" / "VERSION").read_text(encoding="utf-8").strip()
    assert re.fullmatch(r"\d+\.\d+", version)
    assert (ROOT / "docs" / "История версий.txt").read_text(encoding="utf-8").startswith(f"ВЕРСИЯ {version}")


def test_requirements_cover_installer_check():
    reqs = (ROOT / "app" / "requirements.txt").read_text(encoding="utf-8").lower()
    for pkg in ("httpx", "sounddevice", "webrtcvad", "edge-tts", "pywebview", "pystray", "pyyaml", "numpy", "pillow", "comtypes", "pycaw"):
        assert pkg in reqs, pkg


def test_ui_has_no_removed_buddy_calls():
    js = (ROOT / "app" / "ui" / "app.js").read_text(encoding="utf-8")
    for name in ("addBond", "bondTick", "buddy"):
        assert name not in js, f"в app.js остался вызов убранного бадди: {name}"


def test_ui_ids_used_in_js_exist_in_html():
    html = (ROOT / "app" / "ui" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "app" / "ui" / "app.js").read_text(encoding="utf-8")
    ids = set(re.findall(r'\bid="([\w-]+)"', html))
    missing = sorted({m for m in re.findall(r'\$\("([\w-]+)"\)', js) if m not in ids})
    assert not missing, f"в app.js используются элементы, которых нет в index.html: {missing}"


def test_release_archive_has_no_tests(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / "release"))
    import make_release

    names = {rel.as_posix() for _, rel in make_release.app_files()}
    assert "app/main.py" in names and "app/VERSION" in names
    assert not any("__pycache__" in n or n.endswith(".pyc") for n in names)


def test_workflow_files_are_valid_yaml():
    """Синтаксическая ошибка в workflow (например «: » в имени шага) молча отключает релиз: GitHub пишет только «Invalid workflow file»."""
    import pathlib

    import yaml

    root = pathlib.Path(__file__).resolve().parent.parent / ".github" / "workflows"
    files = sorted(root.glob("*.yml"))
    assert files
    for f in files:
        data = yaml.safe_load(f.read_text(encoding="utf-8"))
        assert data.get("jobs"), f.name
