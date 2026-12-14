"""Ranking, duplicates and variety (ROADMAP 4.7)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

DUPLICATE_OVERLAP = 0.5


@dataclass
class Rankable:
    key: int
    """Caller's id for the candidate."""
    start: float
    end: float
    score: float
    group: str
    """Main point (or idea) it belongs to, for variety."""


def overlap_share(a: Rankable, b: Rankable) -> float:
    """Overlap as a share of the shorter of the two."""
    shorter = min(a.end - a.start, b.end - b.start)
    if shorter <= 0:
        return 0.0
    return max(0.0, min(a.end, b.end) - max(a.start, b.start)) / shorter


def rank(items: Sequence[Rankable], shown: int) -> tuple[list[int], dict[int, str]]:
    """Keys of the candidates to show, best first, and why each other one was left out."""
    ordered = sorted(items, key=lambda r: (-r.score, r.start))
    left_out: dict[int, str] = {}
    kept: list[Rankable] = []
    for item in ordered:
        twin = next((k for k in kept if overlap_share(item, k) > DUPLICATE_OVERLAP), None)
        if twin is not None:
            left_out[item.key] = f"duplicate of a higher-scored candidate ({twin.key})"
        else:
            kept.append(item)

    # Variety: the best of each group first, then the rest by score.
    picked: list[Rankable] = []
    seen: set[str] = set()
    for item in kept:
        if len(picked) < shown and item.group not in seen:
            picked.append(item)
            seen.add(item.group)
    for item in kept:
        if len(picked) < shown and item not in picked:
            picked.append(item)
    for item in kept:
        if item not in picked:
            left_out[item.key] = "not in the top shown"
    picked.sort(key=lambda r: (-r.score, r.start))
    return [p.key for p in picked], left_out
