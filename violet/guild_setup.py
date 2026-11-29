"""Persistent per-guild setup overrides. Environment settings remain the defaults."""
from __future__ import annotations

from dataclasses import replace
from typing import Any
from pathlib import Path

from .config import ServerSettings
from .store import JsonStore


class GuildSetupStore:
    def __init__(self, *, directory: Path | None = None) -> None:
        self._store = JsonStore("guild_setup.json", dict, directory=directory)
        raw = self._store.read()
        self._data: dict[str, dict[str, Any]] = raw if isinstance(raw, dict) else {}

    def get(self, guild_id: int) -> dict[str, Any]:
        value = self._data.get(str(guild_id), {})
        return dict(value) if isinstance(value, dict) else {}

    def set(self, guild_id: int, **values: Any) -> None:
        current = self.get(guild_id)
        for key, value in values.items():
            if key not in ServerSettings.__dataclass_fields__:
                raise ValueError(f"Unsupported server setting: {key}")
            current[key] = value
        self._data[str(guild_id)] = current
        self._store.write(self._data)

    def settings(self, guild_id: int, defaults: ServerSettings) -> ServerSettings:
        values = self.get(guild_id)
        allowed = ServerSettings.__dataclass_fields__
        safe = {k: v for k, v in values.items() if k in allowed}
        return replace(defaults, **safe)
