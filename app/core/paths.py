import os
from pathlib import Path

APP_TITLE = "JΛY"          # так приложение называется на экране (A без перекладины)
APP_DIR = Path(__file__).resolve().parents[1]
HOME = Path(os.environ.get("JAY_HOME") or APP_DIR.parent)
DATA = HOME / "data"
LOGS = HOME / "logs"
CACHE = DATA / "cache"


def ensure() -> None:
    for p in (DATA, LOGS, CACHE):
        p.mkdir(parents=True, exist_ok=True)
