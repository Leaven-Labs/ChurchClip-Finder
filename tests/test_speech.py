"""Parakeet, the choice of speech model, and the Speech settings page (no downloads)."""

from __future__ import annotations

import sys
import time
from itertools import pairwise
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

import churchclips.transcribe as transcribe_pkg
from churchclips.core.settings import Settings, TranscribeSettings, load_settings
from churchclips.transcribe import TranscriptionError, Word, get_transcriber, resolve_provider
from churchclips.transcribe.base import SAMPLE_RATE
from churchclips.transcribe.parakeet import (
    OVERLAP_SECONDS,
    PIECE_SECONDS,
    ParakeetTranscriber,
    pieces,
    trim_word_ends,
    words_from_tokens,
)
from churchclips.web.app import create_app
from churchclips.web.routes import speech


def token(text: str, start: float, duration: float = 0.08, confidence: float = 0.9):  # type: ignore[no-untyped-def]
    return SimpleNamespace(
        text=text, start=start, duration=duration, end=start + duration, confidence=confidence
    )


@pytest.fixture
def mac(monkeypatch: pytest.MonkeyPatch) -> None:
    """An Apple Silicon Mac with Parakeet installed and both models downloaded."""
    monkeypatch.setattr(transcribe_pkg, "is_apple_silicon", lambda: True)
    monkeypatch.setattr(transcribe_pkg, "parakeet_available", lambda: True)
    monkeypatch.setattr(speech, "parakeet_available", lambda: True)
    monkeypatch.setattr("churchclips.transcribe.parakeet.is_downloaded", lambda: True)
    monkeypatch.setattr("churchclips.transcribe.faster_whisper.is_downloaded", lambda _: True)


@pytest.fixture
def other_computer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transcribe_pkg, "is_apple_silicon", lambda: False)
    monkeypatch.setattr(transcribe_pkg, "parakeet_available", lambda: False)
    monkeypatch.setattr(speech, "parakeet_available", lambda: False)
    monkeypatch.setattr("churchclips.transcribe.faster_whisper.is_downloaded", lambda _: True)


# --- which engine ---------------------------------------------------------------------------


def test_auto_is_parakeet_on_apple_silicon(mac: None) -> None:
    assert resolve_provider(TranscribeSettings()) == "parakeet"
    assert isinstance(get_transcriber(TranscribeSettings()), ParakeetTranscriber)
    assert resolve_provider(TranscribeSettings(provider="faster_whisper")) == "faster_whisper"


def test_auto_is_whisper_for_other_languages(mac: None) -> None:
    assert resolve_provider(TranscribeSettings(language="es")) == "faster_whisper"
    with pytest.raises(TranscriptionError, match="English only"):
        get_transcriber(TranscribeSettings(provider="parakeet", language="es"))


def test_auto_is_whisper_elsewhere(other_computer: None) -> None:
    assert resolve_provider(TranscribeSettings()) == "faster_whisper"
    with pytest.raises(TranscriptionError, match="Apple Silicon"):
        get_transcriber(TranscribeSettings(provider="parakeet"))


# --- words and times ------------------------------------------------------------------------


def test_pieces_overlap_and_cover_everything() -> None:
    assert list(pieces(SAMPLE_RATE)) == [(0, SAMPLE_RATE)]
    whole = list(pieces(20 * 60 * SAMPLE_RATE))
    assert whole[0][0] == 0 and whole[-1][1] == 20 * 60 * SAMPLE_RATE
    for (_, end), (start, _) in pairwise(whole):
        assert end - start == OVERLAP_SECONDS * SAMPLE_RATE
    exact = list(pieces(PIECE_SECONDS * SAMPLE_RATE))
    assert exact == [(0, PIECE_SECONDS * SAMPLE_RATE)]


def test_word_pieces_become_words() -> None:
    tokens = [token("Gr", 1.0), token("ace", 1.08, confidence=0.4), token(".", 1.2),
              token(" And", 2.0), token(" ", 2.4)]  # fmt: skip
    words = words_from_tokens(tokens)
    assert [w.text for w in words] == [" Grace.", " And"]
    assert (words[0].start, round(words[0].end, 2), words[0].probability) == (1.0, 1.28, 0.4)


def test_words_end_where_the_voice_stops() -> None:
    frames = np.zeros(1000, dtype=bool)
    frames[100:150] = True  # voice from 1.0 to 1.5 s
    frames[300:400] = True
    words = [Word(" peace.", 1.1, 2.4), Word(" Now", 3.0, 3.6), Word(" then", 3.5, 4.0)]
    trimmed = trim_word_ends(words, frames)
    assert [(w.start, w.end) for w in trimmed] == [(1.1, 1.5), (3.0, 3.5), (3.5, 4.0)]


def test_a_word_without_detected_voice_keeps_its_end() -> None:
    [word] = trim_word_ends([Word(" hush", 1.0, 1.4)], np.zeros(500, dtype=bool))
    assert (word.start, word.end) == (1.0, 1.4)


def test_parakeet_transcribes_the_speech_and_reports_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = "churchclips.transcribe.parakeet"
    frames = np.zeros(401, dtype=bool)
    frames[100:300] = True
    monkeypatch.setattr(f"{base}.speech_span", lambda *_: (1.0, 3.0))
    monkeypatch.setattr(f"{base}.speech_frames", lambda _: frames)
    monkeypatch.setattr(f"{base}._free_memory", lambda: None)
    monkeypatch.setattr(ParakeetTranscriber, "_load", lambda self: "model")
    monkeypatch.setattr(ParakeetTranscriber, "_decoding", lambda self, model: "decoding")

    def words(self, model, decoding, samples, report):  # type: ignore[no-untyped-def]
        assert (model, decoding, len(samples)) == ("model", "decoding", 2 * SAMPLE_RATE)
        self.progress(1.0)
        return [Word(" Grace", 0.0, 1.0, 0.9), Word(" abounds.", 1.0, 2.0, 0.9)]

    monkeypatch.setattr(ParakeetTranscriber, "_words", words)
    transcriber = ParakeetTranscriber(TranscribeSettings(vocabulary=["Galilee", " "]))
    seen: list[float] = []
    transcriber.progress = seen.append
    result = transcriber.transcribe(np.zeros(4 * SAMPLE_RATE, np.float32))

    assert [(w.text, w.start, w.end) for w in result.words] == [
        (" Grace", 1.0, 2.0),
        (" abounds.", 2.0, 3.0),
    ]
    assert (result.engine, result.model) == ("parakeet", "parakeet-tdt-0.6b-v2")
    assert (result.settings["vocabulary"], result.settings["beam_size"]) == (["Galilee"], 5)
    assert seen == [1.0]


def test_silence_never_loads_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("churchclips.transcribe.parakeet.speech_span", lambda *_: None)
    result = ParakeetTranscriber(TranscribeSettings()).transcribe(np.zeros(16_000, np.float32))
    assert result.words == []


def test_a_failed_download_is_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    import huggingface_hub

    def offline(*_: object, **__: object) -> str:
        raise OSError("no route to host")

    monkeypatch.setattr("churchclips.transcribe.parakeet.is_downloaded", lambda: False)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", offline)
    with pytest.raises(TranscriptionError, match="couldn't be downloaded"):
        ParakeetTranscriber(TranscribeSettings()).download()


def test_parakeet_is_not_imported_by_loading_the_app() -> None:
    import subprocess

    code = (
        "import sys, churchclips.cli, churchclips.web.app, churchclips.transcribe.parakeet\n"
        "print([m for m in sys.modules if m.split('.')[0] in {'mlx', 'parakeet_mlx'}])"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


# --- the Speech page ------------------------------------------------------------------------


def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings), base_url="http://127.0.0.1")


def test_speech_page_offers_both_on_a_mac(settings: Settings, mac: None) -> None:
    page = client(settings).get("/settings/speech").text
    assert 'value="parakeet" checked' in page and 'value="faster_whisper"' in page
    assert page.count('href="/settings/speech"') == 2  # the tab and the sidebar
    assert "CC BY 4.0" in page and page.count("on this computer</span>") == 2
    assert "Speech model: Parakeet" in client(settings).get("/settings").text


def test_speech_page_offers_whisper_elsewhere(settings: Settings, other_computer: None) -> None:
    c = client(settings)
    page = c.get("/settings/speech").text
    assert 'value="faster_whisper" checked' in page and "Parakeet" not in page
    refused = c.post("/settings/speech", data={"provider": "parakeet"}).text
    assert "Not saved" in refused
    assert c.app.state.settings.transcribe.provider == "auto"  # type: ignore[attr-defined]


def test_saving_a_choice_and_names(settings: Settings, mac: None) -> None:
    c = client(settings)
    saved = c.post(
        "/settings/speech",
        data={
            "provider": "faster_whisper",
            "vocabulary": "Galilee\r\n  St.  Mark \n\nIsaiah, Galilee",
        },
    ).text
    assert "Saved." in saved and 'value="faster_whisper" checked' in saved
    for s in (load_settings(), c.app.state.settings):  # type: ignore[attr-defined]
        assert s.transcribe.provider == "faster_whisper"
        assert s.transcribe.vocabulary == ["Galilee", "St. Mark", "Isaiah"]


def test_download_button(settings: Settings, mac: None, monkeypatch: pytest.MonkeyPatch) -> None:
    here: list[bool] = []
    monkeypatch.setattr("churchclips.transcribe.parakeet.is_downloaded", lambda: bool(here))
    monkeypatch.setattr(ParakeetTranscriber, "download", lambda self: here.append(True))
    c = client(settings)
    assert "/settings/speech/download/parakeet" in c.get("/settings/speech").text
    c.post("/settings/speech/download/parakeet")
    for _ in range(200):
        job = c.app.state.jobs.find("speech", "parakeet")  # type: ignore[attr-defined]
        if job.status != "running":
            break
        time.sleep(0.02)
    assert job.status == "done" and "on this computer" in job.message
    assert "/settings/speech/download/parakeet" not in c.get("/settings/speech").text
