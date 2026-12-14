"""File hashing: the cache key for a sermon video."""

from __future__ import annotations

import hashlib
from pathlib import Path

_CHUNK = 8 * 1024 * 1024


def file_sha256(path: Path) -> str:
    """SHA-256 of a file's bytes, as hex. Reads in chunks, so large videos are fine."""
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()
