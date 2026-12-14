"""Matching shown candidates to golden clips (ROADMAP 5).

A golden clip counts as found when one shown candidate covers at least half its length.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from churchclips.finder import Candidate

MATCH_THRESHOLD = 0.5


def coverage(golden_start: float, golden_end: float, cand: Candidate) -> float:
    """The share of the golden clip's length that the candidate covers (0 to 1)."""
    length = golden_end - golden_start
    if length <= 0:
        return 0.0
    overlap = min(golden_end, cand.end) - max(golden_start, cand.start)
    return max(0.0, overlap) / length


@dataclass
class SermonScore:
    golden: list[tuple[float, float]]
    shown: list[Candidate]
    matched_by: list[int | None] = field(default_factory=list)
    """For each golden clip, the shown candidate that covers it best, if it counts."""

    @property
    def total(self) -> int:
        return len(self.golden)

    @property
    def found(self) -> int:
        return sum(m is not None for m in self.matched_by)

    @property
    def found_at_k(self) -> float | None:
        return self.found / self.total if self.total else None

    @property
    def misses(self) -> list[int]:
        return [i for i, m in enumerate(self.matched_by) if m is None]

    threshold: float = MATCH_THRESHOLD

    @property
    def surprises(self) -> list[int]:
        """Shown candidates that would find no golden clip. Not failures: read them."""
        return [
            i
            for i, cand in enumerate(self.shown)
            if all(coverage(s, e, cand) < self.threshold - 1e-9 for s, e in self.golden)
        ]


def score_sermon(
    golden: Sequence[tuple[float, float]],
    shown: Sequence[Candidate],
    threshold: float = MATCH_THRESHOLD,
) -> SermonScore:
    score = SermonScore(golden=list(golden), shown=list(shown), threshold=threshold)
    for start, end in golden:
        best = max(range(len(shown)), key=lambda i: coverage(start, end, shown[i]), default=None)
        ok = best is not None and coverage(start, end, shown[best]) >= threshold - 1e-9
        score.matched_by.append(best if ok else None)
    return score


def overall_found_at_k(scores: Sequence[SermonScore]) -> float | None:
    total = sum(s.total for s in scores)
    return sum(s.found for s in scores) / total if total else None
