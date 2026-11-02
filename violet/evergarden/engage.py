"""Polls and giveaways: the rules (who counted, who won) and their small JSON stores. Buttons live in engage_ui.py."""
from __future__ import annotations

import random
import secrets
import time
from typing import Any

from ..store import JsonStore

MIN_OPTIONS, MAX_OPTIONS = 2, 5
KEEP_FINISHED_SECONDS = 14 * 86400


def bar(count: int, total: int, width: int = 10) -> str:
    """'██████░░░░' — a proportional bar; an empty poll shows an empty bar."""
    filled = round(width * count / total) if total else 0
    return "█" * filled + "░" * (width - filled)


def pick_winners(entries: list[int], k: int, rng: random.Random | None = None, exclude: tuple[int, ...] = ()) -> list[int]:
    """Up to `k` different winners from `entries` (duplicates ignored), skipping `exclude`."""
    pool = sorted({e for e in entries if e not in set(exclude)})
    if not pool or k <= 0:
        return []
    return (rng or random).sample(pool, min(k, len(pool)))


def split_options(text: str) -> list[str]:
    """'Pizza; Burgers ; Sushi' -> ['Pizza', 'Burgers', 'Sushi'] (blank pieces and repeats removed, each max 80 chars)."""
    seen: list[str] = []
    for piece in (text or "").replace("\n", ";").replace("|", ";").split(";"):
        piece = piece.strip()[:80]
        if piece and piece.lower() not in (s.lower() for s in seen):
            seen.append(piece)
    return seen


class _Store:
    def __init__(self, name: str, store: JsonStore | None = None) -> None:
        self._store = store or JsonStore(name, dict)
        raw = self._store.read()
        self._db: dict[str, dict[str, Any]] = raw if isinstance(raw, dict) else {}

    def _save(self) -> None:
        self._store.write(self._db)

    def get(self, item_id: str) -> dict[str, Any] | None:
        return self._db.get(item_id)

    def attach_message(self, item_id: str, message_id: int) -> None:
        if item_id in self._db:
            self._db[item_id]["message"] = message_id
            self._save()

    def due(self, now: float | None = None) -> list[dict[str, Any]]:
        now = time.time() if now is None else now
        return [x for x in self._db.values() if not x["closed"] and x["ends"] <= now]

    def prune(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        old = [k for k, x in self._db.items() if x["closed"] and now - x["ends"] > KEEP_FINISHED_SECONDS]
        for k in old:
            del self._db[k]
        if old:
            self._save()
        return len(old)

    def _new_id(self) -> str:
        while (item_id := secrets.token_hex(4)) in self._db:
            pass
        return item_id


class PollStore(_Store):
    def __init__(self, store: JsonStore | None = None) -> None:
        super().__init__("polls.json", store)

    def create(self, question: str, options: list[str], *, channel_id: int, author_id: int, ends_at: float) -> dict[str, Any]:
        if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
            raise ValueError("a poll needs 2 to 5 options")
        poll = {"id": self._new_id(), "q": question, "opts": options, "votes": {}, "channel": channel_id, "message": 0,
                "author": author_id, "ends": ends_at, "closed": False}
        self._db[poll["id"]] = poll
        self._save()
        return poll

    def vote(self, poll_id: str, user_id: int, option: int) -> str:
        """'voted' | 'changed' | 'same' | 'closed' | 'missing'."""
        poll = self._db.get(poll_id)
        if poll is None or not 0 <= option < len(poll["opts"]):
            return "missing"
        if poll["closed"]:
            return "closed"
        previous = poll["votes"].get(str(user_id))
        if previous == option:
            return "same"
        poll["votes"][str(user_id)] = option
        self._save()
        return "changed" if previous is not None else "voted"

    def tally(self, poll_id: str) -> list[int]:
        poll = self._db.get(poll_id)
        if poll is None:
            return []
        counts = [0] * len(poll["opts"])
        for choice in poll["votes"].values():
            if 0 <= choice < len(counts):
                counts[choice] += 1
        return counts

    def close(self, poll_id: str) -> bool:
        poll = self._db.get(poll_id)
        if poll is None or poll["closed"]:
            return False
        poll["closed"] = True
        poll["ends"] = min(poll["ends"], time.time())
        self._save()
        return True


class GiveawayStore(_Store):
    def __init__(self, store: JsonStore | None = None) -> None:
        super().__init__("giveaways.json", store)

    def create(self, prize: str, winners: int, *, channel_id: int, author_id: int, ends_at: float) -> dict[str, Any]:
        gv = {"id": self._new_id(), "prize": prize, "winners": max(1, min(10, winners)), "entries": [], "channel": channel_id,
              "message": 0, "author": author_id, "ends": ends_at, "closed": False, "won": []}
        self._db[gv["id"]] = gv
        self._save()
        return gv

    def enter(self, gv_id: str, user_id: int) -> str:
        """'entered' | 'already' | 'closed' | 'missing'."""
        gv = self._db.get(gv_id)
        if gv is None:
            return "missing"
        if gv["closed"]:
            return "closed"
        if user_id in gv["entries"]:
            return "already"
        gv["entries"].append(user_id)
        self._save()
        return "entered"

    def leave(self, gv_id: str, user_id: int) -> bool:
        gv = self._db.get(gv_id)
        if gv is None or gv["closed"] or user_id not in gv["entries"]:
            return False
        gv["entries"].remove(user_id)
        self._save()
        return True

    def end(self, gv_id: str, rng: random.Random | None = None) -> list[int]:
        """Close the giveaway and draw the winners (once; a second call returns the same winners)."""
        gv = self._db.get(gv_id)
        if gv is None:
            return []
        if gv["closed"]:
            return list(gv["won"])
        gv["closed"] = True
        gv["ends"] = min(gv["ends"], time.time())
        gv["won"] = pick_winners(gv["entries"], gv["winners"], rng)
        self._save()
        return list(gv["won"])

    def reroll(self, gv_id: str, count: int = 1, rng: random.Random | None = None) -> list[int]:
        """Draw new winners who have not won yet. Only works after the giveaway ended."""
        gv = self._db.get(gv_id)
        if gv is None or not gv["closed"]:
            return []
        fresh = pick_winners(gv["entries"], count, rng, exclude=tuple(gv["won"]))
        gv["won"].extend(fresh)
        self._save()
        return fresh
