"""Database tables. Media stays on disk: rows store paths and hashes, never audio or video."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from churchclips.core.database import Base


def _now() -> datetime:
    return datetime.now(UTC)


class Sermon(Base):
    """One sermon video, identified by the SHA-256 of its bytes."""

    __tablename__ = "sermons"
    # A removed sermon's id is never given to a new one, so a page left open can't act on a
    # newer sermon. A migration that rebuilds this table must ask for this again.
    __table_args__ = {"sqlite_autoincrement": True}  # noqa: RUF012

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    source_path: Mapped[str] = mapped_column(Text)
    file_hash: Mapped[str] = mapped_column(String(64), unique=True)
    file_size: Mapped[int] = mapped_column(Integer)
    audio_path: Mapped[str | None] = mapped_column(Text)
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    video_codec: Mapped[str | None] = mapped_column(String(50))
    """Read with ffprobe the first time the review page opens."""
    proxy_path: Mapped[str | None] = mapped_column(Text)
    """A 720p H.264 copy for browsers, made only when the original won't play in one."""
    last_crop_x: Mapped[float | None] = mapped_column(Float)
    """Where the 9:16 crop was last placed for this sermon (0 = left, 1 = right). Read only
    when ``last_framing`` is empty, for sermons framed before framing had a shape and zoom."""
    last_framing: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """The framing last chosen for a clip of this sermon; a new clip starts from it."""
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
    timings: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """Clock seconds per step: audio, download (only if one happened), transcribe."""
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


class Run(Base):
    """One run of the LLM finder on one transcript. A failed run keeps only this row."""

    __tablename__ = "runs"
    # Never reused, as for sermons and clips. A migration that rebuilds it must ask again.
    __table_args__ = {"sqlite_autoincrement": True}  # noqa: RUF012

    id: Mapped[int] = mapped_column(primary_key=True)
    sermon_id: Mapped[int] = mapped_column(ForeignKey("sermons.id", ondelete="CASCADE"))
    transcript_id: Mapped[int] = mapped_column(ForeignKey("transcripts.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(50))
    model: Mapped[str] = mapped_column(String(200))
    answered_by: Mapped[list[str]] = mapped_column(JSON)
    """Models that answered; differs from ``model`` when a refusal fallback ran."""
    prompt_versions: Mapped[dict[str, str]] = mapped_column(JSON)
    settings: Mapped[dict[str, Any]] = mapped_column(JSON)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    reasoning_tokens: Mapped[int] = mapped_column(Integer, default=0)
    calls: Mapped[int] = mapped_column(Integer, default=0)
    estimated_cost: Mapped[float | None] = mapped_column(Float)
    """US dollars from the prices in config; None when the model has no price."""
    status: Mapped[str] = mapped_column(String(20))
    """succeeded or failed."""
    error: Mapped[str | None] = mapped_column(Text)
    seconds: Mapped[float | None] = mapped_column(Float)
    timings: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """Clock seconds per finished step: map, candidates, checks, choose."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    sermon: Mapped[Sermon] = relationship()
    sermon_map: Mapped[SermonMapRow | None] = relationship(
        back_populates="run", cascade="all, delete-orphan", uselist=False
    )
    candidates: Mapped[list[CandidateRow]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="CandidateRow.start_index"
    )


class SermonMapRow(Base):
    __tablename__ = "sermon_maps"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), unique=True)
    big_idea: Mapped[str] = mapped_column(Text)
    points: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    stories: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    setups: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    excluded: Mapped[list[dict[str, Any]]] = mapped_column(JSON)

    run: Mapped[Run] = relationship(back_populates="sermon_map")


class CandidateRow(Base):
    """A candidate clip: a sentence range, with times and text from the transcript."""

    __tablename__ = "candidates"
    # A removed clip's id is never given to a new one, so a card left open can't act on
    # another clip. A migration that rebuilds this table must ask for this again.
    __table_args__ = {"sqlite_autoincrement": True}  # noqa: RUF012

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    start_index: Mapped[int] = mapped_column(Integer)
    end_index: Mapped[int] = mapped_column(Integer)
    start_time: Mapped[float | None] = mapped_column(Float)
    """Cut point (ROADMAP 4.7). None when the model's indices were invalid."""
    end_time: Mapped[float | None] = mapped_column(Float)
    text: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(30))
    idea: Mapped[str] = mapped_column(Text)
    why: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    scores: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """standalone, hook, payoff and the weighted total."""
    gist: Mapped[str | None] = mapped_column(Text)
    misread_risk: Mapped[str | None] = mapped_column(String(10))
    misread_reason: Mapped[str | None] = mapped_column(Text)
    consistent: Mapped[bool | None] = mapped_column()
    consistency_reason: Mapped[str | None] = mapped_column(Text)
    flags: Mapped[list[str]] = mapped_column(JSON)
    failed_check: Mapped[str | None] = mapped_column(Text)
    """Validator rejection (ROADMAP 4.5)."""
    left_out: Mapped[str | None] = mapped_column(Text)
    """Passed the checks but not shown: cold read, consistency, duplicate or ranking."""
    rank: Mapped[int | None] = mapped_column(Integer)
    """1 = best; None when not shown."""
    status: Mapped[str] = mapped_column(String(20), default="proposed")
    """proposed, approved or rejected (by a person, M4)."""
    decision_reason: Mapped[str | None] = mapped_column(Text)
    edited_start_index: Mapped[int | None] = mapped_column(Integer)
    edited_end_index: Mapped[int | None] = mapped_column(Integer)
    made_by: Mapped[str] = mapped_column(String(10), default="finder", server_default="finder")
    """finder, or person for a clip a person made from a range of sentences."""
    reread: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """A cold read of the clip's own text, made when a person asks for one."""
    crop_x: Mapped[float | None] = mapped_column(Float)
    """Horizontal center of the 9:16 crop, 0 (left) to 1 (right)."""
    caption_words: Mapped[list[str] | None] = mapped_column(JSON)
    """A person's corrections of misheard words: one entry per transcript word."""
    caption_range: Mapped[list[int] | None] = mapped_column(JSON)
    """The first and last sentence ``caption_words`` was made for. The corrections are used
    only while the clip has exactly these sentences; otherwise they are kept, unused."""
    title_override: Mapped[str | None] = mapped_column(Text)
    """The title a person chose for the vertical clip."""
    follow_preacher: Mapped[bool | None] = mapped_column()
    """Per-clip choice to follow the preacher; None means the setting's default."""
    show_captions: Mapped[bool | None] = mapped_column()
    show_title: Mapped[bool | None] = mapped_column()
    """Per-clip choices to draw the captions and the title; None means the setting's default."""
    track: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """The tracked window path and what it was computed for (times, crop start)."""
    override: Mapped[list[dict[str, str]] | None] = mapped_column(JSON)
    """Problems a person chose to overrule when approving: entries of code and message."""
    framing: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """Shape, zoom and window position for its share-ready clip; empty means the sermon's
    last framing (or ``crop_x``, for clips framed before framing had a shape)."""
    look: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """The look its captions are drawn in: a base look and this clip's own tweaks. Empty
    means the church's default look."""
    made_from: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    """The share-ready file last made from it, and a fingerprint of what that file was made
    from, so the page can tell when it is out of date."""

    run: Mapped[Run] = relationship(back_populates="candidates")


class LookRow(Base):
    """A look the church saved: how captions, titles and end cards are drawn."""

    __tablename__ = "looks"
    __table_args__ = {"sqlite_autoincrement": True}  # noqa: RUF012

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40), unique=True)
    style: Mapped[dict[str, Any]] = mapped_column(JSON)
    """The look's choices (see ``vertical.looks.Look``)."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class UploadRow(Base):
    """A video a person confirmed for YouTube, and what became of it. Never a sign-in, nor
    the address it is uploaded to, which works like a key."""

    __tablename__ = "uploads"
    __table_args__ = {"sqlite_autoincrement": True}  # noqa: RUF012

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    """clip or sermon."""
    sermon_id: Mapped[int] = mapped_column(ForeignKey("sermons.id", ondelete="CASCADE"))
    candidate_id: Mapped[int | None] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE")
    )
    channel_id: Mapped[str] = mapped_column(String(60))
    channel_title: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    visibility: Mapped[str] = mapped_column(String(10))
    """private, unlisted, public or scheduled."""
    publish_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """When YouTube makes a scheduled video public, in UTC."""
    made_for_kids: Mapped[bool] = mapped_column()
    file_name: Mapped[str] = mapped_column(Text)
    file_size: Mapped[int] = mapped_column(BigInteger)
    file_mtime_ns: Mapped[int] = mapped_column(BigInteger)
    """With the size, what the file was when the person confirmed it."""
    fingerprint: Mapped[str | None] = mapped_column(String(64))
    """What the clip's file was made from (see ``CandidateRow.made_from``)."""
    thumbnail: Mapped[str | None] = mapped_column(String(70))
    """The picture sent with a full sermon: its file name in the app's thumbnails folder."""
    status: Mapped[str] = mapped_column(String(12))
    """waiting, sending, sent, failed, cancelled, or unfinished (YouTube may have it all)."""
    video_id: Mapped[str | None] = mapped_column(String(30))
    message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
