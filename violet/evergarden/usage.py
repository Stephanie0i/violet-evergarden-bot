"""Which commands are actually used? Counters per command and per day, so removals can be decided with numbers."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Iterable

from ..store import JsonStore

KEEP_DAYS = 60


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


class UsageStats:
    """data/usage.json — {name: {"total": n, "last": ts, "days": {"YYYY-MM-DD": n}}}. Names are counted, never people."""

    def __init__(self, store: JsonStore | None = None) -> None:
        self._store = store or JsonStore("usage.json", dict)
        raw = self._store.read()
        self._db: dict[str, dict] = raw if isinstance(raw, dict) else {}

    def record(self, name: str, *, now: float | None = None) -> None:
        now = time.time() if now is None else now
        entry = self._db.setdefault(name, {"total": 0, "last": 0, "days": {}})
        entry["total"] += 1
        entry["last"] = now
        day = _day(now)
        entry["days"][day] = entry["days"].get(day, 0) + 1
        if len(entry["days"]) > KEEP_DAYS:  # keep the file small
            for old in sorted(entry["days"])[: len(entry["days"]) - KEEP_DAYS]:
                del entry["days"][old]
        self._store.write(self._db)

    def count(self, name: str, days: int, *, now: float | None = None) -> int:
        now = time.time() if now is None else now
        cutoff = _day(now - days * 86400)
        return sum(n for d, n in self._db.get(name, {}).get("days", {}).items() if d > cutoff)

    def top(self, days: int, limit: int = 10, *, now: float | None = None) -> list[tuple[str, int]]:
        rows = [(name, self.count(name, days, now=now)) for name in self._db]
        return sorted((r for r in rows if r[1] > 0), key=lambda r: (-r[1], r[0]))[:limit]

    def quiet(self, known: Iterable[str], days: int, *, now: float | None = None) -> list[str]:
        """Known commands that were not used at all in the last `days` days."""
        return sorted(name for name in known if self.count(name, days, now=now) == 0)

    def total(self, name: str) -> int:
        return int(self._db.get(name, {}).get("total", 0))
