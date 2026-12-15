"""A synthetic 60-sentence sermon (invented text) and its recorded model answers."""

from __future__ import annotations

import json
from pathlib import Path

from churchclips.llm.recorded import Recorded
from churchclips.segment import Sentence

FIXTURES = Path(__file__).parent / "fixtures" / "llm"

SPECIAL = {
    0: "Hear the reading from the prophet.",
    4: "Have you ever met a lighthouse keeper?",
    10: "But he said yes to it anyway.",
    20: "Maybe you think you have to earn this.",
    22: "Here is the answer: you cannot earn it.",
}


def synthetic_sentences() -> list[Sentence]:
    """Sentences of 5 s with 0.5 s pauses, except sentence 47, which lasts 7 s, so that
    sentences 41-48 make a 46-second clip."""
    spans, t = [], 1.0
    for i in range(60):
        length = 7.0 if i == 47 else 5.0
        spans.append((t, t + length))
        t += length + 0.5
    out = []
    for i, (start, end) in enumerate(spans):
        before = start - spans[i - 1][1] if i else start
        after = spans[i + 1][0] - end if i + 1 < len(spans) else 1.0
        text = SPECIAL.get(i, f"Sentence number {i} says something true.")
        out.append(Sentence(i, start, end, text, before, after, i, i))
    return out


def answers(**overrides: list[str]) -> dict[str, list[str]]:
    """Recorded answers per pass; cold read and consistency are one per candidate."""
    data: dict[str, list[str]] = {
        "map": [(FIXTURES / "map.json").read_text(encoding="utf-8")],
        "candidates": [(FIXTURES / "candidates.json").read_text(encoding="utf-8")],
        "coldread": [
            json.dumps(x)
            for x in json.loads((FIXTURES / "coldread.json").read_text(encoding="utf-8"))
        ],
        "consistency": [
            json.dumps(x)
            for x in json.loads((FIXTURES / "consistency.json").read_text(encoding="utf-8"))
        ],
    }
    data.update(overrides)
    return data


def recorded(**overrides: list[str]) -> Recorded:
    return Recorded(answers(**overrides))
