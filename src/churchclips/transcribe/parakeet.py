"""Parakeet (NVIDIA's parakeet-tdt-0.6b-v2, through parakeet-mlx) on the Apple GPU.

The default on Apple Silicon, where it is installed; ``parakeet_onnx`` builds on it for other
computers, so MLX is imported only inside the methods that need it. English only. On the
four test sermons it took 17-23 s each, against 87-127 s for Whisper on the same GPU, with no
sentence dropped. It mishears names more than Whisper does: the names in ``vocabulary`` are
favored with a beam search, which takes about three times as long. Beams narrower than 5
skipped up to a minute of speech, so the width is not a setting.

The audio goes through in overlapping pieces (the model holds a piece in memory at once),
joined where their words agree, as parakeet-mlx does for files. That code is not called
directly because it reads files with whatever ``ffmpeg`` is on the PATH.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Sequence
from itertools import pairwise
from typing import Any

import numpy as np

from churchclips.core.settings import TranscribeSettings
from churchclips.transcribe.base import (
    SAMPLE_RATE,
    TranscriptionError,
    TranscriptionResult,
    Word,
    speech_span,
)
from churchclips.transcribe.repair import FRAMES_PER_SECOND, fill_gaps, speech_frames

MODEL = "parakeet-tdt-0.6b-v2"
PIECE_SECONDS = 120
OVERLAP_SECONDS = 15
BEAM_SIZE = 5
NAME_WEIGHT = 4.0
MIN_PIECE_SECONDS = 0.1
MIN_WORD_SECONDS = 0.08
"""The model's own time step."""


def pieces(
    length: int, seconds: int = PIECE_SECONDS, overlap: int = OVERLAP_SECONDS
) -> Iterator[tuple[int, int]]:
    """Overlapping (start, end) sample ranges that cover ``length`` samples."""
    size, step = seconds * SAMPLE_RATE, (seconds - overlap) * SAMPLE_RATE
    start = 0
    while True:
        yield start, min(start + size, length)
        if start + size >= length:
            return
        start += step


def words_from_tokens(tokens: Sequence[Any]) -> list[Word]:
    """Join the model's word pieces: a piece that starts with a space starts a word."""
    groups: list[list[Any]] = []
    for token in tokens:
        if token.text.startswith(" ") or not groups:
            groups.append([])
        groups[-1].append(token)
    words = []
    for group in groups:
        text = "".join(t.text for t in group).strip()
        if text:
            words.append(
                Word(
                    text=f" {text}",
                    start=float(group[0].start),
                    end=float(group[-1].end),
                    probability=float(min(t.confidence for t in group)),
                )
            )
    return words


def trim_word_ends(words: Sequence[Word], frames: np.ndarray) -> list[Word]:
    """End each word where the voice stops, and never after the next word starts.

    The model ends words about half a second into a pause, which would put the cut after a
    clip's last word too late.
    """
    trimmed = []
    for word, following in pairwise([*words, None]):
        assert word is not None
        end = word.end if following is None else min(word.end, following.start)
        first = round(word.start * FRAMES_PER_SECOND)
        voiced = np.flatnonzero(frames[first : round(end * FRAMES_PER_SECOND)])
        if len(voiced):
            end = min(end, (first + int(voiced[-1]) + 1) / FRAMES_PER_SECOND)
        end = max(end, word.start + MIN_WORD_SECONDS)
        if following is not None:
            end = max(word.start, min(end, following.start))
        trimmed.append(Word(word.text, word.start, end, word.probability))
    return trimmed


def is_downloaded(repo: str, revision: str, files: Sequence[str]) -> bool:
    from huggingface_hub import try_to_load_from_cache

    return all(
        isinstance(try_to_load_from_cache(repo, name, revision=revision), str) for name in files
    )


class ParakeetTranscriber:
    engine = "parakeet"
    model_name = MODEL
    repo = f"mlx-community/{MODEL}"
    revision = "8ae155301e23d820d82aa60d24817c900e69e487"
    files: tuple[str, ...] = ("config.json", "model.safetensors")
    download_gb = 2.5
    device = "gpu"
    favors_names = True

    def __init__(self, settings: TranscribeSettings) -> None:
        self.settings = settings
        names = settings.vocabulary if self.favors_names else []
        self.names = [" ".join(v.split()) for v in names if v.strip()]
        self.progress: Callable[[float], None] | None = None
        """Called with the share of the sermon transcribed so far (the app's progress bar)."""

    def needs_download(self) -> bool:
        return not is_downloaded(self.repo, self.revision, self.files)

    def describe(self, span: tuple[float, float] | None = None) -> dict[str, Any]:
        s = self.settings
        return {
            "device": self.device,
            "repo": self.repo,
            "revision": self.revision,
            "beam_size": BEAM_SIZE if self.names else None,
            "language": "en",
            "nonspeech": s.nonspeech,
            "vad_min_silence_ms": s.vad_min_silence_ms,
            "speech_span": list(span) if span else None,
            "vocabulary": self.names,
        }

    def download(self) -> str:
        """The model's folder, downloading it the first time."""
        from huggingface_hub import snapshot_download

        try:
            return snapshot_download(
                self.repo,
                revision=self.revision,
                allow_patterns=list(self.files),
                local_files_only=not self.needs_download(),  # no network once it is here
            )
        except Exception as exc:
            raise TranscriptionError(
                f"The Parakeet speech model ({self.download_gb} GB) couldn't be downloaded. "
                f"Check the internet connection and the free disk space, then try again. ({exc})"
            ) from exc

    def _load(self) -> Any:
        try:
            from parakeet_mlx import from_pretrained
        except ImportError as exc:
            raise TranscriptionError(
                "Parakeet is not installed. Install the extra: uv sync --extra parakeet"
            ) from exc
        return from_pretrained(self.download())

    def _decoding(self, model: Any) -> Any:
        from parakeet_mlx import Beam, DecodingConfig, boost

        if not self.names:
            return DecodingConfig()
        favored = boost.words({name.lower(): NAME_WEIGHT for name in self.names}, boundary=True)
        booster = boost.lift(boost.prebind(str.lower, favored), model.vocabulary)
        return DecodingConfig(decoding=Beam(beam_size=BEAM_SIZE, booster=booster))

    def transcribe(self, samples: np.ndarray) -> TranscriptionResult:
        s = self.settings
        started = time.perf_counter()
        span = speech_span(samples, s.vad_min_silence_ms) if s.nonspeech != "off" else None
        words: list[Word] = []
        filled = left = 0
        if span is not None or s.nonspeech == "off":
            start, end = span or (0.0, len(samples) / SAMPLE_RATE)
            model = self._load()
            decoding = self._decoding(model)
            frames = speech_frames(samples)

            def words_in(piece: np.ndarray, report: bool = False) -> list[Word]:
                return self._words(model, decoding, piece, report)

            first = int(start * SAMPLE_RATE)
            words = [
                Word(w.text, w.start + start, w.end + start, w.probability)
                for w in words_in(samples[first : int(end * SAMPLE_RATE)], report=True)
            ]
            words, filled, left = fill_gaps(words, samples, words_in, start, end, frames)
            words = trim_word_ends(words, frames)
            del model, decoding
            self._free_memory()
        return TranscriptionResult(
            words=words,
            engine=self.engine,
            model=MODEL,
            language="en",
            seconds=time.perf_counter() - started,
            settings=self.describe(span) | {"gaps_filled": filled, "gaps_left": left},
        )

    def _words(self, model: Any, decoding: Any, samples: np.ndarray, report: bool) -> list[Word]:
        import mlx.core as mx
        from parakeet_mlx.alignment import (
            merge_longest_common_subsequence,
            merge_longest_contiguous,
        )
        from parakeet_mlx.audio import get_logmel

        if len(samples) < MIN_PIECE_SECONDS * SAMPLE_RATE:
            return []
        tokens: list[Any] = []
        for a, b in pieces(len(samples)):
            mel = get_logmel(mx.array(samples[a:b]), model.preprocessor_config)
            found = model.generate(mel, decoding_config=decoding)[0].tokens
            for token in found:
                token.start += a / SAMPLE_RATE
                token.end = token.start + token.duration
            if not tokens or not found:
                tokens = tokens or found
            else:
                try:
                    tokens = merge_longest_contiguous(
                        tokens, found, overlap_duration=OVERLAP_SECONDS
                    )
                except RuntimeError:
                    tokens = merge_longest_common_subsequence(
                        tokens, found, overlap_duration=OVERLAP_SECONDS
                    )
            if report and self.progress is not None:
                self.progress(b / len(samples))
        return words_from_tokens(tokens)

    def _free_memory(self) -> None:
        """Give the GPU memory back: the built-in language model usually runs next."""
        import mlx.core as mx

        mx.clear_cache()
