"""Optional offline retrieval over a small, licensed Algerian Darija example index."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .store import data_dir
from .utils import truncate

_TOKEN = re.compile(r"[\w\u0600-\u06ff]{2,}", re.UNICODE)


class DialectReferenceService:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (data_dir() / "darija_reference_index.json")
        self._examples: list[dict] = []
        self.reload()

    def reload(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            rows = raw.get("examples", []) if isinstance(raw, dict) else []
            self._examples = [r for r in rows if isinstance(r, dict) and isinstance(r.get("text"), str)]
        except (OSError, ValueError):
            self._examples = []

    @staticmethod
    def _tokens(text: str) -> set[str]:
        return {t.casefold() for t in _TOKEN.findall(text or "") if len(t) > 1}

    def search(self, text: str, *, limit: int = 3) -> list[dict[str, str]]:
        query = self._tokens(text)
        if len(query) < 2 or not self._examples:
            return []
        ranked: list[tuple[float, dict]] = []
        for row in self._examples:
            tokens = self._tokens(row.get("text", ""))
            overlap = len(query & tokens)
            if overlap < 2:
                continue
            score = overlap / max(1, len(query | tokens))
            ranked.append((score, row))
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        return [
            {"text": truncate(str(row.get("text", "")), 260),
             "source": truncate(str(row.get("source", "corpus")), 80)}
            for _, row in ranked[:max(1, min(limit, 5))]
        ]

    def prompt_text(self, text: str) -> str:
        rows = self.search(text)
        if not rows:
            return ""
        return "\n".join(f"[{row['source']}] {row['text']}" for row in rows)
