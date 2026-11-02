"""Settings that staff can change at any time with /violet (saved to disk, no redeploy needed)."""
from __future__ import annotations

from typing import Any

from .config import Settings
from .store import JsonStore

STYLES = ("auto", "plain", "cards")


class RuntimeSettings:
    def __init__(self, settings: Settings, *, store: JsonStore | None = None) -> None:
        self._store = store or JsonStore("settings.json", dict)
        saved = self._store.read()
        self._data: dict[str, Any] = saved if isinstance(saved, dict) else {}
        self._defaults: dict[str, Any] = {
            "chat_channels": sorted(settings.allowed_channel_ids),
            "name_detection": True,
            "followups": settings.followup_seconds > 0,
            "reply_style": "auto",
            "vision": True,
            "lookups": True,
            "memory_book": True,
            "digest_channel_id": 0,
            "digest_weekday": 6,  # Sunday
            "digest_hour": 18,  # UTC
            "last_digest_week": "",
        }

    def get(self, key: str) -> Any:
        return self._data.get(key, self._defaults[key])

    def set(self, key: str, value: Any) -> None:
        if key not in self._defaults:
            raise KeyError(key)
        self._data[key] = value
        self._store.write(self._data)

    def toggle(self, key: str) -> bool:
        value = not bool(self.get(key))
        self.set(key, value)
        return value

    # ------------------------------------------------------------------ typed accessors
    @property
    def chat_channels(self) -> frozenset[int]:
        return frozenset(int(c) for c in self.get("chat_channels"))

    @property
    def reply_style(self) -> str:
        style = self.get("reply_style")
        return style if style in STYLES else "auto"

    def channel_allowed(self, channel_id: int) -> bool:
        channels = self.chat_channels
        return not channels or channel_id in channels
