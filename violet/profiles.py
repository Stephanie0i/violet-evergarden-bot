"""Opt-in member profiles: what a person chose to tell Violet. Nothing is stored unless they say so."""
from __future__ import annotations

from .store import JsonStore
from .utils import neutralize_mentions, truncate

FIELDS = {
    "platform": "Platform(s)",
    "hardware": "Hardware",
    "favorites": "Favourite games & genres",
    "about": "Other",
}
MAX_NOTES = 6


class ProfileStore:
    def __init__(self, *, store: JsonStore | None = None) -> None:
        self._store = store or JsonStore("profiles.json", dict)
        data = self._store.read()
        self._data: dict[str, dict] = data if isinstance(data, dict) else {}

    def _save(self) -> None:
        self._store.write(self._data)

    def get(self, user_id: int) -> dict:
        return self._data.get(str(user_id), {})

    def has_data(self, user_id: int) -> bool:
        p = self.get(user_id)
        return bool(p.get("notes") or any(p.get(f) for f in FIELDS))

    def set_fields(self, user_id: int, **values: str) -> None:
        p = self._data.setdefault(str(user_id), {})
        for key in FIELDS:
            if key in values:
                text = truncate(neutralize_mentions((values[key] or "").strip()), 200)
                if text:
                    p[key] = text
                else:
                    p.pop(key, None)
        self._prune(user_id)
        self._save()

    def add_note(self, user_id: int, note: str) -> bool:
        """Returns False if the note was rejected (empty, link, or the list is full)."""
        note = truncate(neutralize_mentions(note.strip()), 160)
        if len(note) < 3 or "http://" in note.lower() or "https://" in note.lower():
            return False
        p = self._data.setdefault(str(user_id), {})
        notes = p.setdefault("notes", [])
        if note in notes:
            return True
        if len(notes) >= MAX_NOTES:
            return False
        notes.append(note)
        self._save()
        return True

    def clear_notes(self, user_id: int) -> None:
        p = self._data.get(str(user_id))
        if p:
            p.pop("notes", None)
            self._prune(user_id)
            self._save()

    def delete(self, user_id: int) -> bool:
        existed = self._data.pop(str(user_id), None) is not None
        if existed:
            self._save()
        return existed

    def prompt_text(self, user_id: int) -> str:
        p = self.get(user_id)
        lines = [f"{label}: {p[key]}" for key, label in FIELDS.items() if p.get(key)]
        lines += [f"Note: {n}" for n in p.get("notes", [])]
        return "\n".join(lines)

    def _prune(self, user_id: int) -> None:
        if not self._data.get(str(user_id)):
            self._data.pop(str(user_id), None)
