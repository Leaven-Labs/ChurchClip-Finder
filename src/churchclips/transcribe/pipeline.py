"""``churchclips transcribe``: video -> audio -> word-timed transcript -> sentences -> SQLite.

Cached by the video's SHA-256: the same file is never transcribed twice unless forced.
Rows are written in one transaction after transcription succeeds, so a failed run leaves
nothing behind that looks finished.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select

from churchclips.core.database import make_engine, make_session_factory, upgrade_database
from churchclips.core.models import Sentence as SentenceRow
from churchclips.core.models import Sermon, Transcript
from churchclips.core.settings import Settings
from churchclips.ingest import (
    SAMPLE_RATE,
    extract_audio,
    file_sha256,
    find_ffmpeg,
    load_wav,
)
from churchclips.segment import split_sentences
from churchclips.transcribe import Transcriber, TranscriptionError, get_transcriber

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class TranscribeSummary:
    sermon_id: int
    transcript_id: int
    title: str
    file_hash: str
    cached: bool
    engine: str
    model: str
    duration_seconds: float | None
    words: int
    sentences: int
    longest_sentence: float
    transcribe_seconds: float


def audio_cache_path(settings: Settings, file_hash: str) -> Path:
    return settings.paths.data_dir / "audio" / f"{file_hash}.wav"


def _summary(sermon: Sermon, transcript: Transcript, *, cached: bool) -> TranscribeSummary:
    return TranscribeSummary(
        sermon_id=sermon.id,
        transcript_id=transcript.id,
        title=sermon.title,
        file_hash=sermon.file_hash,
        cached=cached,
        engine=transcript.engine,
        model=transcript.model,
        duration_seconds=sermon.duration_seconds,
        words=len(transcript.words),
        sentences=len(transcript.sentences),
        longest_sentence=max((s.end - s.start for s in transcript.sentences), default=0.0),
        transcribe_seconds=transcript.transcribe_seconds,
    )


def transcribe_video(
    settings: Settings,
    video: Path,
    *,
    force: bool = False,
    transcriber: Transcriber | None = None,
    progress: Callable[[str, float | None], None] | None = None,
) -> TranscribeSummary:
    """``progress`` (optional) is told each stage and, while transcribing, the share done."""

    def report(stage: str, share: float | None = None) -> None:
        if progress is not None:
            progress(stage, share)

    video = video.expanduser().resolve()
    if not video.is_file():
        raise TranscriptionError(f"Video not found: {video}")

    upgrade_database(settings)
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    try:
        log.info("Hashing %s", video.name)
        report("Reading the video")
        file_hash = file_sha256(video)

        with sessions() as session:
            sermon = session.scalars(select(Sermon).where(Sermon.file_hash == file_hash)).first()
            if sermon is not None and sermon.transcripts and not force:
                if sermon.source_path != str(video):
                    sermon.source_path = str(video)
                    session.commit()
                return _summary(sermon, sermon.transcripts[-1], cached=True)

        # Fail early on a bad engine setting, before minutes of audio work.
        transcriber = transcriber or get_transcriber(settings.transcribe)

        timings: dict[str, float] = {}
        audio = audio_cache_path(settings, file_hash)
        step = time.perf_counter()
        if not audio.is_file():
            log.info("Extracting audio to 16 kHz mono WAV")
            report("Extracting the audio")
            extract_audio(video, audio, find_ffmpeg(settings))
        samples = load_wav(audio)
        duration = len(samples) / SAMPLE_RATE
        timings["audio"] = time.perf_counter() - step

        log.info(
            "Transcribing %.1f min of audio with %s (%s)",
            duration / 60,
            transcriber.engine,
            getattr(transcriber, "model_name", settings.transcribe.model),
        )
        needs_download = getattr(transcriber, "needs_download", None)
        downloading = needs_download is not None and needs_download()
        if downloading:
            size = transcriber.download_gb  # type: ignore[attr-defined]
            report(f"Downloading the speech model ({size} GB, the first time only)")
            download = getattr(transcriber, "download", None)
            if download is not None:
                # Kept apart from the transcribing time: a download is not speech work.
                step = time.perf_counter()
                try:
                    download()
                except TranscriptionError:
                    raise
                except Exception as exc:
                    raise TranscriptionError(
                        f"The speech model ({size} GB) couldn't be downloaded. Check the "
                        f"internet connection and the free disk space, then try again. ({exc})"
                    ) from exc
                timings["download"] = time.perf_counter() - step
        report("Transcribing", 0.0)
        if hasattr(transcriber, "progress"):
            transcriber.progress = lambda share: report("Transcribing", share)  # type: ignore[attr-defined]
        step = time.perf_counter()
        result = transcriber.transcribe(samples)
        # A transcriber that can't say whether it needs a download may have spent part of
        # this time downloading, so its clock time would not be speech work.
        if needs_download is not None:
            timings["transcribe"] = time.perf_counter() - step
        if not result.words:
            raise TranscriptionError(f"No speech was found in {video.name}.")
        sentences = split_sentences(result.words, audio_seconds=duration)

        with sessions.begin() as session:
            sermon = session.scalars(select(Sermon).where(Sermon.file_hash == file_hash)).first()
            if sermon is None:
                sermon = Sermon(file_hash=file_hash, title=video.stem)
                session.add(sermon)
            sermon.source_path = str(video)
            sermon.file_size = video.stat().st_size
            sermon.audio_path = str(audio)
            sermon.duration_seconds = duration
            transcript = Transcript(
                engine=result.engine,
                model=result.model,
                settings=result.settings,
                language=result.language,
                words=[w.to_dict() for w in result.words],
                transcribe_seconds=round(result.seconds, 2),
                timings={k: round(v, 2) for k, v in timings.items()},
                sentences=[
                    SentenceRow(
                        index=s.index,
                        start=s.start,
                        end=s.end,
                        text=s.text,
                        pause_before=s.pause_before,
                        pause_after=s.pause_after,
                        first_word=s.first_word,
                        last_word=s.last_word,
                    )
                    for s in sentences
                ],
            )
            sermon.transcripts.append(transcript)
            session.flush()
            return _summary(sermon, transcript, cached=False)
    finally:
        engine.dispose()
