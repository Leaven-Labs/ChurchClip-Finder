"""A clip a person makes from a range of sentences, stored on a finished run."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic import command
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from churchclips.cli import app
from churchclips.core.database import (
    alembic_config,
    make_engine,
    make_session_factory,
    upgrade_database,
)
from churchclips.core.models import CandidateRow, Run, Sermon
from churchclips.core.settings import ClipSettings, Settings
from churchclips.export.cutlist import FIELDS, rows
from churchclips.finder.examples import select_examples
from churchclips.review import service
from churchclips.review.board import approved_clips, build_board
from churchclips.review.own_clips import (
    check_selection,
    finished_run,
    make_clip,
    remove_clip,
)
from churchclips.review.service import ReviewError
from churchclips.review.story import story
from churchclips.web.routes import vertical
from churchclips.web.routes.common import sentences_of_run
from tests.board_fixture import add_run, add_transcript, make_sermon
from tests.finder_fixture import synthetic_sentences
from tests.test_story import CLIPS, full_run
from tests.test_vertical import words_for_seeded
from tests.test_web import client, seed

SENTENCES = synthetic_sentences()


@pytest.fixture
def session(settings: Settings) -> Iterator[Session]:
    upgrade_database(settings)
    engine = make_engine(settings)
    with make_session_factory(engine)() as s:
        yield s
    engine.dispose()


@pytest.fixture
def sermon(session: Session) -> Sermon:
    return make_sermon(session)


@pytest.fixture
def run(session: Session, sermon: Sermon) -> Run:
    made = add_run(session, sermon, [])
    session.commit()
    return made


def make(session: Session, run: Run, start: int, end: int, title: str = "") -> CandidateRow:
    return make_clip(session, run, start, end, title, SENTENCES, ClipSettings())[0]


def approve(session: Session, settings: Settings, c: CandidateRow, action: str = "approve") -> None:
    service.decide(session, c.id, action, sentences=SENTENCES, clips=settings.clips)


def person_clips(session: Session) -> list[CandidateRow]:
    return list(session.scalars(select(CandidateRow).where(CandidateRow.made_by == "person")))


def test_a_clip_is_made_from_the_transcript(session: Session, run: Run, settings: Settings) -> None:
    c, new = make_clip(session, run, 27, 32, "  My   pick ", SENTENCES, settings.clips)
    assert new and c.id is not None
    assert c.title == "My pick" and c.idea == "My pick"
    assert c.made_by == "person" and c.status == "proposed" and c.rank is None
    assert (c.kind, c.why) == ("other", "Chosen by you")
    assert c.text == " ".join(s.text for s in SENTENCES[27:33])
    assert (c.start_index, c.end_index) == (27, 32)
    assert c.start_time is not None and c.end_time is not None
    assert c.start_time <= SENTENCES[27].start and c.end_time >= SENTENCES[32].end
    assert c.failed_check is None and c.run_id == run.id


def test_a_blank_title_uses_the_first_words(session: Session, run: Run, settings: Settings) -> None:
    c = make(session, run, 27, 32, "   ")
    assert 0 < len(c.title) <= 60
    assert c.title.endswith("…")  # the clip is longer than the title
    words = c.title.removesuffix("…")
    assert c.text.startswith(words)
    assert c.text[len(words)] == " "  # cut at a whole word


def test_a_title_made_from_the_first_words_never_ends_in_a_comma() -> None:
    from churchclips.review.own_clips import _first_words

    text = "Let us pray for one another day. Lord, hear us now and always, amen."
    assert _first_words(text) == "Let us pray for one another day. Lord, hear us now and…"
    ends = (",", ";", ":", "-", "\u2013", "\u2014", " ")
    for stop in ("day. Lord,", "day. Lord;", "day. Lord:", "day. Lord -"):
        title = _first_words(f"Let us pray for one another {stop} hear us now and always, amen.")
        assert not title.rstrip("…").endswith(ends)
        assert len(title) <= 60
    assert _first_words("Short one, and done,") == "Short one, and done"
    assert _first_words("Short and done.") == "Short and done."
    long_word = "x" * 80
    assert _first_words(long_word) == "x" * 59 + "…"


def test_the_same_checks_apply(session: Session, run: Run, settings: Settings) -> None:
    c = make(session, run, 18, 21)
    assert c.failed_check and "answer" in c.failed_check
    for action in ("approve", "approve_anyway"):
        with pytest.raises(ReviewError):
            approve(session, settings, c, action)
    assert c.status == "proposed"


def test_including_the_answer_works_on_it(session: Session, run: Run, settings: Settings) -> None:
    c = make(session, run, 18, 21)
    service.include_answer(session, c.id, SENTENCES, settings.clips)
    assert service.current_range(c) == (18, 24) and c.failed_check is None
    approve(session, settings, c)
    assert c.status == "approved"


def test_a_backwards_range_is_put_in_order(session: Session, run: Run, settings: Settings) -> None:
    c = make(session, run, 32, 27)
    assert (c.start_index, c.end_index) == (27, 32)


def test_a_range_outside_the_sermon_is_refused(
    session: Session, run: Run, settings: Settings
) -> None:
    for start, end in ((-1, 3), (55, 60)):
        with pytest.raises(ReviewError):
            make(session, run, start, end)
    assert person_clips(session) == []


def test_making_it_twice_gives_one_clip(session: Session, run: Run, settings: Settings) -> None:
    first, new_first = make_clip(session, run, 27, 32, "One", SENTENCES, settings.clips)
    again, new_again = make_clip(session, run, 32, 27, "Two", SENTENCES, settings.clips)
    assert new_first and not new_again and again.id == first.id and again.title == "One"
    assert len(person_clips(session)) == 1


def test_making_it_twice_at_once_gives_one_clip(settings: Settings, run: Run) -> None:
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    both = threading.Barrier(2, timeout=5)
    made: list[tuple[int, bool]] = []
    errors: list[BaseException] = []

    def work() -> None:
        try:
            with sessions() as s:
                mine = finished_run(s, run.sermon_id)
                both.wait()
                c, new = make_clip(s, mine, 27, 32, "", SENTENCES, settings.clips)
                made.append((c.id, new))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=work, daemon=True) for _ in range(2)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        assert not errors
        assert len({cid for cid, _ in made}) == 1 and sorted(n for _, n in made) == [False, True]
        with sessions() as s:
            assert len(person_clips(s)) == 1
    finally:
        engine.dispose()


def test_an_edited_clip_is_not_the_same_clip(
    session: Session, run: Run, settings: Settings
) -> None:
    first = make(session, run, 27, 32)
    service.nudge(session, first.id, "end", 1, SENTENCES, settings.clips)
    again, new = make_clip(session, run, 27, 32, "", SENTENCES, settings.clips)
    assert new and again.id != first.id


def test_a_clip_is_made_on_the_run_that_was_shown(
    session: Session, sermon: Sermon, run: Run, settings: Settings
) -> None:
    transcript = add_transcript(session, sermon)
    for row in transcript.sentences:
        row.text = "Newer " + row.text  # transcribed again, with different words
    newer = add_run(session, sermon, [], transcript=transcript)
    session.commit()
    assert finished_run(session, sermon.id).id == newer.id
    shown = finished_run(session, sermon.id, run.id)
    assert shown.id == run.id
    clip, _ = make_clip(
        session, shown, 27, 29, "", sentences_of_run(session, shown), settings.clips
    )
    assert clip.text.startswith("Sentence number 27 ") and clip.run_id == run.id
    other, _ = make_clip(
        session, newer, 27, 29, "", sentences_of_run(session, newer), settings.clips
    )
    assert other.text.startswith("Newer Sentence number 27 ") and other.run_id == newer.id


def test_a_run_of_another_sermon_or_a_failed_run_is_refused(
    session: Session, sermon: Sermon, run: Run
) -> None:
    other = Sermon(
        title="Other", source_path="o.mp4", file_hash="ef" * 32, file_size=1, duration_seconds=1.0
    )
    session.add(other)
    session.flush()
    failed = add_run(session, sermon, [], status="failed")
    session.commit()
    assert finished_run(session, sermon.id).id == run.id  # newer, but failed: passed over
    for wrong in (failed.id, run.id + 100):
        with pytest.raises(ReviewError):
            finished_run(session, sermon.id, wrong)
    with pytest.raises(ReviewError):
        finished_run(session, other.id, run.id)
    with pytest.raises(ReviewError):
        finished_run(session, other.id)


def test_check_selection_changes_nothing(session: Session, run: Run, settings: Settings) -> None:
    picked = check_selection(run, 21, 18, SENTENCES, settings.clips)
    assert (picked.start, picked.end) == (18, 21)
    assert picked.start_time < picked.end_time
    assert [p.code for p in picked.problems] == ["unanswered_setup"]
    assert person_clips(session) == []
    with pytest.raises(ReviewError):
        check_selection(run, 55, 60, SENTENCES, settings.clips)


def test_both_stay_visible(session: Session, sermon: Sermon, settings: Settings) -> None:
    older = add_run(session, sermon, [(27, 32, 1, "proposed")], model="first")
    ranked = add_run(session, sermon, [(27, 32, 1, "proposed")])
    session.commit()
    before = build_board(session, sermon.id)
    assert before.moments[0].found_in == 2
    mine = make(session, older, 27, 32)
    board = build_board(session, sermon.id)
    assert len(board.moments) == 2
    own = next(m for m in board.moments if m.lead.made_by == "person")
    assert own.lead.id == mine.id and not own.others
    assert own.found_in == 0 and own.found_again is False
    kept = next(m for m in board.moments if m.lead.made_by == "finder")
    assert kept.lead.run_id == ranked.id and kept.found_in == 2
    assert [o.run_id for o in kept.others] == [older.id]  # only the finder's own twin


def test_undecided_ones_come_first_then_after_the_rest(
    session: Session, sermon: Sermon, settings: Settings
) -> None:
    run = add_run(session, sermon, [(4, 9, 1, "proposed"), (10, 14, 2, "proposed")])
    session.commit()
    late = make(session, run, 40, 45)
    early = make(session, run, 27, 32)
    done = make(session, run, 50, 55)
    approve(session, settings, done)
    finders = [c.id for c in run.candidates if c.made_by == "finder"]
    leads = [m.lead.id for m in build_board(session, sermon.id).moments]
    assert leads == [early.id, late.id, *finders, done.id]
    # Nudged, an undecided clip's place follows its new start.
    service.nudge(session, late.id, "start", -1, SENTENCES, settings.clips)
    service.nudge(session, early.id, "start", 1, SENTENCES, settings.clips)
    assert [m.lead.id for m in build_board(session, sermon.id).moments][:2] == [early.id, late.id]
    for _ in range(12):
        service.nudge(session, late.id, "start", -1, SENTENCES, settings.clips)
    assert [m.lead.id for m in build_board(session, sermon.id).moments][:2] == [late.id, early.id]
    assert approved_clips(build_board(session, sermon.id)) == [done]


def test_it_is_never_in_a_second_chance_list(
    session: Session, run: Run, settings: Settings
) -> None:
    make(session, run, 18, 21)  # fails a check
    make(session, run, 27, 32)
    board = build_board(session, run.sermon_id)
    assert len(board.moments) == 2
    assert not (board.worth_a_look or board.needs_a_fix or board.unusable)


def test_a_finders_clip_with_the_same_range_is_still_listed(
    session: Session, sermon: Sermon, settings: Settings
) -> None:
    run = add_run(session, sermon, [(27, 32, None, "proposed")])
    session.commit()
    make(session, run, 27, 32)
    board = build_board(session, sermon.id)
    assert len(board.moments) == 1 and len(board.worth_a_look) == 1


def test_a_single_run_leaves_them_out(settings: Settings, tmp_path: Path) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            sentences = sentences_of_run(session, finished_run(session, sermon_id))
            run = finished_run(session, sermon_id)
            theirs = next(c for c in run.candidates if (c.start_index, c.end_index) == (4, 9))
            service.decide(session, theirs.id, "approve", sentences=sentences, clips=settings.clips)
            mine, _ = make_clip(session, run, 27, 32, "Mine", sentences, settings.clips)
            service.decide(session, mine.id, "approve", sentences=sentences, clips=settings.clips)
            combined = build_board(session, sermon_id)
            assert mine.id in {m.lead.id for m in combined.moments}
            single = build_board(session, sermon_id, run_id)
            assert single.only
            shown = [c for m in single.moments for c in (m.lead, *m.others)]
            others = [*single.worth_a_look, *single.needs_a_fix, *single.unusable]
            assert mine.id not in {c.id for c in [*shown, *others]}
            assert [c.id for c in approved_clips(single)] == [theirs.id]
    finally:
        engine.dispose()
    runner = CliRunner()
    both = runner.invoke(app, ["export", "ab" * 6])
    assert both.exit_code == 0, both.output
    exports = settings.paths.data_dir / "exports"
    cut = json.loads((exports / f"synthetic-sermon-{sermon_id}" / "clips.json").read_text())
    assert [x["title"] for x in cut["clips"]] == ["The lighthouse keeper", "Mine"]
    assert [x["made_by"] for x in cut["clips"]] == ["finder", "person"]
    one = runner.invoke(app, ["export", "ab" * 6, "--run", str(run_id)])
    assert one.exit_code == 0, one.output
    cut = json.loads((exports / f"synthetic-sermon-run{run_id}" / "clips.json").read_text())
    assert [x["title"] for x in cut["clips"]] == ["The lighthouse keeper"]


def test_the_story_counts_only_the_finders_clips(session: Session, settings: Settings) -> None:
    run = full_run(session)
    session.commit()
    data_dir = settings.paths.data_dir
    before = story(session, run, data_dir)
    assert any("3 proposed" in line.aside for line in before)
    mine = make(session, run, 27, 32)
    mine.scores, mine.rank = {"total": 9}, 1  # even if they were set, they aren't counted
    session.commit()
    assert story(session, run, data_dir) == before
    assert len(CLIPS) == 3


def test_the_cut_list_says_who_made_it(
    session: Session, sermon: Sermon, settings: Settings
) -> None:
    run = add_run(session, sermon, [(4, 9, 1, "proposed")])
    session.commit()
    mine = make(session, run, 27, 32, "Mine")
    theirs = run.candidates[0] if run.candidates[0].made_by == "finder" else run.candidates[1]
    out = rows([theirs, mine])
    assert FIELDS[-1] == "made_by"
    assert [(r["made_by"], r["model"]) for r in out] == [("finder", "second"), ("person", "")]


def test_removing(session: Session, sermon: Sermon, settings: Settings) -> None:
    run = add_run(session, sermon, [(4, 9, 1, "proposed")])
    session.commit()
    mine = make(session, run, 27, 32)
    kept = make(session, run, 40, 45)
    approve(session, settings, kept)
    theirs = next(c for c in run.candidates if c.made_by == "finder")
    with pytest.raises(ReviewError):
        remove_clip(session, theirs.id)
    assert session.get(CandidateRow, theirs.id) is not None
    remove_clip(session, mine.id)
    remove_clip(session, kept.id)  # whatever its status
    session.expire_all()
    assert person_clips(session) == []
    assert [m.lead.id for m in build_board(session, sermon.id).moments] == [theirs.id]
    with pytest.raises(LookupError):
        remove_clip(session, mine.id)


def test_a_removed_clip_doesnt_stop_the_vertical_job(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    words_for_seeded(settings)
    web = client(settings)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            run = finished_run(session, sermon_id)
            sentences = sentences_of_run(session, run)
            theirs = next(c for c in run.candidates if (c.start_index, c.end_index) == (4, 9))
            mine, _ = make_clip(session, run, 27, 32, "Mine", sentences, settings.clips)
            for c in (theirs, mine):
                service.decide(session, c.id, "approve", sentences=sentences, clips=settings.clips)
            ids = [theirs.id, mine.id]
            remove_clip(session, mine.id)
    finally:
        engine.dispose()
    made = []

    def fake_render(ffmpeg, ffprobe, clip, vertical_settings, dest):  # type: ignore[no-untyped-def]
        made.append(clip)
        return dest

    monkeypatch.setattr("churchclips.web.routes.vertical.render_vertical", fake_render)
    monkeypatch.setattr("churchclips.web.routes.vertical.find_ffmpeg", lambda s: Path("ffmpeg"))
    job = vertical._render_job(SimpleNamespace(app=web.app), ids, "after-removal")  # type: ignore[arg-type]
    for _ in range(100):
        if job.status != "running":
            break
        time.sleep(0.05)
    assert job.status == "done", job.message
    assert len(made) == 1


def test_an_approved_one_can_teach_the_finder(
    session: Session, sermon: Sermon, run: Run, settings: Settings
) -> None:
    mine = make(session, run, 27, 32)
    approve(session, settings, mine)
    other = Sermon(
        title="Other", source_path="o.mp4", file_hash="ef" * 32, file_size=1, duration_seconds=1.0
    )
    session.add(other)
    session.flush()
    taught = select_examples(session, other.id)
    assert [e.candidate_id for e in taught] == [mine.id]
    assert taught[0].text == mine.text


def test_old_rows_are_the_finders(settings: Settings) -> None:
    upgrade_database(settings)
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    try:
        with sessions.begin() as session:
            found = add_run(session, make_sermon(session), [(4, 9, 1, "approved")])
            cid = found.candidates[0].id
        command.downgrade(alembic_config(settings), "0009")
        columns = {c["name"] for c in inspect(engine).get_columns("candidates")}
        assert not {"made_by", "reread"} & columns
        upgrade_database(settings)
        with sessions() as session:
            row = session.get(CandidateRow, cid)
            assert row is not None and row.made_by == "finder" and row.reread is None
            assert row.status == "approved"
    finally:
        engine.dispose()


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_making_it_again_after_a_decision_leaves_it_alone(
    session: Session, run: Run, settings: Settings, decision: str
) -> None:
    first = make(session, run, 27, 32)
    if decision == "approve":
        approve(session, settings, first)
    else:
        service.decide(
            session, first.id, "reject", "weak_opening", sentences=SENTENCES, clips=settings.clips
        )
    status = first.status
    again, new = make_clip(session, run, 27, 32, "", SENTENCES, settings.clips)
    assert again.id == first.id and new is False and again.status == status != "proposed"


def test_a_title_a_person_wrote_is_never_flagged_as_long(session: Session, run: Run) -> None:
    long = "A title that the person chose to write, and it runs on well past sixty characters"
    c = make(session, run, 27, 32, long)
    assert c.title == long
    assert not [f for f in c.flags if f.startswith("title is")]
    service.nudge(session, c.id, "end", 1, SENTENCES, ClipSettings())
    assert not [f for f in c.flags if f.startswith("title is")]  # the same after a nudge


def test_a_title_cut_to_fit_is_not_flagged_either(session: Session, run: Run) -> None:
    c = make(session, run, 27, 32)
    service.nudge(session, c.id, "end", 1, SENTENCES, ClipSettings())
    assert not [f for f in c.flags if f.startswith("title is")]


def test_one_no_model_error_is_shared() -> None:
    from churchclips.web.routes import add, reread

    assert add.NoModelError is reread.NoModelError
