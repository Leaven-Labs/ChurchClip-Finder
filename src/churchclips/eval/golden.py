"""The golden set: hand-picked clips per sermon, in ``golden/<sermon>.yaml`` (ROADMAP 5).

A golden file points at its video by the SHA-256 of the file (a prefix of at least 12
characters, as ``churchclips transcribe`` prints it), so no paths or names go in the
repository. It holds times and notes only.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from churchclips.segment import format_timecode, parse_timecode

HASH_PREFIX_LENGTH = 12


class GoldenError(ValueError):
    """A golden file is missing, unreadable or invalid."""


class GoldenClip(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    start: float
    end: float
    note: str = ""

    @field_validator("start", "end", mode="before")
    @classmethod
    def _time(cls, value: Any) -> float:
        if not isinstance(value, str | int | float):
            raise ValueError(f"not a time: {value!r}")
        return parse_timecode(value)

    @field_validator("note", mode="before")
    @classmethod
    def _note(cls, value: Any) -> str:
        return "" if value is None else str(value)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.end <= self.start:
            raise ValueError(
                f"clip ends ({format_timecode(self.end)}) before it starts "
                f"({format_timecode(self.start)})"
            )
        return self

    @property
    def duration(self) -> float:
        return self.end - self.start

    @property
    def span(self) -> tuple[float, float]:
        return (self.start, self.end)


class GoldenSermon(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sermon: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$", max_length=100)
    """A neutral id, such as the date: 2026-11-29."""
    video_sha256: str
    clips: list[GoldenClip] = Field(default_factory=list)
    source: Path | None = None
    """The file this was read from. Set by the loader."""

    @field_validator("sermon", mode="before")
    @classmethod
    def _sermon_id(cls, value: Any) -> Any:
        # YAML reads an unquoted 2026-11-29 as a date.
        return value.isoformat() if isinstance(value, date) else value

    @field_validator("video_sha256", mode="before")
    @classmethod
    def _hash(cls, value: Any) -> str:
        text = str(value).strip().lower()
        if (
            len(text) < HASH_PREFIX_LENGTH
            or len(text) > 64
            or any(c not in "0123456789abcdef" for c in text)
        ):
            raise ValueError(
                f"video_sha256 must be at least {HASH_PREFIX_LENGTH} hex characters of the "
                "video's hash, as `churchclips transcribe` prints it"
            )
        return text


def load_golden_file(path: Path) -> GoldenSermon:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise GoldenError(f"{path.name}: cannot read: {exc}") from exc
    if not isinstance(data, dict):
        raise GoldenError(f"{path.name}: expected keys sermon, video_sha256 and clips")
    if data.get("clips") is None:
        data["clips"] = []
    try:
        golden = GoldenSermon.model_validate(data)
    except ValidationError as exc:
        raise GoldenError(f"{path.name}: {exc}") from exc
    return golden.model_copy(update={"source": path})


def load_golden_dir(folder: Path) -> list[GoldenSermon]:
    """Every ``*.yaml`` / ``*.yml`` file in the folder, sorted by file name."""
    if not folder.is_dir():
        raise GoldenError(f"Golden-set folder not found: {folder}")
    files = sorted([*folder.glob("*.yaml"), *folder.glob("*.yml")])
    sermons = [load_golden_file(f) for f in files]
    seen: dict[str, Path] = {}
    for g in sermons:
        if g.sermon in seen:
            raise GoldenError(
                f"sermon id {g.sermon!r} is in both {seen[g.sermon].name} and "
                f"{g.source.name if g.source else '?'}"
            )
        seen[g.sermon] = g.source or folder
    return sermons


def golden_skeleton(sermon_id: str, file_hash: str) -> str:
    """The text of a new golden file, for a person to fill in."""
    return f"""# Golden clips for one sermon: the clips you would have picked by hand.
# Times are HH:MM:SS.s, MM:SS.s or seconds. Notes say why. No transcript text here.
# See golden/README.md.
sermon: "{sermon_id}"
video_sha256: {file_hash[:HASH_PREFIX_LENGTH]}
clips: []
#  - start: "00:12:04.5"
#    end: "00:12:36.0"
#    note: "Short story with a clear turn; ends on a line that sums up the point"
"""


def golden_for(folder: Path, file_hash: str) -> GoldenSermon | None:
    """The golden file in the folder for the video with this hash, if any."""
    if not folder.is_dir():
        return None
    for golden in load_golden_dir(folder):
        if file_hash.startswith(golden.video_sha256):
            return golden
    return None


def save_golden(golden: GoldenSermon, path: Path) -> Path:
    """Write a golden file: times as timecodes, clips in time order."""
    clips = sorted(golden.clips, key=lambda c: (c.start, c.end))
    data = {
        "sermon": golden.sermon,
        "video_sha256": golden.video_sha256,
        "clips": [
            {"start": format_timecode(c.start), "end": format_timecode(c.end), "note": c.note}
            for c in clips
        ],
    }
    header = (
        "# Golden clips for one sermon: the clips a person would have picked by hand.\n"
        "# Kept on this computer. Written by `churchclips serve` (Golden set page); hand\n"
        "# edits are fine. Times are HH:MM:SS.s, MM:SS.s or seconds.\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    text = header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000)
    tmp = path.with_name(path.name + ".partial")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return path
