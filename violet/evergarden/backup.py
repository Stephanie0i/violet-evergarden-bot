"""Rotating zip backups of the data folder (the small JSON files that hold letters, profiles, settings …)."""
from __future__ import annotations

import zipfile
from datetime import datetime, timezone
from pathlib import Path

PREFIX = "backup-"


def list_backups(data_dir: Path) -> list[Path]:
    """Newest first."""
    folder = data_dir / "backups"
    return sorted(folder.glob(f"{PREFIX}*.zip"), reverse=True) if folder.is_dir() else []


def make_backup(data_dir: Path, *, keep: int = 7, now: datetime | None = None) -> Path | None:
    """Zip every top-level *.json in `data_dir` into data/backups/backup-<UTC time>.zip and keep the newest `keep`.

    Returns the new file, or None when there is nothing to back up.
    """
    files = sorted(p for p in data_dir.glob("*.json") if p.is_file())
    if not files:
        return None
    folder = data_dir / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%d-%H%M%S")
    target = folder / f"{PREFIX}{stamp}.zip"
    partial = target.with_suffix(".zip.part")
    with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as bundle:
        for f in files:
            bundle.write(f, f.name)
    partial.replace(target)  # a half-written zip never looks like a real backup
    for old in list_backups(data_dir)[max(1, keep):]:
        try:
            old.unlink()
        except OSError:
            pass
    return target
