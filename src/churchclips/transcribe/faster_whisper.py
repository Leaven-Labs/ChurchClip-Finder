"""faster-whisper (CTranslate2): the default engine on every platform.

M0 spike: large-v3-turbo, CPU int8, beam size 5 gave the most consistent transcripts.
CUDA is used when present; the Apple GPU (``device = "mps"``) is experimental and opt-in.

Non-speech: by default only the music and silence before the first speech and after the
last are skipped (``nonspeech = "trim_ends"``). In M1 testing, faster-whisper's full VAD
filter (``"vad"``), which also removes the pauses in between, shifted Whisper's 30-second
windows and lost one 15-20 word passage per sermon that the unfiltered run kept.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import numpy as np

from churchclips.core.settings import TranscribeSettings
from churchclips.transcribe.base import (
    TranscriptionError,
    TranscriptionResult,
    Word,
    resolve_compute_type,
    resolve_cpu_threads,
    resolve_device,
    speech_span,
    vocabulary_prompt,
)


class FasterWhisperTranscriber:
    engine = "faster_whisper"

    def __init__(self, settings: TranscribeSettings) -> None:
        self.settings = settings
        self.progress: Callable[[float], None] | None = None
        """Called with the share of the sermon transcribed so far (the app's progress bar)."""
        self.device = resolve_device(settings.device)
        self.compute_type = resolve_compute_type(settings.compute_type, self.device)
        self.cpu_threads = resolve_cpu_threads(settings.cpu_threads)

    def describe(self, span: tuple[float, float] | None = None) -> dict[str, Any]:
        s = self.settings
        return {
            "device": self.device,
            "compute_type": self.compute_type,
            "cpu_threads": self.cpu_threads,
            "beam_size": s.beam_size,
            "language": s.language,
            "nonspeech": s.nonspeech,
            "vad_min_silence_ms": s.vad_min_silence_ms,
            "speech_span": list(span) if span else None,
            "initial_prompt": vocabulary_prompt(s),
        }

    def transcribe(self, samples: np.ndarray) -> TranscriptionResult:
        from faster_whisper import WhisperModel

        s = self.settings
        started = time.perf_counter()
        try:
            model = WhisperModel(
                s.model,
                device=self.device,
                compute_type=self.compute_type,
                cpu_threads=self.cpu_threads,
            )
        except (ValueError, RuntimeError) as exc:
            raise TranscriptionError(
                f"faster-whisper could not load {s.model!r} on {self.device} "
                f"({self.compute_type}): {exc}"
            ) from exc
        span = None
        options: dict[str, Any] = {}
        if s.nonspeech == "vad":
            options["vad_filter"] = True
            options["vad_parameters"] = {"min_silence_duration_ms": s.vad_min_silence_ms}
        elif s.nonspeech == "trim_ends":
            span = speech_span(samples, s.vad_min_silence_ms)
            if span is None:
                return self._result([], s.language or None, started, span)
            # Times in the result stay on the original timeline.
            options["clip_timestamps"] = [round(span[0], 3), round(span[1], 3)]
        segments, info = model.transcribe(
            samples,
            language=s.language or None,
            beam_size=s.beam_size,
            word_timestamps=True,
            initial_prompt=vocabulary_prompt(s),
            **options,
        )
        # segments is lazy: the work happens while iterating.
        duration = len(samples) / 16_000 or 1.0
        words = []
        for segment in segments:
            words += [
                Word(text=w.word, start=float(w.start), end=float(w.end), probability=w.probability)
                for w in (segment.words or [])
                if w.word.strip()
            ]
            if self.progress is not None:
                self.progress(min(1.0, float(segment.end) / duration))
        return self._result(words, getattr(info, "language", None), started, span)

    def _result(
        self,
        words: list[Word],
        language: str | None,
        started: float,
        span: tuple[float, float] | None,
    ) -> TranscriptionResult:
        return TranscriptionResult(
            words=words,
            engine=self.engine,
            model=self.settings.model,
            language=language,
            seconds=time.perf_counter() - started,
            settings=self.describe(span),
        )
