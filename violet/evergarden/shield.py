"""Spam and raid detection as plain objects (no Discord): they only count, so they are fully unit-tested.

Memory stays bounded: per-user history is limited to a few seconds and the number of tracked users is capped.
"""
from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

_WS = re.compile(r"\s+")


def normalize(text: str) -> str:
    return _WS.sub(" ", (text or "").strip().lower())


@dataclass(frozen=True)
class Verdict:
    kind: str  # "flood" | "duplicate" | "mentions"
    reason: str


class SpamShield:
    def __init__(self, *, max_messages: int = 6, window: float = 8.0, duplicate_limit: int = 4, mass_mentions: int = 6,
                 max_users: int = 2000, clock: Callable[[], float] = time.monotonic) -> None:
        self.max_messages, self.window = max_messages, float(window)
        self.duplicate_limit, self.mass_mentions = duplicate_limit, mass_mentions
        self.max_users = max_users
        self._clock = clock
        self._seen: dict[int, deque[tuple[float, str]]] = {}
        self._quiet_until: dict[int, float] = {}

    def check(self, user_id: int, content: str, mention_count: int = 0, *, now: float | None = None) -> Verdict | None:
        """Call for every message of a non-staff member. Returns what rule it broke, or None."""
        now = self._clock() if now is None else now
        if self._quiet_until.get(user_id, 0.0) > now:
            return None  # already dealt with a moment ago: never punish every following message
        if mention_count >= self.mass_mentions:
            return self._punish(user_id, now, Verdict("mentions", f"Pinged {mention_count} people or roles in one message"))

        queue = self._seen.setdefault(user_id, deque())
        text = normalize(content)
        queue.append((now, text))
        while queue and now - queue[0][0] > self.window:
            queue.popleft()
        if len(queue) > self.max_messages:
            return self._punish(user_id, now, Verdict("flood", f"Sent {len(queue)} messages in {self.window:.0f} seconds"))
        if len(text) >= 6 and sum(1 for _, t in queue if t == text) >= self.duplicate_limit:
            return self._punish(user_id, now, Verdict("duplicate", f"Repeated the same message {self.duplicate_limit} times"))
        self._trim(now)
        return None

    def _punish(self, user_id: int, now: float, verdict: Verdict) -> Verdict:
        self._seen.pop(user_id, None)
        self._quiet_until[user_id] = now + self.window
        return verdict

    def _trim(self, now: float) -> None:
        if len(self._seen) <= self.max_users:
            return
        for uid in [u for u, q in self._seen.items() if not q or now - q[-1][0] > self.window]:
            del self._seen[uid]
        for uid in [u for u, t in self._quiet_until.items() if t <= now]:
            del self._quiet_until[uid]
        if len(self._seen) > self.max_users:  # still too many: forget the oldest half
            for uid in sorted(self._seen, key=lambda u: self._seen[u][-1][0])[: len(self._seen) // 2]:
                del self._seen[uid]


@dataclass(frozen=True)
class RaidAlert:
    joins: int
    new_accounts: int
    user_ids: tuple[int, ...]
    window: int


class JoinTracker:
    """A raid = many joins in a short time. Raises ONE alert, then stays in 'raid mode' for a while."""

    def __init__(self, *, limit: int = 6, window: float = 30.0, new_account_days: int = 7, mode_seconds: float = 600.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.limit, self.window = limit, float(window)
        self.new_account_days, self.mode_seconds = new_account_days, float(mode_seconds)
        self._clock = clock
        self._joins: deque[tuple[float, int, bool]] = deque()
        self._until = 0.0

    def in_raid_mode(self, *, now: float | None = None) -> bool:
        return (self._clock() if now is None else now) < self._until

    def record(self, user_id: int, account_age_days: float, *, now: float | None = None) -> RaidAlert | None:
        now = self._clock() if now is None else now
        self._joins.append((now, user_id, account_age_days < self.new_account_days))
        while self._joins and now - self._joins[0][0] > self.window:
            self._joins.popleft()
        if now < self._until or len(self._joins) < self.limit:
            return None
        self._until = now + self.mode_seconds
        recent = list(self._joins)
        return RaidAlert(len(recent), sum(1 for _, _, new in recent if new), tuple(uid for _, uid, _ in recent[-20:]), int(self.window))
