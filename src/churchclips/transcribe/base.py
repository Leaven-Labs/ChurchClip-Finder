"""The transcription provider interface, shared by every engine."""

from __future__ import annotations

import os
import platform
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np

from churchclips.core.settings import TranscribeSettings


class TranscriptionError(RuntimeError):
    """A transcription engine is unavailable or misconfigured."""


@dataclass(frozen=True)
class Word:
    """One transcribed word. ``text`` keeps Whisper's leading space; times are seconds."""

    text: str
    start: float
    end: float
    probability: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "start": self.start,
            "end": self.end,
            "probability": self.probability,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Word:
        return cls(
            text=data["text"],
            start=float(data["start"]),
            end=float(data["end"]),
            probability=data.get("probability"),
        )


@dataclass
class TranscriptionResult:
    words: list[Word]
    engine: str
    model: str
    language: str | None
    seconds: float
    """Wall-clock time spent transcribing, model load included."""
    settings: dict[str, Any] = field(default_factory=dict)
    """Everything that shaped the result: device, compute type, beam size, VAD, prompt."""


class Transcriber(Protocol):
    engine: str

    def transcribe(self, samples: np.ndarray) -> TranscriptionResult:
        """Transcribe 16 kHz mono float32 samples with word timings."""
        ...


def vocabulary_prompt(settings: TranscribeSettings) -> str | None:
    """The vocabulary list from config as Whisper's initial prompt, or None."""
    names = [v.strip() for v in settings.vocabulary if v.strip()]
    return ", ".join(names) + "." if names else None


SAMPLE_RATE = 16_000


def speech_span(samples: np.ndarray, min_silence_ms: int) -> tuple[float, float] | None:
    """First and last speech, in seconds, by Silero VAD (bundled with faster-whisper).

    None when there is no speech at all.
    """
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    chunks = get_speech_timestamps(samples, VadOptions(min_silence_duration_ms=min_silence_ms))
    if not chunks:
        return None
    return chunks[0]["start"] / SAMPLE_RATE, chunks[-1]["end"] / SAMPLE_RATE


def is_apple_silicon() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def _cuda_devices() -> int:
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count()
    except Exception:  # no CUDA runtime, or ctranslate2 built without it
        return 0


def resolve_device(device: str) -> str:
    """auto -> cuda with an NVIDIA GPU, mps (the Apple GPU) on Apple Silicon, else cpu."""
    if device != "auto":
        return device
    if _cuda_devices() > 0:
        return "cuda"
    return "mps" if is_apple_silicon() else "cpu"


def resolve_compute_type(compute_type: str, device: str) -> str:
    if compute_type != "auto":
        return compute_type
    return "int8" if device == "cpu" else "float16"


def resolve_cpu_threads(threads: int) -> int:
    """0 -> the Mac's performance cores (efficiency cores slow CTranslate2 down), else all."""
    if threads > 0:
        return threads
    if sys.platform == "darwin":
        try:
            out = subprocess.run(
                ["sysctl", "-n", "hw.perflevel0.physicalcpu"],
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            ).stdout.strip()
            if out.isdigit() and int(out) > 0:
                return int(out)
        except (OSError, subprocess.SubprocessError):
            pass
    return os.cpu_count() or 4
