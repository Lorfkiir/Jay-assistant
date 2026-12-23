"""Запускается установщиком: значок, звуковые сигналы, кэш коротких фраз, проверка модулей."""
import sys
from pathlib import Path

home = Path(sys.argv[1] if len(sys.argv) > 1 else r"C:\Jay")
sys.path.insert(0, str(home / "app"))

import importlib  # noqa: E402

for name in ("webrtcvad", "sounddevice", "piper", "httpx", "h2", "socks", "socksio",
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

# нейронный голос: скачивается один раз, при обновлении остаётся на месте. Сбой здесь не фатален:
# Голос Руслан можно докачать в настройках.
from voice import piper  # noqa: E402

proxy = ""
if config.get("proxy", ""):
    from core.net import normalize_proxy  # noqa: E402

    proxy = normalize_proxy(config.get("proxy", ""))
for voice_id in (piper.VOICE,):
    if voice_id in piper.installed():
        print("голос", voice_id, "уже есть")
        continue
    try:
        piper.download(voice_id, proxy=proxy,
                       progress=lambda d, t: print(f"\rголос {voice_id}: {d * 100 // t if t else 0}%", end="", flush=True))
        print("\nголос", voice_id, "скачан")
    except Exception as e:
        print("\nголос не скачан:", e)
try:
    done = Engine(config).prepare_cache()
    print(f"фраз в кэше: {done} из {len(CACHED_PHRASES)}")
except Exception as e:
    print("кэш фраз не создан:", e)
