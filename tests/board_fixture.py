"""Hand-built runs on a synthetic sermon, for the tests of the combined list of clips."""

from __future__ import annotations

import json

from sqlalchemy.orm import Session

from churchclips.core.models import CandidateRow, Run, Sermon, SermonMapRow, Transcript
from churchclips.core.models import Sentence as SentenceRow
from tests.finder_fixture import FIXTURES, synthetic_sentences

Clip = tuple[int, int, int | None, str]
"""Start sentence, end sentence, rank (None when not shown) and status."""


def make_sermon(session: Session, file_hash: str = "cd" * 32) -> Sermon:
    """A sermon with one transcript of the synthetic sentences."""
    sermon = Sermon(
        title="Synthetic sermon",
        source_path="sermon.mp4",
        file_hash=file_hash,
        file_size=1,
        duration_seconds=400.0,
        video_codec="h264",
    )
    session.add(sermon)
    session.flush()
    add_transcript(session, sermon)
    return sermon


def add_transcript(session: Session, sermon: Sermon, shift: int = 0) -> Transcript:
    """A newer transcript with the same times, its sentence numbers moved up by ``shift``."""
    transcript = Transcript(
        sermon_id=sermon.id,
        engine="fake",
        model="fake",
        settings={},
        language="en",
        words=[],
        transcribe_seconds=1.0,
        sentences=[
            SentenceRow(
                index=s.index + shift,
                start=s.start,
                end=s.end,
                text=s.text,
                pause_before=s.pause_before,
                pause_after=s.pause_after,
                first_word=s.first_word,
                last_word=s.last_word,
            )
            for s in synthetic_sentences()
        ],
    )
    session.add(transcript)
    session.flush()
    return transcript


def add_run(
    session: Session,
    sermon: Sermon,
    clips: list[Clip],
    *,
    model: str = "second",
    transcript: Transcript | None = None,
    status: str = "succeeded",
) -> Run:
    """A run with the given clips and the fixture's sermon map. A failed run keeps only its
    row, as a real one does."""
    transcript = transcript or session.query(Transcript).filter_by(sermon_id=sermon.id).all()[-1]
    run = Run(
        sermon_id=sermon.id,
        transcript_id=transcript.id,
        provider="recorded",
        model=model,
        answered_by=[model],
        prompt_versions={},
        settings={},
        status=status,
        error="The model's answer was not valid." if status == "failed" else None,
    )
    if status == "succeeded":
        m = json.loads((FIXTURES / "map.json").read_text(encoding="utf-8"))
        run.sermon_map = SermonMapRow(
            big_idea=m["big_idea"],
            points=m["points"],
            stories=m["stories"],
            setups=m["setups"],
            excluded=m["excluded"],
        )
        times = {s.index: (s.start, s.end) for s in transcript.sentences}
        for start, end, rank, decision in clips:
            run.candidates.append(
                CandidateRow(
                    start_index=start,
                    end_index=end,
                    start_time=times[start][0],
                    end_time=times[end][1],
                    text=f"Sentences {start} to {end}.",
                    kind="story",
                    idea=f"idea {start}",
                    why="Works alone.",
                    title=f"Clip {start}-{end}",
                    flags=[],
                    rank=rank,
                    status=decision,
                )
            )
    session.add(run)
    session.flush()
    return run
