"""mlx-whisper on the Apple Silicon GPU. Optional (``uv sync --extra mlx``), Mac only.

Never imported except by ``get_transcriber`` on an Apple Silicon Mac. In the M0 spike its
greedy decoding (it has no beam search) dropped the most text, so it is not the default.
It has no voice-activity filter of its own: for ``nonspeech`` "trim_ends" or "vad" it
transcribes only the span from the first speech to the last.
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np

from churchclips.core.settings import TranscribeSettings
from churchclips.transcribe.base import (
    TranscriptionError,
    TranscriptionResult,
    Word,
    speech_span,
    vocabulary_prompt,
)

MLX_REPOS = {
    "large-v3": "mlx-community/whisper-large-v3-mlx",
    "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
}


def mlx_repo(model: str) -> str:
    """A model name from config as a Hugging Face repo id. Repo ids pass through."""
    if "/" in model:
        return model
    try:
        return MLX_REPOS[model]
    except KeyError:
        known = ", ".join(sorted(MLX_REPOS))
        raise TranscriptionError(
            f"No mlx-whisper model for {model!r}. Use one of {known}, or a repo id."
        ) from None


class MlxWhisperTranscriber:
    engine = "mlx_whisper"

    def __init__(self, settings: TranscribeSettings) -> None:
        self.settings = settings
        self.repo = mlx_repo(settings.model)

    def describe(self, span: tuple[float, float] | None = None) -> dict[str, Any]:
        s = self.settings
        return {
            "device": "gpu",
            "repo": self.repo,
            "beam_size": None,  # greedy decoding only
            "language": s.language,
            "nonspeech": s.nonspeech,
            "vad_min_silence_ms": s.vad_min_silence_ms,
            "speech_span": list(span) if span else None,
            "initial_prompt": vocabulary_prompt(s),
        }

    def transcribe(self, samples: np.ndarray) -> TranscriptionResult:
        try:
            import mlx_whisper
        except ImportError as exc:
            raise TranscriptionError(
                "mlx-whisper is not installed. Install the extra: uv sync --extra mlx"
            ) from exc

        s = self.settings
        started = time.perf_counter()
        trim = s.nonspeech != "off"
        span = speech_span(samples, s.vad_min_silence_ms) if trim else None
        if trim and span is None:
            words: list[Word] = []
            language = s.language or None
        else:
            clip = f"{span[0]:.3f},{span[1]:.3f}" if span else "0"
            result = mlx_whisper.transcribe(
                samples,
                path_or_hf_repo=self.repo,
                language=s.language or None,
                word_timestamps=True,
                initial_prompt=vocabulary_prompt(s),
                clip_timestamps=clip,
            )
            words = [
                Word(
                    text=w["word"],
                    start=float(w["start"]),
                    end=float(w["end"]),
                    probability=w.get("probability"),
                )
                for segment in result["segments"]
                for w in segment.get("words", [])
                if w["word"].strip()
            ]
            language = result.get("language")
        return TranscriptionResult(
            words=words,
            engine=self.engine,
            model=s.model,
            language=language,
            seconds=time.perf_counter() - started,
            settings=self.describe(span),
        )
