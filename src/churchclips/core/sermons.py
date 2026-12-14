"""Finding a sermon in the database by its video file or by a prefix of the file's hash."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from churchclips.core.models import Sermon
from churchclips.ingest import file_sha256


class SermonNotFound(LookupError):
    pass


def looks_like_hash(text: str) -> bool:
    return 12 <= len(text) <= 64 and all(c in "0123456789abcdef" for c in text.lower())


def sermon_by_hash_prefix(session: Session, prefix: str) -> Sermon:
    prefix = prefix.strip().lower()
    matches = session.scalars(
        select(Sermon).where(Sermon.file_hash.startswith(prefix, autoescape=True)).limit(2)
    ).all()
    if not matches:
        raise SermonNotFound(
            f"No transcribed sermon has a hash starting {prefix}. "
            "Run `churchclips transcribe <video>` first."
        )
    if len(matches) > 1:
        raise SermonNotFound(f"More than one sermon's hash starts {prefix}: give more of it.")
    return matches[0]


def find_sermon(session: Session, video_or_hash: str) -> Sermon:
    """A sermon by the path of its video (hashed) or by a hash prefix."""
    path = Path(video_or_hash).expanduser()
    if path.is_file():
        return sermon_by_hash_prefix(session, file_sha256(path))
    if looks_like_hash(video_or_hash):
        return sermon_by_hash_prefix(session, video_or_hash)
    raise SermonNotFound(f"Not a video file or a sermon hash: {video_or_hash}")
