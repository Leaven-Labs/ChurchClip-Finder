"""Checks in code, not by the model (ROADMAP 4.5)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from churchclips.finder.schemas import Proposal, SermonMap
from churchclips.segment import Sentence

CONNECTIVES = frozenset({"and", "but", "so", "because", "which"})
PRONOUNS = frozenset({"he", "she", "they", "it", "this", "that"})
BACK_REFERENCES = (
    "as i said",
    "like i said",
    "as i mentioned",
    "like i mentioned",
    "earlier",
    "remember when",
)
MAX_TITLE = 60


def _overlaps(a0: int, a1: int, b0: int, b1: int) -> bool:
    return a0 <= b1 and b0 <= a1


def map_problems(m: SermonMap, count: int) -> list[str]:
    """Ranges in the sermon map that can't be right (sent back to the model once)."""
    problems = []

    def bad(lo: int, hi: int, what: str) -> None:
        if not 0 <= lo <= hi < count:
            problems.append(f"{what} range {lo}-{hi} is not within sentences 0-{count - 1}")

    for p in m.points:
        bad(p.start, p.end, f"point '{p.label}'")
    for s in m.stories:
        bad(s.start, s.end, f"story '{s.label}'")
    for s in m.setups:
        bad(s.raise_start, s.raise_end, f"setup '{s.summary}' raise")
        bad(s.answer_start, s.answer_end, f"setup '{s.summary}' answer")
    for e in m.excluded:
        bad(e.start, e.end, "excluded")
    return problems


@dataclass(frozen=True)
class Problem:
    """One thing wrong with a clip. ``code`` says what kind, ``message`` says it in words."""

    code: str  # "range", "too_short", "too_long", "excluded", "unanswered_setup"
    message: str
    # The facts behind the message, for the pages to say in plain words. They are left out of
    # comparisons, so two problems are equal when their code and message are.
    length: float | None = field(default=None, compare=False)
    limit: float | None = field(default=None, compare=False)
    detail: str = field(default="", compare=False)
    """The excluded part's reason, or the setup's summary."""


# Problems a person may choose to accept. A bad range or a missing answer never is.
OVERRIDABLE = frozenset({"too_short", "too_long", "excluded"})


def problems(
    p: Proposal,
    count: int,
    sermon_map: SermonMap,
    length: float | None,
    min_seconds: float,
    max_seconds: float,
) -> list[Problem]:
    """Every problem with the candidate, in the order the checks run. ``length`` is after
    cut points (None if the indices are invalid)."""
    if not 0 <= p.start <= p.end < count:
        return [
            Problem(
                "range", f"sentence range {p.start}-{p.end} is reversed or outside 0-{count - 1}"
            )
        ]
    found = []
    if length is not None and length < min_seconds:
        found.append(
            Problem(
                "too_short",
                f"too short ({length:.1f} s; minimum {min_seconds:g} s)",
                length=length,
                limit=min_seconds,
            )
        )
    if length is not None and length > max_seconds:
        found.append(
            Problem(
                "too_long",
                f"too long ({length:.1f} s; maximum {max_seconds:g} s)",
                length=length,
                limit=max_seconds,
            )
        )
    for e in sermon_map.excluded:
        if _overlaps(p.start, p.end, e.start, e.end):
            found.append(
                Problem(
                    "excluded",
                    f"overlaps excluded sentences {e.start}-{e.end} ({e.reason})",
                    detail=e.reason,
                )
            )
    for s in sermon_map.setups:
        raises = _overlaps(p.start, p.end, s.raise_start, s.raise_end)
        answered = p.start <= s.answer_start and s.answer_end <= p.end
        if raises and not answered:
            found.append(
                Problem(
                    "unanswered_setup",
                    f"plays setup '{s.summary}' (sentences {s.raise_start}-{s.raise_end}) "
                    f"without its whole answer ({s.answer_start}-{s.answer_end})",
                    detail=s.summary,
                )
            )
    return found


def rejection(
    p: Proposal,
    count: int,
    sermon_map: SermonMap,
    length: float | None,
    min_seconds: float,
    max_seconds: float,
) -> str | None:
    """Why the candidate fails (the first problem), or None."""
    found = problems(p, count, sermon_map, length, min_seconds, max_seconds)
    return found[0].message if found else None


def with_answers(start: int, end: int, sermon_map: SermonMap) -> tuple[int, int]:
    """Widen a range to take in the answer to every setup it raises, and so on until
    nothing more is needed."""
    changed = True
    while changed:
        changed = False
        for s in sermon_map.setups:
            if _overlaps(start, end, s.raise_start, s.raise_end):
                lo, hi = min(start, s.answer_start), max(end, s.answer_end)
                if (lo, hi) != (start, end):
                    start, end, changed = lo, hi, True
    return start, end


def _words(text: str) -> list[str]:
    return [re.sub(r"[^a-z']", "", w.lower()) for w in text.split()]


def flags(p: Proposal, sentences: Sequence[Sentence]) -> list[str]:
    """Warnings the cold read and the person should weigh. Not rejections."""
    out = []
    words = [w for w in _words(sentences[p.start].text) if w]
    if words:
        first = words[0]
        if first in CONNECTIVES or words[:2] == ["that's", "why"] or first == "that's":
            out.append(f"opens with a connective ('{first}')")
        elif first in PRONOUNS:
            out.append(f"opens with a pronoun ('{first}')")
    text = " ".join(s.text for s in sentences[p.start : p.end + 1]).lower()
    out += [f"back-reference ('{phrase}')" for phrase in BACK_REFERENCES if phrase in text]
    if len(p.title) > MAX_TITLE:
        out.append(f"title is {len(p.title)} characters (over {MAX_TITLE})")
    return out
