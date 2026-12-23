import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler

from . import paths


def guard_streams() -> None:
    """В pythonw stdout/stderr равны None: любая печать иначе роняет процесс."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def setup() -> None:
    guard_streams()
    paths.ensure()
    handler = RotatingFileHandler(paths.LOGS / "jay.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    # httpx пишет в INFO полные URL; нам это не нужно
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    def hook(tp, value, tb):
        logging.getLogger("crash").critical("необработанная ошибка", exc_info=(tp, value, tb))

    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)
