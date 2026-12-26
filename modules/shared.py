from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

class SimpleSettings:
    def __init__(self, target: Path, defaults: dict | None=None):
        self._settings = deepcopy(defaults) or {}
        self.defaults = deepcopy(defaults or {})
        self.target: Path = target

    def save(self):
        self.target.parent.mkdir(parents=True, exist_ok=True)
        with self.target.open("w", encoding="utf-8") as f:
            yaml.safe_dump(self._settings, f, allow_unicode=True)

    def load(self):
        with self.target.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)

        if data is None:
            data = {}

        if not isinstance(data, dict):
            raise TypeError("Expected a dictionary.")

        self._settings = data

    def exists(self):
        return self.target.exists()

    def __getitem__(self, key):
        if key not in self._settings:
            return self.defaults[key]

        return self._settings[key]

    def get(self, key, fallback: Any = None):
        return self._settings.get(
            key, self.defaults.get(key, fallback)
        )

    def get_default(self, key):
        return self.defaults[key]

    def __setitem__(self, key, value):
        self._settings[key] = value

    def replace(self, config: dict):
        self._settings = config

    def copy(self) -> dict:
        return deepcopy(self._settings)

    def __contains__(self, key):
        return key in self._settings