"""Violet's Notebook: words and phrases this community taught her ("gg" = good game, "touch grass" = ...).

She stores them, and quotes them back in her own literal way when the words come up in conversation. Pure logic
(no Discord): the cog and the chat pipeline use it. Everything stored is neutralised and length-limited.
"""
from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass
from typing import Callable

from .store import JsonStore
from .utils import neutralize_mentions, truncate

MAX_ENTRIES = 300
MAX_PER_USER = 40
TERM_MIN, TERM_MAX = 2, 40
MEANING_MIN, MEANING_MAX = 3, 200
_URL = re.compile(r"https?://|www\.|discord\.gg|discord\.com/invite", re.I)


def normalise(term: str) -> str:
    return re.sub(r"\s+", " ", (term or "").strip()).casefold()


@dataclass
class Entry:
    term: str
    meaning: str
    by: int
    by_name: str
    at: float


class NotebookService:
    def __init__(self, *, store: JsonStore | None = None, clock: Callable[[], float] = time.time) -> None:
        self._store = store or JsonStore("notebook.json", dict)
        self._clock = clock
        raw = self._store.read()
        self._entries: dict[str, Entry] = {}
        rows = raw.get("entries") if isinstance(raw, dict) else None
        for key, row in (rows.items() if isinstance(rows, dict) else []):
            try:
                self._entries[str(key)] = Entry(str(row["term"]), str(row["meaning"]), int(row["by"]),
                                                str(row.get("by_name", "")), float(row.get("at", 0)))
            except (KeyError, TypeError, ValueError, AttributeError):
                continue  # skip a damaged row, keep the rest

    def _save(self) -> None:
        self._store.write({"entries": {k: asdict(v) for k, v in self._entries.items()}})

    # ------------------------------------------------------------------ writing
    def add(self, term: str, meaning: str, user_id: int, user_name: str, *, is_staff: bool = False) -> tuple[str, Entry | None]:
        """Returns (outcome, entry). Outcomes: added | updated | exists | invalid | full | user_full."""
        term_clean = truncate(neutralize_mentions(re.sub(r"\s+", " ", (term or "").strip())), TERM_MAX)
        meaning_clean = truncate(neutralize_mentions(re.sub(r"\s+", " ", (meaning or "").strip())), MEANING_MAX)
        key = normalise(term_clean)
        if (
            not (TERM_MIN <= len(key) <= TERM_MAX)
            or not (MEANING_MIN <= len(meaning_clean))
            or _URL.search(term_clean)
            or _URL.search(meaning_clean)
            or key.startswith(("/", "<", "@"))
        ):
            return "invalid", None
        existing = self._entries.get(key)
        if existing is not None:
            if existing.by != user_id and not is_staff:
                return "exists", existing  # only the teacher (or staff) may rewrite a meaning
            existing.meaning, existing.at = meaning_clean, self._clock()
            if existing.by == user_id:
                existing.by_name = truncate(neutralize_mentions(user_name), 40)
            self._save()
            return "updated", existing
        if len(self._entries) >= MAX_ENTRIES:
            return "full", None
        if sum(1 for e in self._entries.values() if e.by == user_id) >= MAX_PER_USER:
            return "user_full", None
        entry = Entry(term_clean, meaning_clean, user_id, truncate(neutralize_mentions(user_name), 40), self._clock())
        self._entries[key] = entry
        self._save()
        return "added", entry

    def forget(self, term: str, user_id: int, *, is_staff: bool = False) -> str:
        """Outcomes: removed | missing | denied."""
        key = normalise(term)
        entry = self._entries.get(key)
        if entry is None:
            return "missing"
        if entry.by != user_id and not is_staff:
            return "denied"
        del self._entries[key]
        self._save()
        return "removed"

    # ------------------------------------------------------------------ reading
    def get(self, term: str) -> Entry | None:
        return self._entries.get(normalise(term))

    def all(self) -> list[Entry]:
        return sorted(self._entries.values(), key=lambda e: e.term.casefold())

    def __len__(self) -> int:
        return len(self._entries)

    def relevant(self, text: str, limit: int = 3) -> list[Entry]:
        """Entries whose term appears in ``text`` as a whole word/phrase (longest terms first)."""
        haystack = re.sub(r"\s+", " ", text or "").casefold()
        if not haystack:
            return []
        found: list[Entry] = []
        for key in sorted(self._entries, key=len, reverse=True):
            if re.search(rf"(?<!\w){re.escape(key)}(?!\w)", haystack):
                found.append(self._entries[key])
                if len(found) >= limit:
                    break
        return found

    def prompt_text(self, text: str, limit: int = 3) -> str:
        """The part of the notebook that matters for this message, ready for the system prompt ('' if none)."""
        entries = self.relevant(text, limit)
        return "\n".join(f"- {e.term}: {e.meaning} (taught by {e.by_name or 'a member'})" for e in entries)


def teach_reply(outcome: str, entry: Entry | None) -> str:
    """What Violet says after being taught (or refused). Same wording for the slash command and for chat."""
    if outcome == "added" and entry:
        return f"Understood. I wrote it down: **{entry.term}** means {entry.meaning}"
    if outcome == "updated" and entry:
        return f"Corrected. **{entry.term}** now means {entry.meaning}"
    if outcome == "exists" and entry:
        return (f"**{entry.term}** is already in my notebook, taught by {entry.by_name or 'a member'}: {entry.meaning}\n"
                "Only they or a moderator can change it.")
    if outcome == "full":
        return "My notebook is full. A moderator can make room with `/notebook forget`."
    if outcome == "user_full":
        return f"You have already taught me {MAX_PER_USER} things. Remove one with `/notebook forget` first."
    return (f"I could not write that down. A word needs {TERM_MIN}-{TERM_MAX} characters and its meaning at least "
            f"{MEANING_MIN}, and neither may contain a link.")
