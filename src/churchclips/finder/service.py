"""Running the LLM finder on a stored sermon and recording the run."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from churchclips.core.models import CandidateRow, Run, Sermon, SermonMapRow, Transcript
from churchclips.finder.examples import select_examples
from churchclips.finder.llm_finder import FinderRun, LLMFinder
from churchclips.llm import LLMError


@dataclass(frozen=True)
class StoredRun:
    run_id: int
    finder_run: FinderRun | None
    error: str | None


def store_run(
    session: Session,
    sermon: Sermon,
    transcript: Transcript,
    run: FinderRun,
    error: str | None = None,
) -> Run:
    """Record a run. A failed run keeps only its row and error: never a map or
    candidates that could pass for a finished run (CLAUDE.md)."""
    row = Run(
        sermon_id=sermon.id,
        transcript_id=transcript.id,
        provider=run.provider,
        model=run.model,
        answered_by=sorted(run.answered_by),
        prompt_versions=run.prompt_versions,
        settings=run.settings,
        input_tokens=run.usage.input_tokens,
        output_tokens=run.usage.output_tokens,
        cache_read_tokens=run.usage.cache_read_tokens,
        cache_write_tokens=run.usage.cache_write_tokens,
        reasoning_tokens=run.usage.reasoning_tokens,
        calls=run.usage.calls,
        estimated_cost=run.cost,
        status="failed" if error else "succeeded",
        error=error,
        seconds=round(run.seconds, 2) if run.seconds else None,
        timings={k: round(v, 2) for k, v in run.timings.items()} or None,
    )
    if error is None and run.sermon_map is not None:
        m = run.sermon_map
        row.sermon_map = SermonMapRow(
            big_idea=m.big_idea,
            points=[p.model_dump() for p in m.points],
            stories=[p.model_dump() for p in m.stories],
            setups=[p.model_dump() for p in m.setups],
            excluded=[p.model_dump() for p in m.excluded],
        )
        for item in run.assessed:
            p, c = item.proposal, item.cold_read
            row.candidates.append(
                CandidateRow(
                    start_index=p.start,
                    end_index=p.end,
                    start_time=item.cut_start,
                    end_time=item.cut_end,
                    text=item.text,
                    kind=p.kind,
                    idea=p.idea,
                    why=p.why,
                    title=p.title,
                    scores=(
                        {
                            "standalone": c.standalone,
                            "hook": c.hook,
                            "payoff": c.payoff,
                            "total": item.score,
                        }
                        if c
                        else None
                    ),
                    gist=c.gist if c else None,
                    misread_risk=c.misread_risk if c else None,
                    misread_reason=c.reason if c else None,
                    consistent=item.consistency.consistent if item.consistency else None,
                    consistency_reason=item.consistency.reason if item.consistency else None,
                    flags=item.flags,
                    failed_check=item.rejected,
                    left_out=item.dropped,
                    rank=item.rank,
                )
            )
    session.add(row)
    session.flush()
    return row


def run_and_store(session: Session, finder: LLMFinder, sermon: Sermon, *, shown: int) -> StoredRun:
    """Run the finder on the sermon's newest transcript and record it (committed)."""
    from churchclips.eval.runner import sentences_of

    transcript = sermon.transcripts[-1]
    audio = Path(sermon.audio_path) if sermon.audio_path else None
    error = None
    try:
        examples = (
            select_examples(
                session,
                exclude_sermon_id=sermon.id,  # never this sermon's own decisions
                approved=finder.settings.finder.examples_approved,
                rejected=finder.settings.finder.examples_rejected,
            )
            if finder.uses_examples
            else None
        )
        run = finder.run(sentences_of(sermon), shown=shown, audio_path=audio, examples=examples)
    except LLMError as exc:
        error = str(exc)
        run = finder.last_run
        if run is None:
            raise
    row = store_run(session, sermon, transcript, run, error)
    session.commit()
    _write_raw(finder.settings.paths.data_dir, row.id, run)
    return StoredRun(row.id, None if error else run, error)


def raw_answers_path(data_dir: Path, run_id: int) -> Path:
    return data_dir / "runs" / f"run-{run_id}-answers.json"


def _write_raw(data_dir: Path, run_id: int, run: FinderRun) -> None:
    """Keep the model's answers as received (under the data folder, never the repo)."""
    path = raw_answers_path(data_dir, run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(run.raw, indent=1, ensure_ascii=False), encoding="utf-8")
