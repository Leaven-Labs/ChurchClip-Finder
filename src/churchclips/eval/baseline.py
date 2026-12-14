"""The baseline finder (ROADMAP 5): evenly spread, sentence-aligned ~30-second windows.

The real finder must clearly beat this to be worth having.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from churchclips.finder import Candidate, candidate_from_sentences
from churchclips.segment import Sentence


class BaselineFinder:
    name = "baseline"

    def __init__(self, target_seconds: float = 30.0, max_seconds: float = 45.0) -> None:
        self.target = target_seconds
        self.max = max_seconds

    def describe(self) -> dict[str, float]:
        return {"target_seconds": self.target, "max_seconds": self.max}

    def find(
        self, sentences: Sequence[Sentence], *, shown: int, audio_path: Path | None = None
    ) -> list[Candidate]:
        if not sentences or shown < 1:
            return []
        t0, t1 = sentences[0].start, sentences[-1].end
        step = (t1 - t0) / shown
        found: list[Candidate] = []
        next_free = 0  # windows never overlap
        for k in range(shown):
            anchor = t0 + k * step
            first = next(
                (i for i in range(next_free, len(sentences)) if sentences[i].start >= anchor),
                None,
            )
            if first is None:
                break
            last = first
            while last + 1 < len(sentences):
                now = sentences[last].end - sentences[first].start
                longer = sentences[last + 1].end - sentences[first].start
                if longer > self.max or abs(longer - self.target) >= abs(now - self.target):
                    break
                last += 1
            found.append(candidate_from_sentences(sentences, first, last, label=f"window {k + 1}"))
            next_free = last + 1
        return found
