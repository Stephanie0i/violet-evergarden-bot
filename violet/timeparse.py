"""Parse human durations such as '10m', '2h30m', 'in 45 minutes', 'an hour', '3 days'."""
from __future__ import annotations

import re

_UNITS = {
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
    "d": 86400, "day": 86400, "days": 86400,
    "w": 604800, "wk": 604800, "week": 604800, "weeks": 604800,
}
_NUM = re.compile(r"(?P<n>\d+(?:\.\d+)?|an?|one|half(?:\s+an?)?)\s*(?P<u>[a-z]+)", re.IGNORECASE)
_WORD_NUMS = {"a": 1, "an": 1, "one": 1}


def parse_duration(text: str) -> int | None:
    """Total seconds, or None if the text is not a duration. Accepts several parts: '1h 30m', '2 days 3 hours'."""
    text = (text or "").strip().lower().replace(",", " ")
    text = re.sub(r"\b(and|in|after|for)\b", " ", text)
    if not text.strip():
        return None
    total, consumed = 0.0, 0
    for match in _NUM.finditer(text):
        unit = _UNITS.get(match.group("u").lower())
        if unit is None:
            return None
        raw = match.group("n").lower()
        value = 0.5 if raw.startswith("half") else _WORD_NUMS.get(raw) or float(raw)
        total += value * unit
        consumed += match.end() - match.start()
    leftover = _NUM.sub("", text).strip()
    if consumed == 0 or leftover:
        return None
    return int(total)
