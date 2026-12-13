"""Transcription providers: an interface plus faster-whisper (default) and mlx-whisper.

mlx-whisper is an optional extra for Apple Silicon and is imported only by
``get_transcriber`` when the config asks for it on such a Mac.
"""

from __future__ import annotations

import platform
import sys

from churchclips.core.settings import TranscribeSettings
from churchclips.transcribe.base import (
    Transcriber,
    TranscriptionError,
    TranscriptionResult,
    Word,
)


def is_apple_silicon() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def get_transcriber(settings: TranscribeSettings) -> Transcriber:
    if settings.provider == "mlx_whisper":
        if not is_apple_silicon():
            raise TranscriptionError(
                "transcribe.provider = 'mlx_whisper' needs an Apple Silicon Mac. "
                "Use 'faster_whisper' on this machine."
            )
        from churchclips.transcribe.mlx_whisper import MlxWhisperTranscriber

        return MlxWhisperTranscriber(settings)
    if settings.device == "mps" and not is_apple_silicon():
        raise TranscriptionError("transcribe.device = 'mps' needs an Apple Silicon Mac.")
    from churchclips.transcribe.faster_whisper import FasterWhisperTranscriber

    return FasterWhisperTranscriber(settings)


__all__ = [
    "Transcriber",
    "TranscriptionError",
    "TranscriptionResult",
    "Word",
    "get_transcriber",
    "is_apple_silicon",
]
