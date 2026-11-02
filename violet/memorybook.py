"""The Memory Book: moments members saved with a ⭐ reaction. Pure logic (no Discord).

A saved moment keeps a short excerpt of the message, who wrote it, and a link back. It disappears when the original
message is deleted or when nobody has the star on it any more, and its author can always remove it.
"""
from __future__ import annotations

import secrets
import time
from dataclasses import asdict, dataclass, field
from typing import Callable

from .store import JsonStore
from .utils import neutralize_mentions, truncate

MAX_MOMENTS = 300
TEXT_MAX = 300


@dataclass
class Moment:
    id: str
    guild_id: int
    channel_id: int
    message_id: int
    author_id: int
    author_name: str
    text: str
    saved_by: list[int] = field(default_factory=list)
    at: float = 0.0

    @property
    def jump_url(self) -> str:
        return f"https://discord.com/channels/{self.guild_id}/{self.channel_id}/{self.message_id}"


class MemoryBookService:
    def __init__(self, *, store: JsonStore | None = None, clock: Callable[[], float] = time.time) -> None:
        self._store = store or JsonStore("memorybook.json", dict)
        self._clock = clock
        raw = self._store.read()
        self._moments: list[Moment] = []
        rows = raw.get("moments") if isinstance(raw, dict) else None
        for row in (rows if isinstance(rows, list) else []):
            try:
                self._moments.append(Moment(
                    str(row["id"]), int(row["guild_id"]), int(row["channel_id"]), int(row["message_id"]),
                    int(row["author_id"]), str(row.get("author_name", "")), str(row.get("text", "")),
                    [int(x) for x in row.get("saved_by", [])], float(row.get("at", 0)),
                ))
            except (KeyError, TypeError, ValueError, AttributeError):
                continue

    def _save(self) -> None:
        self._store.write({"moments": [asdict(m) for m in self._moments]})

    # ------------------------------------------------------------------ writing
    def save(self, *, guild_id: int, channel_id: int, message_id: int, author_id: int, author_name: str,
             text: str, has_media: bool, saver_id: int) -> tuple[str, Moment | None]:
        """Outcomes: saved (new moment) | already (someone else had saved it; this star joins them) | empty."""
        clean = truncate(neutralize_mentions(" ".join((text or "").split())), TEXT_MAX)
        if not clean:
            if not has_media:
                return "empty", None
            clean = "(a picture or file)"
        existing = self.by_message(message_id)
        if existing is not None:
            if saver_id not in existing.saved_by:
                existing.saved_by.append(saver_id)
                self._save()
            return "already", existing
        moment = Moment(secrets.token_hex(3), guild_id, channel_id, message_id, author_id,
                        truncate(neutralize_mentions(author_name), 40), clean, [saver_id], self._clock())
        self._moments.append(moment)
        if len(self._moments) > MAX_MOMENTS:
            self._moments = self._moments[-MAX_MOMENTS:]
        self._save()
        return "saved", moment

    def unsave(self, message_id: int, saver_id: int) -> str:
        """A ⭐ was taken away. Outcomes: removed (nobody holds the star now) | kept | missing."""
        moment = self.by_message(message_id)
        if moment is None:
            return "missing"
        if saver_id in moment.saved_by:
            moment.saved_by.remove(saver_id)
        if not moment.saved_by:
            self._moments.remove(moment)
            self._save()
            return "removed"
        self._save()
        return "kept"

    def remove_by_message(self, message_id: int) -> bool:
        """The original message was deleted: the memory goes with it."""
        moment = self.by_message(message_id)
        if moment is None:
            return False
        self._moments.remove(moment)
        self._save()
        return True

    def remove(self, moment_id: str, user_id: int, *, is_staff: bool = False) -> str:
        """Outcomes: removed | missing | denied. Allowed for whoever saved it, its author, or staff."""
        moment = self.get(moment_id)
        if moment is None:
            return "missing"
        if not (is_staff or user_id == moment.author_id or user_id in moment.saved_by):
            return "denied"
        self._moments.remove(moment)
        self._save()
        return "removed"

    # ------------------------------------------------------------------ reading
    def get(self, moment_id: str) -> Moment | None:
        wanted = (moment_id or "").strip().lower().lstrip("`").rstrip("`")
        return next((m for m in self._moments if m.id == wanted), None)

    def by_message(self, message_id: int) -> Moment | None:
        return next((m for m in self._moments if m.message_id == message_id), None)

    def recent(self, limit: int = 8, guild_id: int | None = None) -> list[Moment]:
        pool = [m for m in self._moments if guild_id is None or m.guild_id == guild_id]
        return list(reversed(pool))[:limit]

    def since(self, timestamp: float, guild_id: int | None = None) -> list[Moment]:
        return [m for m in self._moments if m.at >= timestamp and (guild_id is None or m.guild_id == guild_id)]

    def __len__(self) -> int:
        return len(self._moments)


def moment_field(moment: Moment, *, excerpt: int = 160) -> tuple[str, str]:
    """(name, value) for an embed field: who said it, a short excerpt, a link back and the id used to remove it."""
    name = truncate(moment.author_name or "Someone", 80)
    value = f"“{truncate(moment.text, excerpt)}”\n[Open the moment]({moment.jump_url}) · `{moment.id}`"
    return name, value
