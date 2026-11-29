"""Guild-scoped learned member context with bounded, reviewable retention.

Only non-sensitive communication preferences, repeated interests, discussion habits,
ongoing topics and explicit interaction boundaries are retained. Raw excerpts are
kept only in a short in-memory queue until a periodic summary attempt.
"""
from __future__ import annotations

import re
import time
from collections import defaultdict
from typing import Callable

from .store import JsonStore
from .utils import neutralize_mentions, truncate

MAX_MEMBERS = 5000
MAX_TOPICS = 8
MAX_LIST = 8
MIN_TURNS_TO_SUMMARIZE = 8
SUMMARY_COOLDOWN = 60 * 60
FOLLOWUP_COOLDOWN = 48 * 60 * 60
_STOP = re.compile(r"\b(?:stop talking|shut up|leave me alone|don't talk to me|do not talk to me)\b|(?:اسكتي|اسكت|حبسي|حبس|ما تهدريش معايا|ما تهدرش معايا)|\b(?:sokot|skot|sekt|7bes|hbes|ferme\s+(?:la|ta)\s+gueule|tais[-\s]toi|ta\s+gueule)\b", re.I)
_SENSITIVE = re.compile(
    r"\b(?:health|illness|disease|diagnos(?:is|ed)|medication|mental health|anxiety|depression|"
    r"politic(?:al|s)|religion|sexual|orientation|race|ethnicity|nationality|union|criminal|"
    r"salary|income|financial|password|address|location|phone number|email)\b|"
    r"\b(?:i live in|i am living in|i'm from|my phone|my address|my email)\b|"
    r"(?:نسكن في|نعيش في|عنواني|رقمي|نمرة هاتفي)", re.I
)
_TOKEN = re.compile(r"[\w\u0600-\u06ff]{3,}", re.UNICODE)
_STOPWORDS = {"the", "and", "for", "with", "that", "this", "from", "have", "about", "your", "you", "are", "was", "were", "then", "now", "into", "dans", "avec", "pour", "les", "des", "une", "est", "que", "qui", "من", "في", "على", "هذا", "هذه", "كان", "كنت", "عند", "مع", "الى", "إلى"}


def _clean(value: object, limit: int = 180) -> str:
    text = re.sub(r"\s+", " ", str(value or "").strip())
    return truncate(neutralize_mentions(text), limit)


def _key(guild_id: int, user_id: int) -> str:
    return f"{int(guild_id)}:{int(user_id)}"


class MemberMemoryService:
    def __init__(self, *, store: JsonStore | None = None, clock: Callable[[], float] = time.time) -> None:
        self._store = store or JsonStore("member_memory.json", dict)
        self._clock = clock
        raw = self._store.read()
        self._data: dict[str, dict] = raw if isinstance(raw, dict) else {}
        self._queue: dict[str, list[dict[str, str]]] = defaultdict(list)
        self._turns: dict[str, int] = defaultdict(int)
        self._inflight: set[str] = set()

    def get(self, guild_id: int, user_id: int) -> dict:
        value = self._data.get(_key(guild_id, user_id), {})
        return value if isinstance(value, dict) else {}

    def learning_enabled(self, guild_id: int, user_id: int) -> bool:
        return self.get(guild_id, user_id).get("learning_enabled", True) is not False

    def set_learning_enabled(self, guild_id: int, user_id: int, enabled: bool) -> None:
        p = self._data.setdefault(_key(guild_id, user_id), {})
        p["learning_enabled"] = bool(enabled)
        p["updated_at"] = self._clock()
        if not enabled:
            key = _key(guild_id, user_id)
            self._queue.pop(key, None)
            self._turns.pop(key, None)
            self._inflight.discard(key)
        self._save()

    def record_turn(self, guild_id: int, user_id: int, user_text: str, assistant_text: str) -> None:
        if not guild_id or not self.learning_enabled(guild_id, user_id) or len((user_text or "").strip()) < 24:
            return
        if _SENSITIVE.search(user_text) or _SENSITIVE.search(assistant_text or ""):
            return
        key = _key(guild_id, user_id)
        self._queue[key].append({"user": _clean(user_text, 500), "violet": _clean(assistant_text, 350)})
        self._queue[key] = self._queue[key][-12:]
        self._turns[key] += 1

    def take_summary_batch(self, guild_id: int, user_id: int) -> list[dict[str, str]]:
        key = _key(guild_id, user_id)
        if not self.learning_enabled(guild_id, user_id) or self._turns[key] < MIN_TURNS_TO_SUMMARIZE or key in self._inflight:
            return []
        current = self._data.get(key, {})
        now = self._clock()
        if now - float(current.get("last_summarized", 0)) < SUMMARY_COOLDOWN:
            return []
        batch = self._queue.get(key, [])[:]
        if len(batch) < 4:
            return []
        self._inflight.add(key)
        return batch

    def apply_summary(self, guild_id: int, user_id: int, summary: dict) -> bool:
        if not isinstance(summary, dict):
            return False
        key = _key(guild_id, user_id)
        if not self.learning_enabled(guild_id, user_id):
            self.release_summary(guild_id, user_id)
            return False
        current = self._data.setdefault(key, {})
        allowed = ("communication_style", "language_pattern", "humor_pattern", "discussion_habits")
        changed = False
        for field in allowed:
            value = _clean(summary.get(field), 180)
            if value and not _SENSITIVE.search(value):
                current[field] = value
                changed = True
        for field in ("interests", "ongoing_topics", "boundaries"):
            raw = summary.get(field, [])
            if not isinstance(raw, list):
                continue
            items = []
            for item in raw[:MAX_LIST]:
                value = _clean(item, 140)
                if value and not _SENSITIVE.search(value) and value not in items:
                    items.append(value)
            if items:
                previous = current.get(field, []) if isinstance(current.get(field, []), list) else []
                merged = list(dict.fromkeys([_clean(x, 140) for x in previous if _clean(x, 140)] + items))
                current[field] = merged[-MAX_TOPICS:] if field == "ongoing_topics" else merged[-MAX_LIST:]
            changed = changed or bool(items)
        current["evidence_turns"] = int(current.get("evidence_turns", 0)) + self._turns.get(key, 0)
        current["updated_at"] = self._clock()
        current["last_summarized"] = self._clock()
        self._turns[key] = 0
        self._queue[key] = []
        self._inflight.discard(key)
        if len(self._data) > MAX_MEMBERS:
            oldest = min(self._data, key=lambda k: float(self._data[k].get("updated_at", 0)))
            if oldest != key:
                self._data.pop(oldest, None)
        self._save()
        return changed

    def release_summary(self, guild_id: int, user_id: int) -> None:
        """Allow a later retry if the model call or JSON parsing failed."""
        self._inflight.discard(_key(guild_id, user_id))

    def prompt_text(self, guild_id: int, user_id: int) -> str:
        p = self.get(guild_id, user_id)
        labels = {
            "communication_style": "Observed communication style",
            "language_pattern": "Language pattern",
            "humor_pattern": "Humour pattern",
            "discussion_habits": "Discussion habits",
        }
        lines = [f"{label}: {p[field]}" for field, label in labels.items() if p.get(field)]
        for field, label in (("interests", "Repeated interests"), ("ongoing_topics", "Open topics"), ("boundaries", "Interaction boundaries")):
            values = p.get(field, [])
            if values:
                lines.append(f"{label}: " + "; ".join(values[:MAX_LIST]))
        return "\n".join(lines)

    def match_followup(self, guild_id: int, user_id: int, text: str) -> str | None:
        p = self.get(guild_id, user_id)
        topics = p.get("ongoing_topics", [])
        if not topics or not text or _STOP.search(text):
            return None
        now = self._clock()
        last = float(p.get("last_social_at", 0))
        if last and now - last < FOLLOWUP_COOLDOWN:
            return None
        message_tokens = {t.casefold() for t in _TOKEN.findall(text) if t.casefold() not in _STOPWORDS}
        best, score = "", 0
        for topic in topics:
            topic_tokens = {t.casefold() for t in _TOKEN.findall(topic) if t.casefold() not in _STOPWORDS}
            overlap = len(message_tokens & topic_tokens)
            if overlap > score:
                best, score = topic, overlap
        if score < 2:
            return None
        return _clean(best, 140)

    def mark_social_followup(self, guild_id: int, user_id: int) -> None:
        p = self._data.setdefault(_key(guild_id, user_id), {})
        p["last_social_at"] = self._clock()
        self._save()

    def should_silence(self, text: str) -> bool:
        return bool(_STOP.search(text or ""))

    def note_stop_request(self, guild_id: int, user_id: int) -> bool:
        """Return True once the member has repeated a clear request for silence."""
        p = self._data.setdefault(_key(guild_id, user_id), {})
        p["stop_requests"] = int(p.get("stop_requests", 0)) + 1
        if p["stop_requests"] >= 2:
            p["silenced"] = True
        p["updated_at"] = self._clock()
        self._save()
        return bool(p.get("silenced"))

    def is_silenced(self, guild_id: int, user_id: int) -> bool:
        return bool(self.get(guild_id, user_id).get("silenced"))

    def clear_silence(self, guild_id: int, user_id: int) -> None:
        p = self._data.get(_key(guild_id, user_id))
        if p and p.get("silenced"):
            p.pop("silenced", None)
            p.pop("stop_requests", None)
            self._save()

    def delete(self, guild_id: int, user_id: int) -> bool:
        key = _key(guild_id, user_id)
        existed = self._data.pop(key, None) is not None
        self._queue.pop(key, None)
        self._turns.pop(key, None)
        self._inflight.discard(key)
        # Keep only the opt-out preference so deleted observations are not silently rebuilt.
        self._data[key] = {"learning_enabled": False, "updated_at": self._clock()}
        self._save()
        return existed

    def _save(self) -> None:
        self._store.write(self._data)
