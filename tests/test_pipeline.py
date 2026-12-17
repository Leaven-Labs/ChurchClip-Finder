from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import func, select
from typer.testing import CliRunner

from churchclips.cli import app
from churchclips.core.database import make_engine, make_session_factory
from churchclips.core.models import Sentence, Sermon, Transcript
from churchclips.core.settings import Settings
from churchclips.transcribe import TranscriptionError, TranscriptionResult, Word, pipeline
from churchclips.transcribe.pipeline import audio_cache_path, transcribe_video
from tests.helpers import write_wav

WORDS = [
    Word(" Grace", 1.0, 1.4, 0.9),
    Word(" abounds.", 1.5, 2.0, 0.9),
    Word(" Amen.", 3.0, 3.4, 0.9),
]


class FakeTranscriber:
    engine = "fake"

    def __init__(self, words: list[Word] = WORDS, fail: bool = False) -> None:
        self.words = words
        self.fail = fail
        self.calls = 0

    def transcribe(self, samples: np.ndarray) -> TranscriptionResult:
        self.calls += 1
        if self.fail:
            raise TranscriptionError("engine blew up")
        return TranscriptionResult(
            words=list(self.words),
            engine=self.engine,
            model="fake-model",
            language="en",
            seconds=1.5,
            settings={"beam_size": 5},
        )


@pytest.fixture
def video(tmp_path: Path) -> Path:
    path = tmp_path / "videos" / "2026-01-04 Epiphany.mp4"
    path.parent.mkdir()
    path.write_bytes(b"pretend video bytes")
    return path


@pytest.fixture
def extractions(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Stub ffmpeg: write a 5-second WAV and record each extraction."""
    calls: list[Path] = []

    def fake_extract(video: Path, dest: Path, ffmpeg: Path) -> Path:
        calls.append(video)
        return write_wav(dest, 5.0)

    monkeypatch.setattr(pipeline, "extract_audio", fake_extract)
    monkeypatch.setattr(pipeline, "find_ffmpeg", lambda _settings: Path("ffmpeg"))
    return calls


def count(settings: Settings, model: type) -> int:
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            return session.scalar(select(func.count()).select_from(model)) or 0
    finally:
        engine.dispose()


def test_transcribes_and_stores_sentences(
    settings: Settings, video: Path, extractions: list[Path]
) -> None:
    fake = FakeTranscriber()
    summary = transcribe_video(settings, video, transcriber=fake)

    assert not summary.cached
    assert (summary.title, summary.words, summary.sentences) == ("2026-01-04 Epiphany", 3, 2)
    assert summary.duration_seconds == pytest.approx(5.0)
    assert extractions == [video.resolve()]

    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            sermon = session.scalars(select(Sermon)).one()
            assert sermon.source_path == str(video.resolve())
            assert len(sermon.file_hash) == 64
            assert Path(sermon.audio_path or "") == audio_cache_path(settings, sermon.file_hash)
            transcript = sermon.transcripts[0]
            assert transcript.words[1] == {
                "text": " abounds.",
                "start": 1.5,
                "end": 2.0,
                "probability": 0.9,
            }
            assert transcript.settings == {"beam_size": 5}
            assert [(s.index, s.text) for s in transcript.sentences] == [
                (0, "Grace abounds."),
                (1, "Amen."),
            ]
            last = transcript.sentences[-1]
            assert last.pause_before == pytest.approx(1.0)
            assert last.pause_after == pytest.approx(1.6)
            assert (last.first_word, last.last_word) == (2, 2)
    finally:
        engine.dispose()


def test_same_file_is_not_transcribed_twice(
    settings: Settings, video: Path, extractions: list[Path], tmp_path: Path
) -> None:
    fake = FakeTranscriber()
    first = transcribe_video(settings, video, transcriber=fake)

    # Same bytes under a new name and folder: still a cache hit, and the path is updated.
    moved = tmp_path / "elsewhere" / "renamed.mov"
    moved.parent.mkdir()
    video.rename(moved)
    second = transcribe_video(settings, moved, transcriber=fake)

    assert second.cached
    assert second.transcript_id == first.transcript_id
    assert fake.calls == 1
    assert len(extractions) == 1
    assert count(settings, Sermon) == 1
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            assert session.scalars(select(Sermon)).one().source_path == str(moved.resolve())
    finally:
        engine.dispose()


def test_force_transcribes_again_and_reuses_audio(
    settings: Settings, video: Path, extractions: list[Path]
) -> None:
    fake = FakeTranscriber()
    first = transcribe_video(settings, video, transcriber=fake)
    again = transcribe_video(settings, video, transcriber=fake, force=True)

    assert not again.cached
    assert again.transcript_id != first.transcript_id
    assert fake.calls == 2
    assert len(extractions) == 1  # audio is cached by hash
    assert (count(settings, Sermon), count(settings, Transcript)) == (1, 2)
    assert count(settings, Sentence) == 4


@pytest.mark.parametrize("fake", [FakeTranscriber(fail=True), FakeTranscriber(words=[])])
def test_failed_run_stores_nothing(
    settings: Settings, video: Path, extractions: list[Path], fake: FakeTranscriber
) -> None:
    with pytest.raises(TranscriptionError):
        transcribe_video(settings, video, transcriber=fake)
    assert (count(settings, Sermon), count(settings, Transcript), count(settings, Sentence)) == (
        0,
        0,
        0,
    )


def test_missing_video(settings: Settings, tmp_path: Path) -> None:
    with pytest.raises(TranscriptionError, match="not found"):
        transcribe_video(settings, tmp_path / "missing.mp4", transcriber=FakeTranscriber())


def test_cli_transcribe(
    video: Path,
    extractions: list[Path],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    fake = FakeTranscriber()
    monkeypatch.setattr(pipeline, "get_transcriber", lambda _settings: fake)
    runner = CliRunner()

    result = runner.invoke(app, ["transcribe", str(video)])
    assert result.exit_code == 0, result.output
    assert "Sermon 1: 2026-01-04 Epiphany (transcribed)" in result.output
    assert "sentences   2" in result.output
    assert (tmp_path / "data" / "churchclips.db").is_file()

    result = runner.invoke(app, ["transcribe", str(video)])
    assert result.exit_code == 0, result.output
    assert "cached" in result.output
    assert fake.calls == 1


def test_cli_transcribe_reports_errors(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["transcribe", str(tmp_path / "missing.mp4")])
    assert result.exit_code == 1
    assert "Video not found" in result.output


class DownloadingTranscriber(FakeTranscriber):
    download_gb = 0.1

    def __init__(self, needed: bool) -> None:
        super().__init__()
        self.needed = needed
        self.order: list[str] = []

    def needs_download(self) -> bool:
        return self.needed

    def download(self) -> None:
        self.order.append("download")
        time.sleep(0.05)

    def transcribe(self, samples: np.ndarray) -> TranscriptionResult:
        self.order.append("transcribe")
        return super().transcribe(samples)


def stored_timings(settings: Settings) -> dict:  # type: ignore[type-arg]
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            return session.scalars(select(Transcript)).one().timings
    finally:
        engine.dispose()


def test_download_is_timed_apart_and_runs_first(
    settings: Settings, video: Path, extractions: list[Path]
) -> None:
    fake = DownloadingTranscriber(needed=True)
    transcribe_video(settings, video, transcriber=fake)
    assert fake.order == ["download", "transcribe"]
    timings = stored_timings(settings)
    assert set(timings) == {"audio", "download", "transcribe"}
    assert timings["download"] >= 0.05


def test_no_download_key_when_the_model_is_there(
    settings: Settings, video: Path, extractions: list[Path]
) -> None:
    fake = DownloadingTranscriber(needed=False)
    transcribe_video(settings, video, transcriber=fake)
    assert fake.order == ["transcribe"]
    assert set(stored_timings(settings)) == {"audio", "transcribe"}


def test_transcriber_that_cannot_say_has_no_transcribe_time(
    settings: Settings, video: Path, extractions: list[Path]
) -> None:
    transcribe_video(settings, video, transcriber=FakeTranscriber())
    assert set(stored_timings(settings)) == {"audio"}


def test_failed_download_says_so(settings: Settings, video: Path, extractions: list[Path]) -> None:
    class Offline(DownloadingTranscriber):
        def download(self) -> None:
            raise OSError("no network")

    with pytest.raises(TranscriptionError, match="couldn't be downloaded"):
        transcribe_video(settings, video, transcriber=Offline(needed=True))
