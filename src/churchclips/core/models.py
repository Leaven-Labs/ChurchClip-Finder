"""Database tables. Media stays on disk: rows store paths and hashes, never audio or video."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from churchclips.core.database import Base


def _now() -> datetime:
    return datetime.now(UTC)


class Sermon(Base):
    """One sermon video, identified by the SHA-256 of its bytes."""

    __tablename__ = "sermons"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    source_path: Mapped[str] = mapped_column(Text)
    file_hash: Mapped[str] = mapped_column(String(64), unique=True)
    file_size: Mapped[int] = mapped_column(Integer)
    audio_path: Mapped[str | None] = mapped_column(Text)
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    transcripts: Mapped[list[Transcript]] = relationship(
        back_populates="sermon", cascade="all, delete-orphan", order_by="Transcript.id"
    )


class Transcript(Base):
    """A word-timed transcript of a sermon. The newest one (highest id) is current."""

    __tablename__ = "transcripts"

    id: Mapped[int] = mapped_column(primary_key=True)
    sermon_id: Mapped[int] = mapped_column(ForeignKey("sermons.id", ondelete="CASCADE"))
    engine: Mapped[str] = mapped_column(String(50))
    model: Mapped[str] = mapped_column(String(200))
    settings: Mapped[dict[str, Any]] = mapped_column(JSON)
    """Device, compute type, beam size, VAD and vocabulary prompt used."""
    language: Mapped[str | None] = mapped_column(String(20))
    words: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    """Each word: text, start, end, probability."""
    transcribe_seconds: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    sermon: Mapped[Sermon] = relationship(back_populates="transcripts")
    sentences: Mapped[list[Sentence]] = relationship(
        back_populates="transcript", cascade="all, delete-orphan", order_by="Sentence.index"
    )


class Sentence(Base):
    """A numbered sentence of a transcript (ROADMAP 4.2). Times are in seconds."""

    __tablename__ = "sentences"
    __table_args__ = (UniqueConstraint("transcript_id", "index"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    transcript_id: Mapped[int] = mapped_column(ForeignKey("transcripts.id", ondelete="CASCADE"))
    index: Mapped[int] = mapped_column(Integer)
    start: Mapped[float] = mapped_column(Float)
    end: Mapped[float] = mapped_column(Float)
    text: Mapped[str] = mapped_column(Text)
    pause_before: Mapped[float] = mapped_column(Float)
    pause_after: Mapped[float] = mapped_column(Float)
    first_word: Mapped[int] = mapped_column(Integer)
    """Index of the sentence's first word in the transcript's word list."""
    last_word: Mapped[int] = mapped_column(Integer)

    transcript: Mapped[Transcript] = relationship(back_populates="sentences")


class EvalRun(Base):
    """One ``churchclips eval`` run: which finder, with what settings, and how it scored."""

    __tablename__ = "eval_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finder: Mapped[str] = mapped_column(String(100))
    settings: Mapped[dict[str, Any]] = mapped_column(JSON)
    """Shown count, match threshold, clip lengths, model and prompt versions when used."""
    golden_dir: Mapped[str] = mapped_column(Text)
    sermons: Mapped[int] = mapped_column(Integer)
    """Golden sermons scored (skipped ones are in results)."""
    golden_clips: Mapped[int] = mapped_column(Integer)
    found: Mapped[int] = mapped_column(Integer)
    found_at_k: Mapped[float | None] = mapped_column(Float)
    results: Mapped[dict[str, Any]] = mapped_column(JSON)
    """Per sermon: counts, miss and surprise time ranges, or why it was skipped."""
    report_path: Mapped[str | None] = mapped_column(Text)
