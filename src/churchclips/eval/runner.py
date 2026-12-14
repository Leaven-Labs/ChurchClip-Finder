"""``churchclips eval``: run a finder over every golden sermon, score it, report, record."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from churchclips.core.database import make_engine, make_session_factory, upgrade_database
from churchclips.core.models import EvalRun, Sermon
from churchclips.core.sermons import SermonNotFound, sermon_by_hash_prefix
from churchclips.core.settings import Settings
from churchclips.eval.golden import GoldenSermon, load_golden_dir
from churchclips.eval.matching import MATCH_THRESHOLD, SermonScore, score_sermon
from churchclips.finder import Finder
from churchclips.finder.llm_finder import FinderRun, LLMFinder
from churchclips.finder.service import run_and_store
from churchclips.segment import Sentence, format_timecode


@dataclass
class SermonOutcome:
    golden: GoldenSermon
    sentences: list[Sentence] = field(default_factory=list)
    score: SermonScore | None = None
    skipped: str | None = None
    """Why this sermon was not scored."""
    warnings: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return self.golden.sermon


@dataclass
class EvalOutcome:
    run_id: int | None
    created_at: datetime
    finder: str
    shown: int
    threshold: float
    settings: dict[str, Any]
    sermons: list[SermonOutcome]
    report_path: Path | None = None
    finder_runs: list[int] = field(default_factory=list)
    """Ids of the LLM finder runs this eval made (one per sermon)."""

    @property
    def scored(self) -> list[SermonOutcome]:
        return [s for s in self.sermons if s.score is not None]

    @property
    def golden_clips(self) -> int:
        return sum(s.score.total for s in self.scored if s.score)

    @property
    def found(self) -> int:
        return sum(s.score.found for s in self.scored if s.score)

    @property
    def found_at_k(self) -> float | None:
        return self.found / self.golden_clips if self.golden_clips else None


def _add_usage(outcome: EvalOutcome, run: FinderRun) -> None:
    usage = outcome.settings.setdefault(
        "usage",
        {
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "reasoning_tokens": 0,
            "calls": 0,
            "estimated_cost": 0.0,
        },
    )
    for key in (
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "reasoning_tokens",
        "calls",
    ):
        usage[key] += getattr(run.usage, key)
    if run.cost is None or usage["estimated_cost"] is None:
        usage["estimated_cost"] = None
    else:
        usage["estimated_cost"] = round(usage["estimated_cost"] + run.cost, 6)


def sentences_of(sermon: Sermon) -> list[Sentence]:
    """The sentences of a sermon's newest transcript."""
    if not sermon.transcripts:
        return []
    return [
        Sentence(
            index=r.index,
            start=r.start,
            end=r.end,
            text=r.text,
            pause_before=r.pause_before,
            pause_after=r.pause_after,
            first_word=r.first_word,
            last_word=r.last_word,
        )
        for r in sermon.transcripts[-1].sentences
    ]


def _check_clips(golden: GoldenSermon, settings: Settings, duration: float | None) -> list[str]:
    lo, hi = settings.clips.min_seconds, settings.clips.max_seconds
    warnings = []
    for clip in golden.clips:
        where = f"{format_timecode(clip.start)}-{format_timecode(clip.end)}"
        if not lo <= clip.duration <= hi:
            warnings.append(f"{where} is {clip.duration:.1f} s, outside {lo:g}-{hi:g} s")
        if duration is not None and clip.end > duration + 0.5:
            warnings.append(f"{where} ends after the sermon ({format_timecode(duration)})")
    return warnings


def _results_json(outcome: EvalOutcome) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for s in outcome.sermons:
        if s.score is None:
            out[s.id] = {"skipped": s.skipped}
            continue
        sc = s.score
        out[s.id] = {
            "golden_clips": sc.total,
            "found": sc.found,
            "found_at_k": sc.found_at_k,
            "misses": [list(sc.golden[i]) for i in sc.misses],
            "surprises": [[sc.shown[i].start, sc.shown[i].end] for i in sc.surprises],
            "shown": [[c.start_sentence, c.end_sentence] for c in sc.shown],
            "warnings": s.warnings,
        }
    return out


def run_eval(
    settings: Settings,
    golden_dir: Path,
    finder: Finder,
    *,
    shown: int,
    threshold: float = MATCH_THRESHOLD,
    write_report: bool = True,
) -> EvalOutcome:
    from churchclips.eval.report import render_report

    goldens = load_golden_dir(golden_dir)
    describe = getattr(finder, "describe", None)
    run_settings: dict[str, Any] = {
        "shown": shown,
        "match_threshold": threshold,
        "clips": settings.clips.model_dump(),
        "finder": describe() if callable(describe) else {},
    }
    # settings is shared with the outcome so usage added during the run is recorded.
    outcome = EvalOutcome(
        run_id=None,
        created_at=datetime.now(UTC),
        finder=finder.name,
        shown=shown,
        threshold=threshold,
        settings=run_settings,
        sermons=[],
    )

    upgrade_database(settings)
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    try:
        with sessions() as session:
            for golden in goldens:
                result = SermonOutcome(golden=golden)
                outcome.sermons.append(result)
                if not golden.clips:
                    result.skipped = "no clips marked yet"
                    continue
                try:
                    sermon = sermon_by_hash_prefix(session, golden.video_sha256)
                except SermonNotFound as exc:
                    result.skipped = str(exc)
                    continue
                result.sentences = sentences_of(sermon)
                if not result.sentences:
                    result.skipped = "the sermon has no transcript yet"
                    continue
                result.warnings = _check_clips(golden, settings, sermon.duration_seconds)
                if isinstance(finder, LLMFinder):
                    stored = run_and_store(session, finder, sermon, shown=shown)
                    outcome.finder_runs.append(stored.run_id)
                    if stored.finder_run is None:
                        result.skipped = f"the finder failed (run {stored.run_id}): {stored.error}"
                        continue
                    _add_usage(outcome, stored.finder_run)
                    candidates = stored.finder_run.shown[:shown]
                else:
                    audio = Path(sermon.audio_path) if sermon.audio_path else None
                    candidates = finder.find(result.sentences, shown=shown, audio_path=audio)[
                        :shown
                    ]
                result.score = score_sermon([c.span for c in golden.clips], candidates, threshold)

        if write_report:
            stamp = outcome.created_at.strftime("%Y%m%d-%H%M%S")
            reports = settings.paths.data_dir / "reports"
            reports.mkdir(parents=True, exist_ok=True)
            outcome.report_path = reports / f"eval-{stamp}-{finder.name}.md"

        if outcome.scored:
            with sessions.begin() as session:
                row = EvalRun(
                    created_at=outcome.created_at,
                    finder=finder.name,
                    settings=run_settings,
                    golden_dir=str(golden_dir),
                    sermons=len(outcome.scored),
                    golden_clips=outcome.golden_clips,
                    found=outcome.found,
                    found_at_k=outcome.found_at_k,
                    results={**_results_json(outcome), "_finder_runs": outcome.finder_runs},
                    report_path=str(outcome.report_path) if outcome.report_path else None,
                )
                session.add(row)
                session.flush()
                outcome.run_id = row.id

        if outcome.report_path is not None:
            outcome.report_path.write_text(render_report(outcome), encoding="utf-8")
    finally:
        engine.dispose()
    return outcome
