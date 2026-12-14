"""Approved clips as a cut list: JSON and CSV with timecodes, text and titles."""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any

from churchclips.core.models import CandidateRow, Run
from churchclips.review.service import approved, current_range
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
]


def slug(text: str, limit: int = 40) -> str:
    words = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return words[:limit].rstrip("-") or "clip"


def clip_filename(number: int, c: CandidateRow) -> str:
    return f"{number:02d}-{slug(c.title)}.mp4"


def rows(run: Run) -> list[dict[str, Any]]:
    out = []
    for n, c in enumerate(approved(run), start=1):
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
            }
        )
    return out


def to_json(run: Run) -> str:
    sermon = run.sermon
    return json.dumps(
        {
            "sermon": sermon.title,
            "source": sermon.source_path,
            "run": run.id,
            "model": run.model,
            "clips": rows(run),
        },
        indent=1,
        ensure_ascii=False,
    )


def to_csv(run: Run) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=FIELDS)
    writer.writeheader()
    writer.writerows(rows(run))
    return buffer.getvalue()
