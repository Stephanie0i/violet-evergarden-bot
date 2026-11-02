"""Game nights: a sign-up card with Join / Maybe / Leave, a waitlist, and a ping when it starts."""
from __future__ import annotations

import secrets
import time
from dataclasses import asdict, dataclass, field

from .store import JsonStore
from .utils import neutralize_mentions, truncate

CLOSE_AFTER_START = 6 * 3600  # card is closed 6h after the start time
CLOSE_AFTER_CREATE = 24 * 3600  # ...or 24h after creation when no start time was given
MAX_ACTIVE_PER_HOST = 3


@dataclass
class GameNight:
    id: str
    host_id: int
    host_name: str
    game: str
    when_text: str
    slots: int
    note: str
    channel_id: int
    created: float
    starts_at: float = 0.0
    message_id: int = 0
    players: list[int] = field(default_factory=list)
    maybe: list[int] = field(default_factory=list)
    waitlist: list[int] = field(default_factory=list)
    started: bool = False
    state: str = "open"  # open | cancelled | closed


class GameNightService:
    def __init__(self, *, store: JsonStore | None = None, clock=time.time) -> None:
        self._store = store or JsonStore("gamenights.json", dict)
        self._clock = clock
        raw = self._store.read()
        self._items: dict[str, GameNight] = {}
        self.hosted_log: list[float] = []
        if isinstance(raw, dict):
            for item in raw.get("items", []):
                try:
                    self._items[item["id"]] = GameNight(**item)
                except (TypeError, KeyError):
                    continue
            self.hosted_log = [float(t) for t in raw.get("hosted_log", []) if isinstance(t, (int, float))]

    def _save(self) -> None:
        self._store.write({"items": [asdict(g) for g in self._items.values()], "hosted_log": self.hosted_log[-500:]})

    # ------------------------------------------------------------------ lifecycle
    def active_for(self, host_id: int) -> int:
        return sum(1 for g in self._items.values() if g.host_id == host_id and g.state == "open")

    def create(self, *, host_id: int, host_name: str, game: str, when_text: str, slots: int, note: str, channel_id: int, starts_at: float = 0.0) -> GameNight | None:
        if self.active_for(host_id) >= MAX_ACTIVE_PER_HOST:
            return None
        night = GameNight(
            id=secrets.token_hex(3), host_id=host_id, host_name=host_name[:60], game=truncate(neutralize_mentions(game), 60),
            when_text=truncate(neutralize_mentions(when_text), 60), slots=max(2, min(slots, 25)),
            note=truncate(neutralize_mentions(note), 200), channel_id=channel_id, created=self._clock(), starts_at=starts_at,
            players=[host_id],
        )
        self._items[night.id] = night
        self.hosted_log.append(night.created)
        self._save()
        return night

    def get(self, night_id: str) -> GameNight | None:
        return self._items.get(night_id)

    def set_message(self, night_id: str, message_id: int) -> None:
        if night_id in self._items:
            self._items[night_id].message_id = message_id
            self._save()

    # ------------------------------------------------------------------ responses
    def join(self, night_id: str, user_id: int) -> str:
        """'joined' | 'waitlisted' | 'already' | 'closed' | 'missing'"""
        g = self._items.get(night_id)
        if g is None:
            return "missing"
        if g.state != "open":
            return "closed"
        if user_id in g.maybe:
            g.maybe.remove(user_id)
        if user_id in g.players:
            return "already"
        if user_id in g.waitlist:
            return "waitlisted"
        if len(g.players) < g.slots:
            g.players.append(user_id)
            result = "joined"
        else:
            g.waitlist.append(user_id)
            result = "waitlisted"
        self._save()
        return result

    def mark_maybe(self, night_id: str, user_id: int) -> str:
        g = self._items.get(night_id)
        if g is None:
            return "missing"
        if g.state != "open":
            return "closed"
        self._remove(g, user_id)
        g.maybe.append(user_id)
        self._promote(g)
        self._save()
        return "maybe"

    def leave(self, night_id: str, user_id: int) -> tuple[str, int | None]:
        """Returns (status, promoted_user_id)."""
        g = self._items.get(night_id)
        if g is None:
            return "missing", None
        if g.state != "open":
            return "closed", None
        was_player = user_id in g.players
        self._remove(g, user_id)
        promoted = self._promote(g) if was_player else None
        self._save()
        return "left", promoted

    @staticmethod
    def _remove(g: GameNight, user_id: int) -> None:
        for bucket in (g.players, g.maybe, g.waitlist):
            if user_id in bucket:
                bucket.remove(user_id)

    @staticmethod
    def _promote(g: GameNight) -> int | None:
        if g.waitlist and len(g.players) < g.slots:
            uid = g.waitlist.pop(0)
            g.players.append(uid)
            return uid
        return None

    def cancel(self, night_id: str) -> GameNight | None:
        g = self._items.get(night_id)
        if g is None or g.state != "open":
            return None
        g.state = "cancelled"
        self._save()
        return g

    # ------------------------------------------------------------------ scheduler
    def tick(self) -> tuple[list[GameNight], list[GameNight]]:
        """Returns (nights that should start now, nights that should now be closed)."""
        now = self._clock()
        to_start, to_close = [], []
        for g in self._items.values():
            if g.state != "open":
                continue
            if g.starts_at and not g.started and now >= g.starts_at:
                g.started = True
                to_start.append(g)
            end = (g.starts_at + CLOSE_AFTER_START) if g.starts_at else (g.created + CLOSE_AFTER_CREATE)
            if now >= end:
                g.state = "closed"
                to_close.append(g)
        if to_start or to_close:
            self._save()
        self._forget_old()
        return to_start, to_close

    def _forget_old(self) -> None:
        cutoff = self._clock() - 3 * 86400
        old = [i for i, g in self._items.items() if g.state != "open" and g.created < cutoff]
        for i in old:
            self._items.pop(i, None)
        if old:
            self._save()

    def hosted_since(self, timestamp: float) -> int:
        return sum(1 for t in self.hosted_log if t >= timestamp)
