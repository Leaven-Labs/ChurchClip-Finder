"""Transcription providers: an interface plus Parakeet, faster-whisper and mlx-whisper.

Parakeet (the default for English where it is installed) and mlx-whisper are optional extras,
imported only by ``get_transcriber``. Parakeet runs through MLX on Apple Silicon and through
ONNX Runtime on other computers; mlx-whisper needs Apple Silicon.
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
    """Is Parakeet installed, in the version for this computer?"""
    return find_spec("parakeet_mlx" if is_apple_silicon() else "onnx_asr") is not None


def parakeet_favors_names() -> bool:
    """Can Parakeet use the vocabulary here? Only the Apple Silicon version can."""
    return is_apple_silicon()


def resolve_provider(settings: TranscribeSettings) -> str:
    """The engine ``auto`` means here. Parakeet understands English only, and where it can't
    use a list of names, someone who listed some gets Whisper, which can."""
    if settings.provider != "auto":
        return settings.provider
    suits = settings.language == "en" and (parakeet_favors_names() or not settings.vocabulary)
    return "parakeet" if suits and parakeet_available() else "faster_whisper"


def get_transcriber(settings: TranscribeSettings) -> Transcriber:
    provider = resolve_provider(settings)
    if provider == "parakeet":
        if not parakeet_available():
            raise TranscriptionError(
                "Parakeet is not installed. Install the extra (uv sync --extra parakeet) or "
                "choose Whisper (transcribe.provider = 'faster_whisper')."
            )
        if settings.language != "en":
            raise TranscriptionError(
                "Parakeet understands English only. Choose Whisper for "
                f"transcribe.language = {settings.language!r}."
            )
        if not is_apple_silicon():
            from churchclips.transcribe.parakeet_onnx import ParakeetOnnxTranscriber

            return ParakeetOnnxTranscriber(settings)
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
    "parakeet_favors_names",
    "resolve_provider",
]
