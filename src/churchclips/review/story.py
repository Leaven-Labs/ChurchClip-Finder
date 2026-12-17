"""How it came together: plain sentences about what the app did with a sermon.

Every sentence is a fixed template filled with figures that were measured or stored; no model
writes them, and a figure that can't be known is left out with its line. Older runs have no
saved step times, so the reading and proposing times are recovered from the answer file the
app kept, and the checking time from what is left of the run's total (shown as "about").
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from churchclips.core.models import Run, Transcript
from churchclips.finder.service import raw_answers_path

MIN_SPEEDUP = 2
"""Below this, "faster than sitting through it" isn't worth saying."""


@dataclass(frozen=True)
class Line:
    text: str
    aside: str = ""


def spoken(seconds: float) -> str:
    """A length of time in words: "under a second", "41 seconds", "2 minutes 5 seconds"."""
    if seconds < 1:
        return "under a second"
    minutes, rest = divmod(round(seconds), 60)
    parts = []
    if minutes:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    if rest:
        parts.append(f"{rest} second{'s' if rest != 1 else ''}")
    return " ".join(parts)


def _seconds(value: object) -> float | None:
    """A finite number of 0 or more, else None. Stored files are data, not to be trusted."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def _from_answers(path: Path) -> dict[str, float]:
    """Seconds spent per purpose, retries included. Only purpose and seconds are read."""
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(entries, list):
        return {}
    totals: dict[str, float] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        purpose, seconds = entry.get("purpose"), _seconds(entry.get("seconds"))
        if purpose in ("map", "candidates") and seconds is not None:
            totals[purpose] = totals.get(purpose, 0.0) + seconds
    return totals


def step_times(run: Run, answers_file: Path) -> tuple[dict[str, float], bool]:
    """Clock seconds for the map, candidates and checks steps, and whether the checks time is
    only approximate. Clip checks run side by side, so their calls are never added up."""
    if isinstance(run.timings, dict):
        known = {k: _seconds(run.timings.get(k)) for k in ("map", "candidates", "checks")}
        return {k: v for k, v in known.items() if v is not None}, False
    times = _from_answers(answers_file)
    total = _seconds(run.seconds)
    if total is not None and "map" in times and "candidates" in times:
        left = total - times["map"] - times["candidates"]
        if left >= 1:
            times["checks"] = left
            return times, True
    return times, False


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _transcribe_lines(session: Session, run: Run) -> list[Line]:
    row = session.execute(
        select(
            Transcript.id,
            Transcript.engine,
            Transcript.model,
            Transcript.timings,
            Transcript.transcribe_seconds,
        ).where(Transcript.id == run.transcript_id)
    ).first()
    if row is None:
        return []
    lines: list[Line] = []
    timings = row.timings if isinstance(row.timings, dict) else None
    if timings is not None:
        audio = _seconds(timings.get("audio"))
        if audio is not None and audio >= 1:
            lines.append(Line(f"Pulled the sound out of the video in {spoken(audio)}"))
        took = _seconds(timings.get("transcribe"))
    else:
        took = _seconds(row.transcribe_seconds)
    length = _seconds(run.sermon.duration_seconds)
    if took is None or length is None or took <= 0 or length <= 0:
        return lines
    aside = ""
    # Before step times were saved, the first use of a speech model included its download.
    oldest = timings is None and row.id == session.scalar(
        select(func.min(Transcript.id)).where(
            Transcript.engine == row.engine, Transcript.model == row.model
        )
    )
    if not oldest and length / took >= MIN_SPEEDUP:
        aside = f"{round(length / took)}\u00d7 faster than sitting through it"
    minutes = max(1, round(length / 60))
    lines.append(Line(f"Listened to {_count(minutes, 'minute')} in {spoken(took)}", aside))
    return lines


def story(session: Session, run: Run, data_dir: Path) -> list[Line]:
    """The lines of the card for one run, in the order things happened."""
    times, approximate = step_times(run, raw_answers_path(data_dir, run.id))
    lines = _transcribe_lines(session, run)
    if "map" in times:
        lines.append(
            Line(f"Read the whole sermon in {spoken(times['map'])}", "and found its big idea")
        )
    theirs = [c for c in run.candidates if c.made_by != "person"]  # the finder's own clips
    proposed = len(theirs)
    if "candidates" in times:
        lines.append(
            Line(
                f"Went looking for moments, {spoken(times['candidates'])}",
                f"{proposed} proposed" if proposed else "",
            )
        )
    read = sum(1 for c in theirs if c.scores)
    if "checks" in times and read:
        took = ("about " if approximate else "") + spoken(times["checks"])
        lines.append(
            Line(
                f"Gave {_count(read, 'clip')} a cold read, {took}",
                "as if hearing them for the first time",
            )
        )
    kept = sum(1 for c in theirs if c.rank is not None)
    if kept:
        lines.append(Line("Kept the best one" if kept == 1 else f"Kept the best {kept}"))
    return lines
