"""Approved clips as a cut list: JSON and CSV with timecodes, text and titles."""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Sequence
from typing import Any

from churchclips.core.models import CandidateRow, Sermon
from churchclips.review.service import current_range
from churchclips.segment import format_timecode

FIELDS = [
    "number",
    "start",
    "end",
    "start_seconds",
    "end_seconds",
    "duration_seconds",
    "title",
    "kind",
    "why",
    "first_sentence",
    "last_sentence",
    "text",
    "file",
    "run",
    "model",
    "made_by",
]


def slug(text: str, limit: int = 40) -> str:
    words = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return words[:limit].rstrip("-") or "clip"


def clip_filename(number: int, c: CandidateRow, shape: str = "9:16") -> str:
    """The clip's file name. A share-ready clip in a shape other than 9:16 says its shape,
    so one shape never overwrites another."""
    suffix = "" if shape == "9:16" else "-" + shape.replace(":", "x")
    return f"{number:02d}-{slug(c.title)}{suffix}.mp4"


def rows(clips: Sequence[CandidateRow]) -> list[dict[str, Any]]:
    """One row per clip, numbered in the order given (the sermon order of the approved
    clips), with the run and model that found it."""
    out = []
    for n, c in enumerate(clips, start=1):
        start, end = current_range(c)
        assert c.start_time is not None and c.end_time is not None
        out.append(
            {
                "number": n,
                "start": format_timecode(c.start_time),
                "end": format_timecode(c.end_time),
                "start_seconds": round(c.start_time, 3),
                "end_seconds": round(c.end_time, 3),
                "duration_seconds": round(c.end_time - c.start_time, 3),
                "title": c.title,
                "kind": c.kind,
                "why": c.why,
                "first_sentence": start,
                "last_sentence": end,
                "text": c.text,
                "file": clip_filename(n, c),
                "run": c.run_id,
                "model": "" if c.made_by == "person" else c.run.model,
                "made_by": c.made_by,
            }
        )
    return out


def to_json(sermon: Sermon, clips: Sequence[CandidateRow]) -> str:
    return json.dumps(
        {"sermon": sermon.title, "source": sermon.source_path, "clips": rows(clips)},
        indent=1,
        ensure_ascii=False,
    )


CSV_ENCODING = "utf-8-sig"
"""The cut list's file encoding: the byte order mark lets Excel on Windows show "…" and
accents correctly. Nothing in the app reads the file back."""


def to_csv(clips: Sequence[CandidateRow]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=FIELDS)
    writer.writeheader()
    writer.writerows(rows(clips))
    return buffer.getvalue()
