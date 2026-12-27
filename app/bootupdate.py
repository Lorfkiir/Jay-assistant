"""Обновление при самом запуске, до окна и фоновых служб: если на GitHub есть версия новее, она ставится сразу, и Джей запускается уже новым.

Проверка ограничена по времени и никогда не мешает запуску: нет сети, GitHub медленный, архив не скачался — Джей просто стартует как есть,
а фоновая проверка попробует позже. Замену делает отдельный помощник (updater_apply.py): он дожидается выхода этого процесса,
заменяет программу и запускает Джея заново."""
import logging
import os
import threading
import time

log = logging.getLogger("bootupdate")

CHECK_BUDGET = 6.0           # секунд на «есть ли новая версия»
DOWNLOAD_BUDGET = 90.0       # секунд на скачивание архива
RECHECK = 15 * 60            # не чаще, чем раз в 15 минут, если скачанного обновления нет


def _within(seconds, fn):
    """fn() в отдельном потоке с лимитом по времени. Возвращает (успели, результат)."""
    box = {}
    thread = threading.Thread(target=lambda: box.setdefault("r", fn()), daemon=True)
    thread.start()
    thread.join(seconds)
    return not thread.is_alive(), box.get("r")


def run(argv, config=None, updater=None, now=time.time) -> bool:
    """True — замена запущена, процесс должен сразу завершиться."""
    try:
        if config is None:
            from core.config import Config

            config = Config()
        if not config.get("update.check", True) or not config.get("update.auto", True):
            return False
        if updater is None:
            from api import _version
            from core.net import Net
            from updater import Updater

            updater = Updater(Net(lambda: config.get("proxy", "")), config, _version())
        updater.timeout = 3.0
        updater.settle()                         # итог прошлой замены учитываем до решения, ставить ли снова
        if not updater.repo():
            return False
        last = float(config.get("update.boot_checked", 0) or 0)
        if now() - last < RECHECK and not list(updater.cache.glob("Jay-update-*.zip")):
            return False
        done, state = _within(CHECK_BUDGET, updater.check)
        if not done or not state:
            return False
        config.set("update.boot_checked", now())
        if state["status"] == "available":
            done, state = _within(DOWNLOAD_BUDGET, updater.download)
            if not done or not state:
                return False
        if state["status"] != "ready":
            return False
        version = state["version"]
        failed = config.get("update.failed", "") == version and int(config.get("update.fail_count", 0) or 0) >= 3
        if failed:
            return False
        log.info("при запуске найдена версия %s: ставлю", version)
        return bool(updater.install(os.getpid(), ["--tray"] if "--tray" in argv else []))
    except Exception:
        log.exception("обновление при запуске")
        return False
