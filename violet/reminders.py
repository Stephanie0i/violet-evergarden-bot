"""Reminders, presented as letters to your future self. Persisted so they survive restarts."""
from __future__ import annotations

import secrets
import time
from dataclasses import asdict, dataclass

from .store import JsonStore
from .utils import neutralize_mentions, truncate

MIN_SECONDS = 10
MAX_SECONDS = 30 * 86400
MAX_PER_USER = 10


@dataclass
class Reminder:
    id: str
    user_id: int
    channel_id: int
    text: str
    due: float
    created: float


class ReminderService:
    def __init__(self, *, store: JsonStore | None = None, clock=time.time) -> None:
        self._store = store or JsonStore("reminders.json", list)
        self._clock = clock
        raw = self._store.read()
        self._items: list[Reminder] = []
        for item in raw if isinstance(raw, list) else []:
            try:
                self._items.append(Reminder(**item))
            except TypeError:
                continue

    def _save(self) -> None:
        self._store.write([asdict(r) for r in self._items])

    def add(self, *, user_id: int, channel_id: int, text: str, seconds: int) -> Reminder | None:
        """None if the user already has too many waiting. Seconds are clamped to a sensible range."""
        if sum(1 for r in self._items if r.user_id == user_id) >= MAX_PER_USER:
            return None
        seconds = max(MIN_SECONDS, min(int(seconds), MAX_SECONDS))
        now = self._clock()
        reminder = Reminder(secrets.token_hex(3), user_id, channel_id, truncate(neutralize_mentions(text.strip()), 300), now + seconds, now)
        self._items.append(reminder)
        self._save()
        return reminder

    def list_for(self, user_id: int) -> list[Reminder]:
        return sorted((r for r in self._items if r.user_id == user_id), key=lambda r: r.due)

    def cancel(self, user_id: int, reminder_id: str) -> bool:
        before = len(self._items)
        self._items = [r for r in self._items if not (r.id == reminder_id and r.user_id == user_id)]
        changed = len(self._items) != before
        if changed:
            self._save()
        return changed

    def due(self) -> list[Reminder]:
        now = self._clock()
        return [r for r in self._items if r.due <= now]

    def complete(self, reminder_id: str) -> None:
        self._items = [r for r in self._items if r.id != reminder_id]
        self._save()

    @staticmethod
    def when_phrase(reminder: Reminder) -> str:
        return f"<t:{int(reminder.due)}:R>"
