"""Parakeet on the processor (CPU), for computers without an Apple chip.

The same model as ``parakeet``, converted to ONNX at 8-bit precision and run by onnx-asr on
ONNX Runtime, which faster-whisper already brings along. It needs no graphics card. onnx-asr
decodes greedily and can't favor names, so ``vocabulary`` has no effect here.

On the processor of an M2 Max the four test sermons took 37-44 s each, with 99.5% of the words
of the Mac version. No passage was dropped, but twice a short phrase said two times in a row
was written once. Pieces of 60 s rather than 120 were as accurate and faster, and the peak
memory was 3.3 GB instead of 4.8.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

import numpy as np

from churchclips.transcribe.base import SAMPLE_RATE, TranscriptionError, Word
from churchclips.transcribe.parakeet import (
    MIN_PIECE_SECONDS,
    MODEL,
    ParakeetTranscriber,
    pieces,
    words_from_tokens,
)

PIECE_SECONDS = 60
OVERLAP_SECONDS = 10
SAME_MOMENT_SECONDS = 0.5
"""A word piece heard in two overlapping stretches of audio is the same one within this."""


@dataclass(frozen=True)
class Token:
    text: str
    start: float
    end: float
    confidence: float


def join(before: Sequence[Token], after: Sequence[Token], start: float, end: float) -> list[Token]:
    """Join the tokens of two stretches of audio that overlap from ``start`` to ``end``.

    The switch is at the token both agree on that is nearest the middle of the overlap, where
    both have heard what comes before and after. Without one, it is at the middle itself.
    """
    middle = (start + end) / 2
    a = [i for i, t in enumerate(before) if t.start >= start]
    b = [i for i, t in enumerate(after) if t.start <= end]
    matcher = SequenceMatcher(
        None, [before[i].text for i in a], [after[i].text for i in b], autojunk=False
    )
    agreed = [
        (a[block.a + k], b[block.b + k])
        for block in matcher.get_matching_blocks()
        for k in range(block.size)
        if abs(before[a[block.a + k]].start - after[b[block.b + k]].start) <= SAME_MOMENT_SECONDS
    ]
    if agreed:
        i, j = min(agreed, key=lambda pair: abs(before[pair[0]].start - middle))
        return [*before[:i], *after[j:]]
    return [*(t for t in before if t.start < middle), *(t for t in after if t.start >= middle)]


class ParakeetOnnxTranscriber(ParakeetTranscriber):
    repo = f"istupakov/{MODEL}-onnx"
    revision = "70ea2c77ca172bd322646ac7f1df862593165ad6"
    files = ("config.json", "vocab.txt", "encoder-model.int8.onnx", "decoder_joint-model.int8.onnx")
    download_gb = 0.7
    device = "cpu"
    favors_names = False

    def _load(self) -> Any:
        try:
            import onnx_asr
            import onnxruntime
        except ImportError as exc:
            raise TranscriptionError(
                "Parakeet is not installed. Install the extra: uv sync --extra parakeet"
            ) from exc
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = self.settings.cpu_threads  # 0: every physical core
        return onnx_asr.load_model(
            "nemo-parakeet-tdt-0.6b-v2",
            self.download(),
            quantization="int8",
            sess_options=options,
            providers=["CPUExecutionProvider"],
        ).with_timestamps()

    def _decoding(self, model: Any) -> None:
        return None

    def _words(self, model: Any, decoding: Any, samples: np.ndarray, report: bool) -> list[Word]:
        if len(samples) < MIN_PIECE_SECONDS * SAMPLE_RATE:
            return []
        tokens: list[Token] = []
        heard_to = 0.0
        for a, b in pieces(len(samples), PIECE_SECONDS, OVERLAP_SECONDS):
            offset = a / SAMPLE_RATE
            heard = model.recognize(samples[a:b], sample_rate=SAMPLE_RATE)
            found = [
                Token(text, offset + start, offset + end, math.exp(logprob))
                for text, start, end, logprob in zip(
                    heard.tokens or [],
                    heard.timestamps or [],
                    heard.end_timestamps or [],
                    heard.logprobs or [],
                    strict=True,
                )
            ]
            tokens = join(tokens, found, offset, heard_to) if a else found
            heard_to = b / SAMPLE_RATE
            if report and self.progress is not None:
                self.progress(b / len(samples))
        return words_from_tokens(tokens)

    def _free_memory(self) -> None:
        pass  # ONNX Runtime gives it back with the model
