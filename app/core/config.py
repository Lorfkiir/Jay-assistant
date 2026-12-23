import copy
import logging
import threading

import yaml

from . import paths
from .util import read_json, write_json

log = logging.getLogger("config")


def _merge(base: dict, over: dict) -> dict:
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


class Config:
    """config.yaml (по умолчанию) + data/settings.json (то, что поменял пользователь)."""

    def __init__(self, yaml_path=None, settings_path=None):
        self.yaml_path = yaml_path or paths.APP_DIR / "config.yaml"
        self.settings_path = settings_path or paths.DATA / "settings.json"
        self._lock = threading.RLock()
        self.reload()

    def reload(self):
        try:
            base = yaml.safe_load(self.yaml_path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            log.exception("config.yaml не прочитан")
            base = {}
        with self._lock:
            self.overrides = read_json(self.settings_path, {})
            self.data = _merge(copy.deepcopy(base), self.overrides)

    def get(self, dotted: str, default=None):
        with self._lock:
            node = self.data
            for part in dotted.split("."):
                if not isinstance(node, dict) or part not in node:
                    return default
                node = node[part]
            return node

    def set(self, dotted: str, value):
        with self._lock:
            for target in (self.data, self.overrides):
                node = target
                parts = dotted.split(".")
                for part in parts[:-1]:
                    if not isinstance(node.get(part), dict):        # на пути лежит не словарь (правили руками): заменяем
                        node[part] = {}
                    node = node[part]
                node[parts[-1]] = value
            write_json(self.settings_path, self.overrides)
