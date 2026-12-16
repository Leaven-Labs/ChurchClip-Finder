from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace
from typing import Any, ClassVar

import numpy as np
import pytest

import churchclips.transcribe as transcribe_pkg
from churchclips.core.settings import TranscribeSettings
from churchclips.transcribe import TranscriptionError, Word, get_transcriber
from churchclips.transcribe.base import (
    resolve_compute_type,
    resolve_cpu_threads,
    resolve_device,
    vocabulary_prompt,
)
from churchclips.transcribe.faster_whisper import FasterWhisperTranscriber


def test_defaults_follow_the_m0_spike() -> None:
    s = TranscribeSettings()
    assert (s.provider, s.model, s.device, s.beam_size) == (
        "auto",
        "large-v3-turbo",
        "auto",
        5,
    )
    assert s.nonspeech == "trim_ends"


def test_auto_device(monkeypatch: pytest.MonkeyPatch) -> None:
    base = "churchclips.transcribe.base"
    monkeypatch.setattr(f"{base}._cuda_devices", lambda: 0)
    monkeypatch.setattr(f"{base}.is_apple_silicon", lambda: False)
    assert resolve_device("auto") == "cpu"
    monkeypatch.setattr(f"{base}.is_apple_silicon", lambda: True)
    assert resolve_device("auto") == "mps"
    monkeypatch.setattr(f"{base}._cuda_devices", lambda: 1)
    assert resolve_device("auto") == "cuda"
    assert resolve_device("cpu") == "cpu"


@pytest.mark.parametrize(
    ("compute", "device", "expected"),
    [
        ("auto", "cpu", "int8"),
        ("auto", "cuda", "float16"),
        ("auto", "mps", "float16"),
        ("int8_float16", "cuda", "int8_float16"),
    ],
)
def test_compute_type(compute: str, device: str, expected: str) -> None:
    assert resolve_compute_type(compute, device) == expected


def test_cpu_threads() -> None:
    assert resolve_cpu_threads(3) == 3
    assert resolve_cpu_threads(0) >= 1


def test_vocabulary_prompt() -> None:
    assert vocabulary_prompt(TranscribeSettings()) is None
    s = TranscribeSettings(vocabulary=["Galilee", " Isaiah ", ""])
    assert vocabulary_prompt(s) == "Galilee, Isaiah."


class FakeWhisperModel:
    """Stands in for faster_whisper.WhisperModel: no model download."""

    created: ClassVar[dict[str, Any]] = {}
    called: ClassVar[dict[str, Any]] = {}

    def __init__(self, model: str, **kwargs: Any) -> None:
        FakeWhisperModel.created = {"model": model, **kwargs}

    def transcribe(self, audio: np.ndarray, **kwargs: Any) -> tuple[Any, Any]:
        FakeWhisperModel.called = {"samples": len(audio), **kwargs}
        w = SimpleNamespace
        segments = iter(
            [
                w(words=[w(word=" Grace", start=0.5, end=0.9, probability=0.9)]),
                w(words=None),
                w(
                    words=[
                        w(word=" ", start=1.0, end=1.0, probability=0.1),
                        w(word=" abounds.", start=1.0, end=1.6, probability=0.8),
                    ]
                ),
            ]
        )
        return segments, SimpleNamespace(language="en")


@pytest.fixture
def fake_model(monkeypatch: pytest.MonkeyPatch) -> type[FakeWhisperModel]:
    import faster_whisper

    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeWhisperModel)
    FakeWhisperModel.called = {}
    return FakeWhisperModel


def stub_span(monkeypatch: pytest.MonkeyPatch, span: tuple[float, float] | None) -> None:
    monkeypatch.setattr("churchclips.transcribe.faster_whisper.speech_span", lambda *_: span)


def test_faster_whisper_call(
    fake_model: type[FakeWhisperModel], monkeypatch: pytest.MonkeyPatch
) -> None:
    stub_span(monkeypatch, (0.4, 1.8))
    settings = TranscribeSettings(device="cpu", cpu_threads=4, vocabulary=["Galilee"])
    result = FasterWhisperTranscriber(settings).transcribe(np.zeros(16_000, np.float32))

    assert fake_model.created == {
        "model": "large-v3-turbo",
        "device": "cpu",
        "compute_type": "int8",
        "cpu_threads": 4,
    }
    called = fake_model.called
    assert called["samples"] == 16_000
    assert called["beam_size"] == 5
    assert called["word_timestamps"] is True
    assert called["initial_prompt"] == "Galilee."
    assert called["language"] == "en"
    # trim_ends: only the span from first to last speech, times on the original timeline.
    assert called["clip_timestamps"] == [0.4, 1.8]
    assert "vad_filter" not in called

    assert result.words == [
        Word(" Grace", 0.5, 0.9, 0.9),
        Word(" abounds.", 1.0, 1.6, 0.8),
    ]
    assert (result.engine, result.model, result.language) == (
        "faster_whisper",
        "large-v3-turbo",
        "en",
    )
    assert result.settings["compute_type"] == "int8"
    assert result.settings["initial_prompt"] == "Galilee."
    assert result.settings["speech_span"] == [0.4, 1.8]


def test_faster_whisper_full_vad(fake_model: type[FakeWhisperModel]) -> None:
    settings = TranscribeSettings(device="cpu", nonspeech="vad", vad_min_silence_ms=500)
    FasterWhisperTranscriber(settings).transcribe(np.zeros(16_000, np.float32))
    assert fake_model.called["vad_filter"] is True
    assert fake_model.called["vad_parameters"] == {"min_silence_duration_ms": 500}
    assert "clip_timestamps" not in fake_model.called


def test_faster_whisper_without_nonspeech_handling(fake_model: type[FakeWhisperModel]) -> None:
    settings = TranscribeSettings(device="cpu", nonspeech="off")
    FasterWhisperTranscriber(settings).transcribe(np.zeros(16_000, np.float32))
    assert "vad_filter" not in fake_model.called
    assert "clip_timestamps" not in fake_model.called


def test_no_speech_gives_no_words(
    fake_model: type[FakeWhisperModel], monkeypatch: pytest.MonkeyPatch
) -> None:
    stub_span(monkeypatch, None)
    result = FasterWhisperTranscriber(TranscribeSettings(device="cpu")).transcribe(
        np.zeros(16_000, np.float32)
    )
    assert result.words == []
    assert fake_model.called == {}


class BrokenGpuModel(FakeWhisperModel):
    """Fails while transcribing on the Apple GPU, as CTranslate2 can."""

    def transcribe(self, audio: np.ndarray, **kwargs: Any) -> tuple[Any, Any]:
        if FakeWhisperModel.created["device"] == "mps":
            raise IndexError("vector")
        return super().transcribe(audio, **kwargs)


def test_auto_falls_back_to_the_cpu_when_the_apple_gpu_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import faster_whisper

    monkeypatch.setattr(faster_whisper, "WhisperModel", BrokenGpuModel)
    monkeypatch.setattr("churchclips.transcribe.faster_whisper.resolve_device", lambda _: "mps")
    stub_span(monkeypatch, (0.4, 1.8))
    samples = np.zeros(32_000, np.float32)

    result = FasterWhisperTranscriber(TranscribeSettings()).transcribe(samples)
    assert [w.text for w in result.words] == [" Grace", " abounds."]
    assert (result.settings["device"], result.settings["compute_type"]) == ("cpu", "int8")

    # Asked for by name, the failure is reported instead of hidden.
    with pytest.raises(IndexError):
        FasterWhisperTranscriber(TranscribeSettings(device="mps")).transcribe(samples)


def test_speech_span_of_silence_is_none() -> None:
    from churchclips.transcribe.base import speech_span

    assert speech_span(np.zeros(32_000, np.float32), 2000) is None


def test_word_round_trips_through_dict() -> None:
    word = Word(" Amen.", 1.25, 1.5, 0.75)
    assert Word.from_dict(word.to_dict()) == word


def test_mlx_refused_off_apple_silicon(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transcribe_pkg, "is_apple_silicon", lambda: False)
    with pytest.raises(TranscriptionError, match="Apple Silicon"):
        get_transcriber(TranscribeSettings(provider="mlx_whisper"))
    with pytest.raises(TranscriptionError, match="mps"):
        get_transcriber(TranscribeSettings(provider="faster_whisper", device="mps"))


def test_faster_whisper_by_name() -> None:
    settings = TranscribeSettings(provider="faster_whisper", device="cpu")
    assert isinstance(get_transcriber(settings), FasterWhisperTranscriber)


def test_mlx_repo_names() -> None:
    from churchclips.transcribe.mlx_whisper import mlx_repo

    assert mlx_repo("large-v3-turbo") == "mlx-community/whisper-large-v3-turbo"
    assert mlx_repo("someone/custom-mlx") == "someone/custom-mlx"
    with pytest.raises(TranscriptionError):
        mlx_repo("tiny-ish")


def test_mlx_is_never_imported_by_default() -> None:
    """Loading the CLI and the default transcriber must not import mlx (Mac-only)."""
    code = (
        "import sys\n"
        "import churchclips.cli\n"
        "from churchclips.core.settings import TranscribeSettings\n"
        "from churchclips.transcribe import get_transcriber\n"
        "from churchclips.transcribe.pipeline import transcribe_video\n"
        "get_transcriber(TranscribeSettings(device='cpu'))\n"
        "bad = sorted(m for m in sys.modules if m.split('.')[0] in {'mlx', 'mlx_whisper'}"
        " or m == 'churchclips.transcribe.mlx_whisper')\n"
        "print(','.join(bad))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout.strip()
    assert out == ""
