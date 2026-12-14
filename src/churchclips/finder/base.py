"""What every finder returns: candidate clips as ranges of stored sentences.

Times and text always come from the stored transcript (CLAUDE.md rule 2), never from a
model's output.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from churchclips.segment import Sentence


@dataclass(frozen=True)
class Candidate:
    start_sentence: int
    end_sentence: int
    """Inclusive."""
    start: float
    end: float
    text: str
    label: str = ""

    @property
    def duration(self) -> float:
        return self.end - self.start


def candidate_from_sentences(
    sentences: Sequence[Sentence], first: int, last: int, label: str = ""
) -> Candidate:
    """A candidate covering sentences[first..last] (positions in the list, inclusive)."""
    if not 0 <= first <= last < len(sentences):
        raise IndexError(f"sentence range {first}..{last} is outside 0..{len(sentences) - 1}")
    picked = sentences[first : last + 1]
    return Candidate(
        start_sentence=picked[0].index,
        end_sentence=picked[-1].index,
        start=picked[0].start,
        end=picked[-1].end,
        text=" ".join(s.text for s in picked),
        label=label,
    )


class Finder(Protocol):
    name: str

    def find(
        self, sentences: Sequence[Sentence], *, shown: int, audio_path: Path | None = None
    ) -> list[Candidate]:
        """Candidates for one sermon, best first. At most ``shown`` are scored.
        ``audio_path`` is the sermon's 16 kHz WAV, for finders that look at the audio."""
        ...
