"""Folders the app writes to."""

from __future__ import annotations

from pathlib import Path

from churchclips.core.settings import Settings


def ensure_data_dirs(settings: Settings) -> Path:
    """Create the data folder and the database's folder if missing. Returns the data folder."""
    data_dir = settings.paths.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    settings.paths.database_path.parent.mkdir(parents=True, exist_ok=True)
    return data_dir
