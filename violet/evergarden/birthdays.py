"""Birthdays: members opt in with a day and a month (never a year). Pure date logic plus a tiny JSON store."""
from __future__ import annotations

import calendar
from datetime import date

from ..store import JsonStore


def valid_day_month(day: int, month: int) -> bool:
    return 1 <= month <= 12 and 1 <= day <= calendar.monthrange(2000, month)[1]  # 2000 is a leap year: 29 Feb is allowed


def celebration_date(day: int, month: int, year: int) -> date:
    """Where the birthday falls in `year`. 29 February is celebrated on 28 February in years that have no 29th."""
    if (day, month) == (29, 2) and not calendar.isleap(year):
        return date(year, 2, 28)
    return date(year, month, day)


def next_celebration(day: int, month: int, today: date) -> date:
    this_year = celebration_date(day, month, today.year)
    return this_year if this_year >= today else celebration_date(day, month, today.year + 1)


class BirthdayStore:
    """data/birthdays.json — {"people": {userId: {"d": day, "m": month}}, "last": "YYYY-MM-DD"}."""

    def __init__(self, store: JsonStore | None = None) -> None:
        self._store = store or JsonStore("birthdays.json", dict)
        raw = self._store.read()
        raw = raw if isinstance(raw, dict) else {}
        people = raw.get("people") if isinstance(raw.get("people"), dict) else {}
        self._people: dict[str, dict[str, int]] = {
            k: v for k, v in people.items() if isinstance(v, dict) and valid_day_month(int(v.get("d", 0) or 0), int(v.get("m", 0) or 0))
        }
        self._last = str(raw.get("last") or "")

    def _save(self) -> None:
        self._store.write({"people": self._people, "last": self._last})

    def set(self, user_id: int, day: int, month: int) -> bool:
        if not valid_day_month(day, month):
            return False
        self._people[str(user_id)] = {"d": day, "m": month}
        self._save()
        return True

    def remove(self, user_id: int) -> bool:
        removed = self._people.pop(str(user_id), None) is not None
        if removed:
            self._save()
        return removed

    def get(self, user_id: int) -> tuple[int, int] | None:
        p = self._people.get(str(user_id))
        return (p["d"], p["m"]) if p else None

    def __len__(self) -> int:
        return len(self._people)

    def due_on(self, today: date) -> list[int]:
        return sorted(int(uid) for uid, p in self._people.items() if celebration_date(p["d"], p["m"], today.year) == today)

    def upcoming(self, today: date, limit: int = 10) -> list[tuple[date, int]]:
        rows = [(next_celebration(p["d"], p["m"], today), int(uid)) for uid, p in self._people.items()]
        return sorted(rows)[:limit]

    @property
    def last_posted(self) -> str:
        return self._last

    def mark_posted(self, today: date) -> None:
        self._last = today.isoformat()
        self._save()
