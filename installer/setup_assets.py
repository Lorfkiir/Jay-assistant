"""Запускается установщиком: значок, звуковые сигналы, кэш коротких фраз, проверка модулей."""
import sys
from pathlib import Path

home = Path(sys.argv[1] if len(sys.argv) > 1 else r"C:\Jay")
sys.path.insert(0, str(home / "app"))

import importlib  # noqa: E402

for name in ("webrtcvad", "sounddevice", "edge_tts", "miniaudio", "httpx", "h2", "socks", "socksio",
             "webview", "pystray", "yaml", "numpy", "PIL", "comtypes", "pycaw"):
    importlib.import_module(name)
    print("модуль", name, "ok")

from core import paths  # noqa: E402
from core.config import Config  # noqa: E402
from system_win import icon_image  # noqa: E402
from voice import sounds  # noqa: E402
from voice.tts import Engine, CACHED_PHRASES  # noqa: E402

paths.ensure()
icon_image("DIALOG", 256).save(home / "jay.ico", sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
sounds.generate()
config = Config()

# локальный нейроголос Silero: библиотека torch и модель (~300 МБ) ставятся один раз. Сбой не фатален:
# пока говорит Edge, а Silero можно доустановить в настройках.
from voice import silero  # noqa: E402

proxy = ""
if config.get("proxy", ""):
    from core.net import normalize_proxy  # noqa: E402

    proxy = normalize_proxy(config.get("proxy", ""))
try:
    if silero.ready():
        print("голос Silero уже есть")
    else:
        silero.setup(lambda stage, pct: print(f"\rSilero, {stage}: {pct}%", end="", flush=True), proxy=proxy)
        print("\nголос Silero установлен")
except Exception as e:
    print("\nSilero не установлен:", e)
try:
    done = Engine(config).prepare_cache()
    print(f"фраз в кэше: {done} из {len(CACHED_PHRASES)}")
except Exception as e:
    print("кэш фраз не создан:", e)
