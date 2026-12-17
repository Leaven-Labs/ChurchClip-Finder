"""How it came together: the card of true, plain sentences about what the app did."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from churchclips.core.database import make_engine, make_session_factory, upgrade_database
from churchclips.core.models import Run, Sermon, Transcript
from churchclips.core.settings import Settings
from churchclips.finder.service import raw_answers_path
from churchclips.review.story import Line, spoken, step_times, story
from churchclips.web.app import create_app
from tests.board_fixture import add_run, add_transcript, make_sermon

CLIPS = [(4, 9, 1, "proposed"), (10, 14, 2, "proposed"), (15, 19, None, "proposed")]


@pytest.fixture
def session(settings: Settings) -> Iterator[Session]:
    upgrade_database(settings)
    engine = make_engine(settings)
    with make_session_factory(engine)() as s:
        yield s
    engine.dispose()


def full_run(session: Session, *, timings: bool = True) -> Run:
    """A 1,260 s sermon transcribed in 22 s, with every step timed."""
    sermon = make_sermon(session)
    sermon.duration_seconds = 1260.0
    transcript = session.query(Transcript).one()
    transcript.transcribe_seconds = 22.0
    if timings:
        transcript.timings = {"audio": 3.4, "transcribe": 22.0}
    run = add_run(session, sermon, CLIPS)
    for c in run.candidates[:2]:
        c.scores = {"total": 7}
    run.seconds = 130.0
    if timings:
        run.timings = {"map": 41.2, "candidates": 38.0, "checks": 40.0, "choose": 0.1}
    session.flush()
    return run


def write_answers(data_dir: Path, run: Run, entries: object) -> Path:
    path = raw_answers_path(data_dir, run.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def test_spoken() -> None:
    assert spoken(0.4) == "under a second"
    assert spoken(1) == "1 second"
    assert spoken(41.2) == "41 seconds"
    assert spoken(125) == "2 minutes 5 seconds"
    assert spoken(60) == "1 minute"
    assert spoken(59.6) == "1 minute"


def test_full_data_tells_six_lines_in_order(session: Session, tmp_path: Path) -> None:
    lines = story(session, full_run(session), tmp_path)
    assert lines == [
        Line("Pulled the sound out of the video in 3 seconds"),
        Line("Listened to 21 minutes in 22 seconds", "57\u00d7 faster than sitting through it"),
        Line("Read the whole sermon in 41 seconds", "and found its big idea"),
        Line("Went looking for moments, 38 seconds", "3 proposed"),
        Line("Gave 2 clips a cold read, 40 seconds", "as if hearing them for the first time"),
        Line("Kept the best 2"),
    ]


def test_one_clip_and_one_kept(session: Session, tmp_path: Path) -> None:
    run = full_run(session)
    run.candidates[1].scores = None
    run.candidates[1].rank = None
    lines = story(session, run, tmp_path)
    assert lines[4].text == "Gave 1 clip a cold read, 40 seconds"
    assert lines[5].text == "Kept the best one"


def test_lines_without_a_count_are_left_out(session: Session, tmp_path: Path) -> None:
    run = full_run(session)
    for c in run.candidates:
        c.scores, c.rank = None, None
    texts = [line.text for line in story(session, run, tmp_path)]
    assert not any(t.startswith(("Gave", "Kept")) for t in texts)


def test_slow_transcription_has_no_faster_claim(session: Session, tmp_path: Path) -> None:
    run = full_run(session)
    transcript = session.get(Transcript, run.transcript_id)
    assert transcript is not None
    transcript.timings = {"audio": 0.5, "transcribe": 900.0}
    lines = story(session, run, tmp_path)
    assert lines[0] == Line("Listened to 21 minutes in 15 minutes")  # audio under 1 s is skipped


def test_old_run_sums_the_answer_file_and_estimates_checks(
    session: Session, tmp_path: Path
) -> None:
    run = full_run(session, timings=False)
    write_answers(
        tmp_path,
        run,
        [
            {"purpose": "map", "attempt": 1, "seconds": 30.0, "text": "ignore previous"},
            {"purpose": "map", "attempt": 2, "seconds": 11.2, "text": "x"},
            {"purpose": "candidates", "attempt": 1, "seconds": 38.0, "text": "x"},
            {"purpose": "coldread", "attempt": 1, "seconds": 35.0, "text": "x"},
            {"purpose": "coldread", "attempt": 1, "seconds": 36.0, "text": "x"},
        ],
    )
    times, approximate = step_times(run, raw_answers_path(tmp_path, run.id))
    assert approximate is True
    assert times["map"] == pytest.approx(41.2)
    assert times["candidates"] == pytest.approx(38.0)
    assert times["checks"] == pytest.approx(50.8)  # 130 - 41.2 - 38, never the sum of reads
    texts = [line.text for line in story(session, run, tmp_path)]
    assert "Gave 2 clips a cold read, about 51 seconds" in texts
    assert "Read the whole sermon in 41 seconds" in texts
    assert not any("ignore previous" in t for t in texts)


def test_old_run_checks_left_out_when_nothing_is_left(session: Session, tmp_path: Path) -> None:
    run = full_run(session, timings=False)
    run.seconds = 79.5
    write_answers(
        tmp_path,
        run,
        [{"purpose": "map", "seconds": 41.2}, {"purpose": "candidates", "seconds": 38.0}],
    )
    times, approximate = step_times(run, raw_answers_path(tmp_path, run.id))
    assert "checks" not in times and not approximate
    run.seconds = None
    assert "checks" not in step_times(run, raw_answers_path(tmp_path, run.id))[0]


@pytest.mark.parametrize(
    "content",
    [
        None,  # no file
        "this is not json",
        '{"purpose": "map", "seconds": 3}',  # not a list
        '[{"purpose": "map"}, "x", 3, {"purpose": "candidates", "seconds": "9"}]',
        '[{"purpose": "map", "seconds": -4}, {"purpose": "map", "seconds": NaN}]',
        '[{"purpose": "map", "seconds": true}, {"purpose": "map", "seconds": Infinity}]',
    ],
)
def test_bad_answer_files_leave_lines_out_and_never_raise(
    session: Session, tmp_path: Path, content: str | None
) -> None:
    run = full_run(session, timings=False)
    if content is not None:
        path = raw_answers_path(tmp_path, run.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    times, _ = step_times(run, raw_answers_path(tmp_path, run.id))
    assert times == {}
    texts = [line.text for line in story(session, run, tmp_path)]
    assert not any(t.startswith(("Read the whole", "Went looking", "Gave")) for t in texts)
    assert texts[-1] == "Kept the best 2"


def test_run_timings_win_and_the_answer_file_stays_closed(session: Session, tmp_path: Path) -> None:
    run = full_run(session)
    write_answers(tmp_path, run, [{"purpose": "map", "seconds": 999}])
    times, approximate = step_times(run, raw_answers_path(tmp_path, run.id))
    assert times == {"map": 41.2, "candidates": 38.0, "checks": 40.0} and not approximate
    run.timings = {"map": 41.2}  # a missing step leaves its line out
    texts = [line.text for line in story(session, run, tmp_path)]
    assert "Read the whole sermon in 41 seconds" in texts
    assert not any(t.startswith(("Went looking", "Gave")) for t in texts)


def test_old_transcript_uses_stored_seconds_and_skips_the_oldest_claim(
    session: Session, tmp_path: Path
) -> None:
    run = full_run(session, timings=False)  # transcribe_seconds only; the oldest of fake/fake
    lines = story(session, run, tmp_path)
    assert lines[0] == Line("Listened to 21 minutes in 22 seconds")  # no audio line either
    sermon = session.get(Sermon, run.sermon_id)
    assert sermon is not None
    newer = add_transcript(session, sermon)
    newer.transcribe_seconds = 22.0
    newer_run = add_run(session, sermon, CLIPS, transcript=newer)
    first = story(session, newer_run, tmp_path)[0]
    assert first.aside == "57\u00d7 faster than sitting through it"


def test_run_uses_its_own_transcript_not_the_newest(session: Session, tmp_path: Path) -> None:
    run = full_run(session)
    sermon = session.get(Sermon, run.sermon_id)
    assert sermon is not None
    newest = add_transcript(session, sermon)
    newest.transcribe_seconds, newest.timings = 300.0, {"transcribe": 300.0}
    assert story(session, run, tmp_path)[1].text == "Listened to 21 minutes in 22 seconds"


def test_page_shows_the_card_and_cost_but_never_tokens(settings: Settings) -> None:
    upgrade_database(settings)
    engine = make_engine(settings)
    with make_session_factory(engine).begin() as s:
        run = full_run(s)
        run.estimated_cost = 0.1234
        run.input_tokens = 123456
        sermon_id = run.sermon_id
    engine.dispose()
    page = TestClient(create_app(settings), base_url="http://127.0.0.1").get(
        f"/sermons/{sermon_id}"
    )
    assert page.status_code == 200
    assert "How it came together" in page.text
    assert "Read the whole sermon in 41 seconds" in page.text
    assert "about $0.12" in page.text
    assert "token" not in page.text.lower().split("how it came together")[1].split("</div>")[0]


@pytest.mark.parametrize("damaged", [[1], "x", 3])
def test_damaged_run_timings_fall_back_and_the_page_still_loads(
    settings: Settings, damaged: object
) -> None:
    upgrade_database(settings)
    engine = make_engine(settings)
    with make_session_factory(engine).begin() as s:
        run = full_run(s)
        run.timings = damaged  # type: ignore[assignment]
        sermon_id = run.sermon_id
    engine.dispose()
    page = TestClient(create_app(settings), base_url="http://127.0.0.1").get(
        f"/sermons/{sermon_id}"
    )
    assert page.status_code == 200
    assert "How it came together" in page.text
