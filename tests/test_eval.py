from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select
from typer.testing import CliRunner

from churchclips.cli import app
from churchclips.core.database import make_engine, make_session_factory, upgrade_database
from churchclips.core.models import EvalRun, Sermon, Transcript
from churchclips.core.models import Sentence as SentenceRow
from churchclips.core.settings import Settings
from churchclips.eval import BaselineFinder
from churchclips.eval.runner import run_eval
from tests.helpers import evenly

HASH_A = "aaaaaaaaaaaa" + "1" * 52
HASH_B = "bbbbbbbbbbbb" + "2" * 52
runner = CliRunner()


def seed(settings: Settings, file_hash: str, *, sentences: int = 220, title: str = "A") -> None:
    """A transcribed sermon of ``sentences`` x 5.5 s, without any audio or video."""
    upgrade_database(settings)
    rows = evenly(sentences)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine).begin() as session:
            sermon = Sermon(
                title=title,
                source_path=f"/videos/{title}.mp4",
                file_hash=file_hash,
                file_size=1,
                duration_seconds=rows[-1].end + 2 if rows else 10.0,
            )
            transcript = Transcript(
                engine="fake",
                model="fake",
                settings={},
                language="en",
                words=[],
                transcribe_seconds=1.0,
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
                    for s in rows
                ],
            )
            sermon.transcripts.append(transcript)
            session.add(sermon)
    finally:
        engine.dispose()


def golden_file(folder: Path, sermon: str, file_hash: str, clips: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{sermon}.yaml").write_text(
        f'sermon: "{sermon}"\nvideo_sha256: {file_hash[:12]}\nclips:{clips}\n', encoding="utf-8"
    )


# Baseline windows on a 220-sentence sermon start at sentences 0, 28, 55, ... (see
# test_baseline): 0.0-32.5 s is window 1. A clip at 0:05-0:35 is found; one at
# 1:00-1:30 falls between windows and is missed.
CLIPS_A = """
  - {start: "0:05", end: "0:35", note: "opening"}
  - {start: "1:00", end: "1:30", note: "between windows"}"""


@pytest.fixture
def golden(tmp_path: Path, settings: Settings) -> Path:
    folder = tmp_path / "golden"
    seed(settings, HASH_A)
    golden_file(folder, "2026-11-29", HASH_A, CLIPS_A)
    golden_file(folder, "2026-12-06", HASH_B, "\n  - {start: 10, end: 40}")  # not transcribed
    golden_file(folder, "2026-12-13", HASH_A, " []")  # nothing marked yet
    return folder


def test_run_eval_scores_reports_and_records(settings: Settings, golden: Path) -> None:
    outcome = run_eval(settings, golden, BaselineFinder(), shown=8)

    assert [s.id for s in outcome.scored] == ["2026-11-29"]
    (scored,) = outcome.scored
    assert scored.score is not None
    assert (scored.score.found, scored.score.total) == (1, 2)
    assert outcome.found_at_k == pytest.approx(0.5)
    assert len(scored.score.surprises) == 7
    skipped = {s.id: s.skipped for s in outcome.sermons if s.skipped}
    assert "churchclips transcribe" in (skipped["2026-12-06"] or "")
    assert skipped["2026-12-13"] == "no clips marked yet"

    report = outcome.report_path
    assert report is not None and report.parent == settings.paths.data_dir / "reports"
    text = report.read_text(encoding="utf-8")
    assert "# Evaluation: baseline" in text
    assert "| 2026-11-29 | 2 | 1 | 50% |" in text
    assert "| **Overall** | 2 | 1 | 50% |" in text
    assert "### Misses" in text and "between windows" in text
    assert "> Sentence 11. Sentence 12." in text  # the missed clip's transcript text
    assert "### Surprises" in text
    assert "2026-12-06: No transcribed sermon" in text

    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            run = session.scalars(select(EvalRun)).one()
    finally:
        engine.dispose()
    assert run.id == outcome.run_id
    assert (run.finder, run.sermons, run.golden_clips, run.found) == ("baseline", 1, 2, 1)
    assert run.found_at_k == pytest.approx(0.5)
    assert run.settings["shown"] == 8
    assert run.settings["match_threshold"] == 0.5
    assert run.results["2026-11-29"]["misses"] == [[60.0, 90.0]]
    assert run.results["2026-12-06"]["skipped"]
    assert run.report_path == str(report)


def test_golden_clip_warnings(settings: Settings, tmp_path: Path) -> None:
    seed(settings, HASH_A, sentences=40)  # 220 s long
    folder = tmp_path / "g"
    golden_file(folder, "s", HASH_A, "\n  - {start: 0, end: 60}\n  - {start: 200, end: 230}")
    (scored,) = run_eval(settings, folder, BaselineFinder(), shown=8, write_report=False).scored
    assert any("60.0 s, outside 20-45 s" in w for w in scored.warnings)
    assert any("ends after the sermon" in w for w in scored.warnings)


def test_shown_limits_candidates(settings: Settings, golden: Path) -> None:
    outcome = run_eval(settings, golden, BaselineFinder(), shown=3, write_report=False)
    assert outcome.scored[0].score is not None
    assert len(outcome.scored[0].score.shown) == 3
    assert outcome.report_path is None


def test_cli_eval(golden: Path) -> None:
    result = runner.invoke(app, ["eval", str(golden)])
    assert result.exit_code == 0, result.output
    assert "baseline: found@8" in result.output
    assert "2026-11-29" in result.output and "50%" in result.output
    assert "Skipped 2026-12-13: no clips marked yet" in result.output
    assert "Report:" in result.output


def test_cli_eval_with_nothing_to_score(tmp_path: Path) -> None:
    folder = tmp_path / "empty-golden"
    golden_file(folder, "x", HASH_B, " []")
    result = runner.invoke(app, ["eval", str(folder)])
    assert result.exit_code == 1
    assert "No golden sermon could be scored" in result.output


def test_cli_eval_bad_golden_file(tmp_path: Path) -> None:
    folder = tmp_path / "bad"
    folder.mkdir()
    (folder / "x.yaml").write_text("sermon: x\nvideo_sha256: nothex\n", encoding="utf-8")
    result = runner.invoke(app, ["eval", str(folder)])
    assert result.exit_code == 1
    assert "x.yaml" in result.output


def test_cli_sentences(settings: Settings) -> None:
    seed(settings, HASH_A, sentences=3, title="Advent 1")
    result = runner.invoke(app, ["sentences", HASH_A[:12]])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0] == f"# Advent 1 ({HASH_A[:12]})"
    assert lines[2] == "   1  00:00:05.5 - 00:00:10.5  Sentence 1."

    missing = runner.invoke(app, ["sentences", "c" * 12])
    assert missing.exit_code == 1
    assert "churchclips transcribe" in missing.output


def test_cli_sentences_by_video_file(settings: Settings, tmp_path: Path) -> None:
    import hashlib

    video = tmp_path / "v.mp4"
    video.write_bytes(b"video")
    seed(settings, hashlib.sha256(b"video").hexdigest(), sentences=2)
    result = runner.invoke(app, ["sentences", str(video)])
    assert result.exit_code == 0, result.output
    assert "Sentence 1." in result.output


def test_cli_golden_new(settings: Settings, tmp_path: Path) -> None:
    seed(settings, HASH_A, sentences=3)
    args = ["golden", "new", HASH_A[:12], "--id", "2026-11-29", "--dir", "g"]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    text = (tmp_path / "g" / "2026-11-29.yaml").read_text(encoding="utf-8")
    assert f"video_sha256: {HASH_A[:12]}" in text

    again = runner.invoke(app, args)
    assert again.exit_code == 1
    assert "not overwriting" in again.output

    bad = runner.invoke(app, ["golden", "new", HASH_A[:12], "--id", "../escape"])
    assert bad.exit_code == 2
