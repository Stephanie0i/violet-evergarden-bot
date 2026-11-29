"""Persistent, confirmation-based learning for Algerian Darija and code-switching.

The model may ask about an unclear expression, extract a proposed meaning from the
member's explanation, and must receive confirmation before the entry becomes usable.
No raw conversation history is stored here.
"""
from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass
from typing import Callable

from .store import JsonStore
from .utils import neutralize_mentions, truncate

TERM_MAX = 60
MEANING_MAX = 240
PENDING_TTL = 14 * 24 * 60 * 60
MAX_ENTRIES = 1000
_URL = re.compile(r"https?://|www\.|discord\.gg|discord\.com/invite", re.I)
_PRIVATE = re.compile(r"(?:\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b|\b(?:\+?\d[\d ()-]{7,}\d)\b)")
_YES = re.compile(r"^(?:yes|yeah|yep|correct|exactly|that's right|right|oui|ouais|ايه|إيه|آه|اه|نعم|صح|صحيح|بالضبط)$", re.I)
_NO = re.compile(r"^(?:no|nope|not really|wrong|non|لا|لالا|غلط|ماشي|مش صحيح)$", re.I)


def _clean(value: str, limit: int) -> str:
    return truncate(neutralize_mentions(re.sub(r"\s+", " ", (value or "").strip())), limit)


def _key(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip()).casefold()


@dataclass
class DialectEntry:
    term: str
    meaning: str
    guild_id: int
    scope: str  # guild | member
    owner_id: int
    learned_from: int
    confidence: str
    created_at: float
    updated_at: float
    uses: int = 0


@dataclass
class PendingLearning:
    term: str
    guild_id: int
    user_id: int
    channel_id: int
    state: str  # awaiting_explanation | awaiting_confirmation
    proposed_meaning: str = ""
    proposed_scope: str = "member"
    confidence: str = "medium"
    updated_at: float = 0.0


class DialectLearningService:
    """A small JSON-backed learning queue and guild-aware phrasebook."""

    def __init__(self, *, store: JsonStore | None = None, clock: Callable[[], float] = time.time) -> None:
        self._store = store or JsonStore("dialect_learning.json", dict)
        self._clock = clock
        raw = self._store.read()
        self._entries: dict[str, DialectEntry] = {}
        self._pending: dict[str, PendingLearning] = {}
        if isinstance(raw, dict):
            for key, row in (raw.get("entries") or {}).items():
                try:
                    self._entries[str(key)] = DialectEntry(**row)
                except (TypeError, ValueError):
                    continue
            for key, row in (raw.get("pending") or {}).items():
                try:
                    self._pending[str(key)] = PendingLearning(**row)
                except (TypeError, ValueError):
                    continue

    def _save(self) -> None:
        self._store.write({
            "entries": {k: asdict(v) for k, v in self._entries.items()},
            "pending": {k: asdict(v) for k, v in self._pending.items()},
        })

    @staticmethod
    def _pending_key(guild_id: int, user_id: int, channel_id: int) -> str:
        return f"{int(guild_id)}:{int(user_id)}:{int(channel_id)}"

    @staticmethod
    def _entry_key(guild_id: int, scope: str, owner_id: int, term: str) -> str:
        return f"{int(guild_id)}:{scope}:{int(owner_id)}:{_key(term)}"

    @staticmethod
    def _valid(term: str, meaning: str) -> bool:
        return bool(
            2 <= len(term) <= TERM_MAX
            and 3 <= len(meaning) <= MEANING_MAX
            and not _URL.search(term + " " + meaning)
            and not _PRIVATE.search(term + " " + meaning)
            and not term.startswith(("/", "<", "@"))
        )

    def ask(self, term: str, guild_id: int, user_id: int, channel_id: int) -> bool:
        term = _clean(term, TERM_MAX)
        if not 2 <= len(term) <= TERM_MAX or _URL.search(term) or _PRIVATE.search(term):
            return False
        key = self._pending_key(guild_id, user_id, channel_id)
        if key in self._pending:
            return False
        self._pending[key] = PendingLearning(term, int(guild_id), int(user_id), int(channel_id),
                                             "awaiting_explanation", updated_at=self._clock())
        self._save()
        return True

    def pending_for(self, guild_id: int, user_id: int, channel_id: int) -> PendingLearning | None:
        key = self._pending_key(guild_id, user_id, channel_id)
        pending = self._pending.get(key)
        if pending and self._clock() - pending.updated_at > PENDING_TTL:
            self._pending.pop(key, None)
            self._save()
            return None
        return pending

    def propose(self, guild_id: int, user_id: int, channel_id: int, meaning: str,
                *, scope: str = "member", confidence: str = "medium") -> PendingLearning | None:
        key = self._pending_key(guild_id, user_id, channel_id)
        pending = self._pending.get(key)
        if not pending or pending.state != "awaiting_explanation":
            return None
        meaning = _clean(meaning, MEANING_MAX)
        if not self._valid(pending.term, meaning):
            return None
        scope = scope if scope in {"guild", "member"} else "member"
        confidence = confidence if confidence in {"low", "medium", "high"} else "low"
        pending.state = "awaiting_confirmation"
        pending.proposed_meaning = meaning
        pending.proposed_scope = scope
        pending.confidence = confidence
        pending.updated_at = self._clock()
        self._save()
        return pending

    def confirm(self, guild_id: int, user_id: int, channel_id: int, answer: str) -> str:
        """Return confirmed, rejected, pending, or missing."""
        key = self._pending_key(guild_id, user_id, channel_id)
        pending = self._pending.get(key)
        if not pending or pending.state != "awaiting_confirmation":
            return "missing"
        value = _key(answer).strip(" .!?؟،!")
        if _YES.fullmatch(value):
            scope = pending.proposed_scope
            owner_id = 0 if scope == "guild" else int(user_id)
            entry_key = self._entry_key(guild_id, scope, owner_id, pending.term)
            now = self._clock()
            existing = self._entries.get(entry_key)
            if existing:
                existing.meaning = pending.proposed_meaning
                existing.updated_at = now
                existing.confidence = pending.confidence
            elif len(self._entries) < MAX_ENTRIES:
                self._entries[entry_key] = DialectEntry(
                    term=pending.term, meaning=pending.proposed_meaning, guild_id=int(guild_id),
                    scope=scope, owner_id=owner_id, learned_from=int(user_id), confidence=pending.confidence,
                    created_at=now, updated_at=now,
                )
            else:
                self._pending.pop(key, None)
                self._save()
                return "full"
            self._pending.pop(key, None)
            self._save()
            return "confirmed"
        if _NO.fullmatch(value):
            self._pending.pop(key, None)
            self._save()
            return "rejected"
        return "pending"

    def relevant(self, text: str, guild_id: int, user_id: int, limit: int = 6) -> list[DialectEntry]:
        haystack = re.sub(r"\s+", " ", (text or "")).casefold()
        if not haystack:
            return []
        found: list[DialectEntry] = []
        candidates = [e for e in self._entries.values() if e.guild_id == int(guild_id)
                      and (e.scope == "guild" or e.owner_id == int(user_id))]
        candidates.sort(key=lambda e: len(e.term), reverse=True)
        for entry in candidates:
            term = _key(entry.term)
            if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", haystack):
                found.append(entry)
                if len(found) >= limit:
                    break
        return found

    def delete_member(self, guild_id: int, user_id: int) -> int:
        """Delete this member's private vocabulary and pending explanations in one guild."""
        prefix = f"{int(guild_id)}:member:{int(user_id)}:"
        entry_keys = [key for key in self._entries if key.startswith(prefix)]
        pending_keys = [key for key, value in self._pending.items()
                        if value.guild_id == int(guild_id) and value.user_id == int(user_id)]
        for key in entry_keys:
            self._entries.pop(key, None)
        for key in pending_keys:
            self._pending.pop(key, None)
        if entry_keys or pending_keys:
            self._save()
        return len(entry_keys) + len(pending_keys)

    def prompt_text(self, text: str, guild_id: int, user_id: int, limit: int = 6) -> str:
        rows = self.relevant(text, guild_id, user_id, limit)
        return "\n".join(
            f"- {e.term}: {e.meaning} [scope={e.scope}; confidence={e.confidence}]" for e in rows
        )

    def __len__(self) -> int:
        return len(self._entries)
