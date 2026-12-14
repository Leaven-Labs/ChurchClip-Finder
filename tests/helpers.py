"""Shared test helpers."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np


def write_wav(path: Path, seconds: float, *, rate: int = 16_000, channels: int = 1) -> Path:
    """A 440 Hz tone as 16-bit PCM."""
    t = np.arange(int(seconds * rate)) / rate
    tone = (0.3 * np.sin(2 * np.pi * 440 * t) * 32767).astype("<i2")
    frames = np.repeat(tone[:, None], channels, axis=1).tobytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    return path


def make_sentences(spans: list[tuple[float, float]], text: str = "Sentence {i}.") -> list:  # type: ignore[type-arg]
    """Sentences with the given (start, end) times and numbered text."""
    from churchclips.segment import Sentence

    out = []
    for i, (start, end) in enumerate(spans):
        before = start - spans[i - 1][1] if i else start
        after = spans[i + 1][0] - end if i + 1 < len(spans) else 0.0
        out.append(Sentence(i, start, end, text.format(i=i), before, after, i, i))
    return out


def evenly(count: int, length: float = 5.0, gap: float = 0.5, t0: float = 0.0) -> list:  # type: ignore[type-arg]
    """``count`` sentences of ``length`` seconds with ``gap`` between them."""
    return make_sentences(
        [(t0 + i * (length + gap), t0 + i * (length + gap) + length) for i in range(count)]
    )
