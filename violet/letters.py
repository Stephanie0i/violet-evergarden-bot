"""Violet's letters: ghostwritten, sealed in envelopes, delivered, kept in a letterbox.

This module is the data and the rules (no Discord objects), so it is simple to test.
"""
from __future__ import annotations

import secrets
import time
from dataclasses import asdict, dataclass, field

from .store import JsonStore
from .theme import Palette

MAX_KEPT_PER_USER = 50

# key -> (label, emoji, color, phrase used on the envelope)
OCCASIONS: dict[str, tuple[str, str, int, str]] = {
    "thanks": ("Thank you", "🌸", Palette.MINT, "a letter of thanks"),
    "apology": ("Apology", "🕊️", Palette.SKY, "a letter of apology"),
    "encouragement": ("Encouragement", "🌟", Palette.GOLD, "a letter of encouragement"),
    "congrats": ("Congratulations", "🎉", Palette.ROSE, "a letter of congratulations"),
    "invite": ("Invitation to play", "🎮", Palette.INDIGO, "an invitation"),
    "friendship": ("Friendship", "💜", Palette.LILAC, "a letter from a friend"),
    "birthday": ("Birthday", "🎂", Palette.ROSE, "a birthday letter"),
    "luck": ("Good luck", "🍀", Palette.MINT, "a letter of good wishes"),
    "farewell": ("Farewell", "🌙", Palette.SLATE, "a farewell letter"),
    "reply": ("Reply", "↩️", Palette.LILAC, "a reply"),
}
TONES: dict[str, tuple[str, str]] = {
    "heartfelt": ("Heartfelt", "warm, sincere and gentle"),
    "playful": ("Playful", "light, friendly and a little humorous, never mocking"),
    "formal": ("Formal", "polite, dignified and respectful"),
    "poetic": ("Poetic", "gently poetic with one or two lovely images, yet still natural"),
    "short": ("Short & sweet", "brief, direct and sweet"),
}


def occasion_info(key: str) -> tuple[str, str, int, str]:
    return OCCASIONS.get(key, OCCASIONS["friendship"])


@dataclass
class Letter:
    id: str
    no: int
    from_id: int
    from_name: str
    to_id: int
    to_name: str
    text: str
    sign_off: str
    occasion: str
    tone: str
    anonymous: bool
    created: float
    guild_id: int = 0
    channel_id: int = 0
    message_id: int = 0
    via: str = "box"  # channel | dm | box
    opened_at: float = 0.0
    kept: bool = False
    reply_to: str = ""

    @property
    def number(self) -> str:
        return f"№ {self.no:04d}" if self.no else "№ ——"

    @property
    def sender_label(self) -> str:
        return "An anonymous friend" if self.anonymous else self.from_name


@dataclass
class Store:
    counter: int = 0
    letters: dict[str, dict] = field(default_factory=dict)
    sends: dict[str, list[float]] = field(default_factory=dict)  # user id -> timestamps (rate limit)
    delivered_log: list[float] = field(default_factory=list)  # for weekly statistics


class LetterService:
    def __init__(self, *, store: JsonStore | None = None, clock=time.time) -> None:
        self._store = store or JsonStore("letters.json", dict)
        self._clock = clock
        raw = self._store.read()
        self._data = Store()
        if isinstance(raw, dict):
            self._data.counter = int(raw.get("counter", 0))
            self._data.letters = raw.get("letters", {}) if isinstance(raw.get("letters"), dict) else {}
            self._data.sends = raw.get("sends", {}) if isinstance(raw.get("sends"), dict) else {}
            self._data.delivered_log = raw.get("delivered_log", []) if isinstance(raw.get("delivered_log"), list) else []

    def _save(self) -> None:
        self._store.write(asdict(self._data))

    # ------------------------------------------------------------------ rate limit
    def sent_today(self, user_id: int) -> int:
        cutoff = self._clock() - 86400
        stamps = [t for t in self._data.sends.get(str(user_id), []) if t > cutoff]
        self._data.sends[str(user_id)] = stamps
        return len(stamps)

    # ------------------------------------------------------------------ create / read
    def create(
        self, *, from_id: int, from_name: str, to_id: int, to_name: str, text: str, sign_off: str,
        occasion: str, tone: str, anonymous: bool, guild_id: int = 0, reply_to: str = "",
    ) -> Letter:
        self._data.counter += 1
        now = self._clock()
        letter = Letter(
            id=secrets.token_hex(3), no=self._data.counter, from_id=from_id, from_name=from_name[:60], to_id=to_id,
            to_name=to_name[:60], text=text, sign_off=sign_off[:60], occasion=occasion, tone=tone, anonymous=anonymous,
            created=now, guild_id=guild_id, reply_to=reply_to,
        )
        self._data.letters[letter.id] = asdict(letter)
        self._data.sends.setdefault(str(from_id), []).append(now)
        self._data.delivered_log.append(now)
        self._data.delivered_log = self._data.delivered_log[-3000:]
        self._save()
        return letter

    def get(self, letter_id: str) -> Letter | None:
        raw = self._data.letters.get(letter_id)
        return Letter(**raw) if raw else None

    def _update(self, letter_id: str, **changes) -> Letter | None:
        raw = self._data.letters.get(letter_id)
        if not raw:
            return None
        raw.update(changes)
        self._save()
        return Letter(**raw)

    def set_delivery(self, letter_id: str, *, via: str, channel_id: int = 0, message_id: int = 0) -> Letter | None:
        return self._update(letter_id, via=via, channel_id=channel_id, message_id=message_id)

    def mark_opened(self, letter_id: str) -> tuple[Letter | None, bool]:
        """Returns (letter, first_time)."""
        letter = self.get(letter_id)
        if letter is None:
            return None, False
        if letter.opened_at:
            return letter, False
        return self._update(letter_id, opened_at=self._clock()), True

    def keep(self, letter_id: str, user_id: int) -> str:
        """'ok' | 'full' | 'missing'."""
        letter = self.get(letter_id)
        if letter is None:
            return "missing"
        if letter.kept:
            return "ok"
        if sum(1 for raw in self._data.letters.values() if raw["to_id"] == user_id and raw["kept"]) >= MAX_KEPT_PER_USER:
            return "full"
        self._update(letter_id, kept=True)
        return "ok"

    def burn(self, letter_id: str) -> Letter | None:
        raw = self._data.letters.pop(letter_id, None)
        if raw is None:
            return None
        self._save()
        return Letter(**raw)

    # ------------------------------------------------------------------ lists
    def inbox(self, user_id: int) -> list[Letter]:
        items = [Letter(**r) for r in self._data.letters.values() if r["to_id"] == user_id]
        return sorted(items, key=lambda l: l.created, reverse=True)

    def sent(self, user_id: int) -> list[Letter]:
        items = [Letter(**r) for r in self._data.letters.values() if r["from_id"] == user_id]
        return sorted(items, key=lambda l: l.created, reverse=True)

    def unopened_count(self, user_id: int) -> int:
        return sum(1 for r in self._data.letters.values() if r["to_id"] == user_id and not r["opened_at"])

    # ------------------------------------------------------------------ housekeeping & stats
    def purge_expired(self, retention_days: int) -> list[Letter]:
        """Delete letters nobody kept after `retention_days`. Privacy by default: letters do not pile up forever."""
        cutoff = self._clock() - retention_days * 86400
        gone = [Letter(**r) for r in self._data.letters.values() if not r["kept"] and r["created"] < cutoff]
        for letter in gone:
            self._data.letters.pop(letter.id, None)
        stale = self._clock() - 40 * 86400
        self._data.delivered_log = [t for t in self._data.delivered_log if t > stale]
        self._save()
        return gone

    def delivered_since(self, timestamp: float) -> int:
        return sum(1 for t in self._data.delivered_log if t >= timestamp)

    @property
    def total_written(self) -> int:
        return self._data.counter
