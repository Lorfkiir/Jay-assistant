import io
import json
import zipfile

import pytest

from core.config import Config
from core.memory import Memory
from core.util import CancelToken, read_json, write_json
from fastpath import FastPath
from updater import Updater, parse_version
from voice.normalize import speakable
from voice.wake import Wake


# ---------- обращение «Джей»
@pytest.mark.parametrize("text,called,rest", [
    ("Джей, открой стим", True, "Открой стим"),
    ("эй джей громкость 40", True, "Громкость 40"),
    ("Джей Джей включи музыку", True, "Включи музыку"),
    ("который час, Джей", True, "Который час"),
    ("я говорил с Джей", False, "я говорил с Джей"),
    ("дай мне воды", False, "дай мне воды"),
    ("джаз включи", False, "джаз включи"),
    ("", False, ""),
])
def test_wake(text, called, rest):
    assert Wake().parse(text) == (called, rest)


# ---------- быстрые команды
class FakeCatalog:
    def __init__(self, names):
        self.items = [{"name": n, "run": n, "source": "test"} for n in names]

    def all(self):
        return self.items


@pytest.fixture
def fast(tmp_path):
    return FastPath(FakeCatalog(["Google Chrome", "Steam", "Grand Theft Auto V", "Discord", "Telegram Desktop"]), None,
                    learned_path=tmp_path / "aliases.json")


@pytest.mark.parametrize("text,tool,args", [
    ("громкость 40", "set_volume", {"level": 40}),
    ("громкость сорок пять", "set_volume", {"level": 45}),
    ("поставь громкость на 70 процентов", "set_volume", {"level": 70}),
    ("тише", "set_volume", {"change": -10}),
    ("громче на 20", "set_volume", {"change": 20}),
    ("выключи звук", "mute", {"enable": True}),
    ("включи звук", "mute", {"enable": False}),
    ("следующий трек", "media_key", {"action": "next"}),
    ("открой хром", "open_app", {"name": "Google Chrome"}),
    ("запусти гта 5", "open_app", {"name": "Grand Theft Auto V"}),
])
def test_fast_hits(fast, text, tool, args):
    hit = fast.match(text)
    assert hit is not None and hit.tool == tool and hit.args == args


@pytest.mark.parametrize("text", ["громкость 150", "включи свет", "открой", "включи", "расскажи анекдот"])
def test_fast_ignores_unclear(fast, text):
    assert fast.match(text) is None            # сомнение: решает нейросеть


# ---------- озвучка чисел
@pytest.mark.parametrize("text,expected", [
    ("Сейчас 14:05", "Сейчас четырнадцать ноль пять"),
    ("12.05.2026 в 9:00", "двенадцатое мая две тысячи двадцать шестого года в девять часов"),
    ("100 км/ч", "сто километров в час"),
])
def test_speakable(text, expected):
    assert speakable(text) == expected


# ---------- настройки и память
def test_config_override_and_nested_set(tmp_path):
    yaml_path = tmp_path / "config.yaml"
    yaml_path.write_text("provider: gemini\nvoice:\n  hotkey: ctrl+alt+j\n", encoding="utf-8")
    settings = tmp_path / "settings.json"
    cfg = Config(yaml_path, settings)
    assert cfg.get("voice.hotkey") == "ctrl+alt+j" and cfg.get("nope.deep", 5) == 5
    cfg.set("voice.hotkey", "ctrl+shift+j")
    cfg.set("window", {})
    assert Config(yaml_path, settings).get("voice.hotkey") == "ctrl+shift+j"


def test_config_survives_broken_files(tmp_path):
    (tmp_path / "config.yaml").write_text(": : :\n\t- [", encoding="utf-8")
    (tmp_path / "settings.json").write_text("{обрезано", encoding="utf-8")
    assert Config(tmp_path / "config.yaml", tmp_path / "settings.json").get("provider", "gemini") == "gemini"


def test_read_json_wrong_shape(tmp_path):
    p = tmp_path / "x.json"
    p.write_text("[1, 2]", encoding="utf-8")
    assert read_json(p, {}) == {}
    write_json(p, {"a": "б"})
    assert json.loads(p.read_text(encoding="utf-8")) == {"a": "б"}


def test_memory_facts_roundtrip(tmp_path):
    path = tmp_path / "memory.json"
    m = Memory(path)
    assert m.add_fact("  Меня зовут   Алекс ") and not m.add_fact("меня зовут алекс")
    fact = m.facts()[0]
    assert fact["text"] == "Меня зовут Алекс"
    assert m.edit_fact(fact["id"], "Я Алекс") and Memory(path).facts()[0]["text"] == "Я Алекс"
    assert m.remove_fact(fact["id"]) and not Memory(path).facts()


def test_memory_tolerates_garbage(tmp_path):
    path = tmp_path / "memory.json"
    path.write_text(json.dumps({"facts": "строка", "launches": [], "prefs": {"a": [1]}}), encoding="utf-8")
    m = Memory(path)
    assert m.facts() == [] and m.prefs() == {}


def test_cancel_token_runs_late_callbacks_once():
    token, calls = CancelToken(), []
    token.on_cancel(lambda: calls.append(1))
    token.cancel()
    token.cancel()
    token.on_cancel(lambda: calls.append(2))      # уже отменено: вызывается сразу
    assert calls == [1, 2]


# ---------- обновления
def make_zip(version, extra=()):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("app/main.py", "print(1)")
        z.writestr("app/VERSION", version)
        for name in extra:
            z.writestr(name, "x")
    return buf.getvalue()


def test_parse_version():
    assert parse_version("v6.17") > parse_version("6.16") > parse_version("6.9")
    assert parse_version("") == ()


@pytest.mark.parametrize("extra", [("../evil.txt",), ("/abs.txt",), ("other/file.txt",), ("app/../../x",)])
def test_update_zip_rejects_bad_paths(extra):
    with pytest.raises(ValueError):
        Updater._verify_zip(make_zip("6.17", extra), "6.17")


def test_update_zip_checks_version_and_accepts_good():
    Updater._verify_zip(make_zip("6.17"), "6.17")
    with pytest.raises(ValueError):
        Updater._verify_zip(make_zip("6.16"), "6.17")


class FakeNet:
    def __init__(self, files):
        self.files = files

    def get_bytes(self, service, url, **kw):
        return self.files[url]


def test_update_download_checks_sha256(tmp_path):
    import hashlib

    blob = make_zip("6.17")
    release = {"tag_name": "v6.17", "assets": [
        {"name": "Jay-update.zip", "browser_download_url": "zip"}, {"name": "SHA256SUMS.txt", "browser_download_url": "sums"}]}
    good = f"{hashlib.sha256(blob).hexdigest()}  Jay-update.zip\n".encode()
    cfg = Config(tmp_path / "c.yaml", tmp_path / "s.json")
    cfg.set("update.repo", "owner/repo")
    net = FakeNet({"https://api.github.com/repos/owner/repo/releases/latest": json.dumps(release).encode(), "zip": blob, "sums": good})
    up = Updater(net, cfg, "6.16", home=tmp_path, cache=tmp_path / "cache", launch=lambda args: None)
    assert up.check()["status"] == "available"
    assert up.download()["status"] == "ready"
    assert up.install(1234)
    net.files["sums"] = ("0" * 64 + "  Jay-update.zip\n").encode()
    up2 = Updater(net, cfg, "6.16", home=tmp_path, cache=tmp_path / "cache2", launch=lambda args: None)
    up2.check()
    assert up2.download()["status"] == "error" and not up2.install(1)


def test_update_not_offered_for_same_version(tmp_path):
    cfg = Config(tmp_path / "c.yaml", tmp_path / "s.json")
    cfg.set("update.repo", "owner/repo")
    net = FakeNet({"https://api.github.com/repos/owner/repo/releases/latest": json.dumps({"tag_name": "v6.16", "assets": []}).encode()})
    assert Updater(net, cfg, "6.16", home=tmp_path, cache=tmp_path).check()["status"] == "uptodate"


# ---------- микрофон: уступать другим программам
def test_micuse_ignores_own_and_stopped():
    from voice.micuse import active_entries, pretty

    entries = [("C:#Jay#python#pythonw.exe", 5, 0), ("C:#Program Files#Discord#Discord.exe", 7, 0),
               ("C:#Program Files#OBS#obs64.exe", 5, 9), ("Never.Used_abc", 0, 0)]
    busy = active_entries(entries, own=["C:\\Jay"])
    assert busy == ["C:#Program Files#Discord#Discord.exe"] and pretty(busy[0]) == "Discord.exe"


class FakeStream:
    active = True

    def __init__(self, callback, log):
        self.callback, self.log = callback, log
        log.append("open")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.log.append("close")


def test_microphone_yields_and_returns(monkeypatch):
    import sys
    import threading
    import time
    import types

    from voice import mic as micmod

    log, frames = [], []
    fake = types.ModuleType("sounddevice")
    fake.query_devices = lambda: []
    fake.RawInputStream = lambda **kw: FakeStream(kw["callback"], log)
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    other = {"name": ""}
    m = micmod.Microphone(lambda: "", frames.append, lambda ok, text: log.append(text), busy_by_other=lambda: other["name"])
    stop = threading.Event()
    t = threading.Thread(target=m.run, args=(stop,), daemon=True)
    t.start()
    time.sleep(0.4)
    assert "open" in log and "close" not in log
    other["name"] = "Zoom.exe"
    deadline = time.time() + 8
    # нужен хотя бы один кадр, чтобы цикл проверил занятость: берём callback открытого потока
    while "close" not in log and time.time() < deadline:
        stream_cb = None
        for obj in __import__("gc").get_objects():
            if isinstance(obj, FakeStream):
                stream_cb = obj.callback
        if stream_cb:
            stream_cb(b"\0" * 960, 480, None, None)
        time.sleep(0.2)
    assert "close" in log, "микрофон не освободился, когда им занялась другая программа"
    opens = log.count("open")
    m.force()                                        # человек нажал кнопку: слушаем несмотря на занятость
    time.sleep(0.8)
    assert log.count("open") == opens + 1
    stop.set()
    m._wake.set()
