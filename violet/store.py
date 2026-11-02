"""Tiny JSON file storage with atomic writes. Used for settings, profiles, letters, reminders, game nights."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("violet.store")


def data_dir() -> Path:
    return Path(os.getenv("DATA_DIR", "data"))


class JsonStore:
    """One JSON document on disk. Reads fall back to a default; writes are atomic (temp file + rename)."""

    def __init__(self, name: str, default: Callable[[], Any], *, directory: Path | None = None) -> None:
        self.path = (directory or data_dir()) / name
        self._default = default

    def read(self) -> Any:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return self._default()
        except (OSError, ValueError):
            log.warning("Could not read %s — starting from an empty document", self.path, exc_info=True)
            try:  # keep the unreadable file for inspection instead of silently overwriting it
                self.path.replace(self.path.with_suffix(".corrupt"))
            except OSError:
                pass
            return self._default()

    def write(self, data: Any) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            log.error("Could not write %s", self.path, exc_info=True)
