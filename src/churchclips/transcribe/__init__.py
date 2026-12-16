"""Transcription providers: an interface plus Parakeet, faster-whisper and mlx-whisper.

Parakeet (the default on Apple Silicon) and mlx-whisper are optional extras, imported only
by ``get_transcriber``, only on such a Mac. faster-whisper is the default everywhere else.
"""

from __future__ import annotations

from importlib.util import find_spec

from churchclips.core.settings import TranscribeSettings
from churchclips.transcribe.base import (
    Transcriber,
    TranscriptionError,
    TranscriptionResult,
    Word,
    is_apple_silicon,
)


def parakeet_available() -> bool:
    return is_apple_silicon() and find_spec("parakeet_mlx") is not None


def resolve_provider(settings: TranscribeSettings) -> str:
    """The engine ``auto`` means here. Parakeet understands English only."""
    if settings.provider != "auto":
        return settings.provider
    english = settings.language == "en"
    return "parakeet" if english and parakeet_available() else "faster_whisper"


def get_transcriber(settings: TranscribeSettings) -> Transcriber:
    provider = resolve_provider(settings)
    if provider == "parakeet":
        if not is_apple_silicon():
            raise TranscriptionError(
                "Parakeet needs an Apple Silicon Mac. Choose Whisper "
                "(transcribe.provider = 'faster_whisper') on this machine."
            )
        if settings.language != "en":
            raise TranscriptionError(
                "Parakeet understands English only. Choose Whisper for "
                f"transcribe.language = {settings.language!r}."
            )
        from churchclips.transcribe.parakeet import ParakeetTranscriber

        return ParakeetTranscriber(settings)
    if provider == "mlx_whisper":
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
    "parakeet_available",
    "resolve_provider",
]
