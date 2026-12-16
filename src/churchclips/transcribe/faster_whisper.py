"""faster-whisper (CTranslate2): the default engine on every platform.

large-v3-turbo with beam size 5 gave the most consistent transcripts in the M0 spike. It runs
on CUDA when present, on the Apple GPU (``mps``) on Apple Silicon, else on the CPU. The mps
backend is marked experimental in CTranslate2, so when ``device = "auto"`` chose it and it
fails, the sermon is transcribed on the CPU instead. Batched decoding is not used: on mps it
crashed in 3 of 4 runs, and on the CPU it dropped the most short phrases.

Skipped passages: on every device Whisper now and then skips a sentence; ``repair`` finds
speech without words and transcribes those spots again.

Non-speech: by default only the music and silence before the first speech and after the
last are skipped (``nonspeech = "trim_ends"``). In M1 testing, faster-whisper's full VAD
filter (``"vad"``), which also removes the pauses in between, shifted Whisper's 30-second
windows and lost one 15-20 word passage per sermon that the unfiltered run kept.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from churchclips.core.settings import TranscribeSettings
from churchclips.transcribe.base import (
    SAMPLE_RATE,
    TranscriptionError,
    TranscriptionResult,
    Word,
    resolve_compute_type,
    resolve_cpu_threads,
    resolve_device,
    speech_span,
    vocabulary_prompt,
)
from churchclips.transcribe.repair import fill_gaps

log = logging.getLogger(__name__)


def is_downloaded(model: str) -> bool:
    from faster_whisper.utils import _MODELS
    from huggingface_hub import try_to_load_from_cache

    if Path(model).is_dir():
        return True
    return isinstance(try_to_load_from_cache(_MODELS.get(model, model), "model.bin"), str)


class FasterWhisperTranscriber:
    engine = "faster_whisper"

    def __init__(self, settings: TranscribeSettings) -> None:
        self.settings = settings
        self.progress: Callable[[float], None] | None = None
        """Called with the share of the sermon transcribed so far (the app's progress bar)."""
        self.device = resolve_device(settings.device)
        self.compute_type = resolve_compute_type(settings.compute_type, self.device)
        self.cpu_threads = resolve_cpu_threads(settings.cpu_threads)

    download_gb = 1.6

    def needs_download(self) -> bool:
        return not is_downloaded(self.settings.model)

    def download(self) -> None:
        from faster_whisper.utils import download_model

        download_model(self.settings.model)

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
        started = time.perf_counter()
        try:
            return self._transcribe(samples, started)
        except Exception as exc:
            if self.device != "mps" or self.settings.device != "auto":
                raise
            log.warning("The Apple GPU failed (%s); transcribing on the CPU instead", exc)
        self.device = "cpu"
        self.compute_type = resolve_compute_type(self.settings.compute_type, "cpu")
        return self._transcribe(samples, started)

    def _transcribe(self, samples: np.ndarray, started: float) -> TranscriptionResult:
        from faster_whisper import WhisperModel

        s = self.settings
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
        duration = len(samples) / SAMPLE_RATE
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

        def words_in(
            piece: np.ndarray, language: str | None, report: bool = False, **extra: Any
        ) -> tuple[list[Word], str | None]:
            segments, info = model.transcribe(
                piece,
                language=language,
                beam_size=s.beam_size,
                word_timestamps=True,
                initial_prompt=vocabulary_prompt(s),
                **extra,
            )
            # segments is lazy: the work happens while iterating.
            words = []
            for segment in segments:
                words += [
                    Word(
                        text=w.word,
                        start=float(w.start),
                        end=float(w.end),
                        probability=w.probability,
                    )
                    for w in (segment.words or [])
                    if w.word.strip()
                ]
                if report and self.progress is not None:
                    self.progress(min(1.0, float(segment.end) / (duration or 1.0)))
            return words, getattr(info, "language", None)

        words, language = words_in(samples, s.language or None, report=True, **options)
        start, end = span or (0.0, duration)
        words, filled, left = fill_gaps(
            words, samples, lambda piece: words_in(piece, language)[0], start, end
        )
        result = self._result(words, language, started, span)
        result.settings |= {"gaps_filled": filled, "gaps_left": left}
        return result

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
