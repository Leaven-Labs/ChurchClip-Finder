from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from churchclips.core.database import make_engine, make_session_factory, upgrade_database
from churchclips.core.models import CandidateRow, Run, Sermon
from churchclips.core.settings import Settings
from churchclips.review.board import Board, Moment, approved_clips, build_board
from tests.board_fixture import add_run, add_transcript, make_sermon
from tests.test_web import seed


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


def ranges(clips: list[CandidateRow]) -> list[tuple[int, int]]:
    return [(c.start_index, c.end_index) for c in clips]


def lead_ids(board: Board) -> list[int]:
    return [m.lead.id for m in board.moments]


def only_moment(board: Board) -> Moment:
    assert len(board.moments) == 1
    return board.moments[0]


def test_same_moment_from_two_runs_is_one(session: Session, sermon: Sermon) -> None:
    old = add_run(session, sermon, [(4, 9, 1, "proposed")], model="first")
    new = add_run(session, sermon, [(5, 9, 1, "proposed")])
    moment = only_moment(build_board(session, sermon.id))
    assert moment.lead.run_id == new.id
    assert [o.run_id for o in moment.others] == [old.id]
    assert moment.found_in == 2
    assert moment.found_again is False


def test_a_decision_leads_over_a_newer_run(session: Session, sermon: Sermon) -> None:
    old = add_run(session, sermon, [(4, 9, 1, "approved")], model="first")
    add_run(session, sermon, [(5, 9, 1, "proposed")])
    moment = only_moment(build_board(session, sermon.id))
    assert moment.lead.run_id == old.id and moment.lead.status == "approved"
    assert len(moment.others) == 1 and moment.found_in == 2


def test_an_unranked_decision_does_not_count_as_shown(session: Session, sermon: Sermon) -> None:
    add_run(session, sermon, [(4, 9, None, "approved")], model="first")
    add_run(session, sermon, [(5, 9, 1, "proposed")])
    moment = only_moment(build_board(session, sermon.id))
    assert moment.lead.status == "approved"
    assert moment.found_in == 1


def test_two_approved_versions_both_show(session: Session, sermon: Sermon) -> None:
    add_run(session, sermon, [(5, 9, 1, "approved")], model="first")
    add_run(session, sermon, [(4, 9, 1, "approved")])
    board = build_board(session, sermon.id)
    assert len(board.moments) == 2
    assert all(m.lead.status == "approved" and not m.others for m in board.moments)
    assert ranges(approved_clips(board)) == [(4, 9), (5, 9)]


def test_rejected_then_found_again(session: Session, sermon: Sermon) -> None:
    add_run(session, sermon, [(4, 9, 1, "rejected")], model="first")
    add_run(session, sermon, [(5, 9, 1, "proposed")])
    moment = only_moment(build_board(session, sermon.id))
    assert moment.lead.status == "rejected"
    assert moment.found_again is True and moment.found_in == 2


def test_rejected_and_not_shown_again(session: Session, sermon: Sermon) -> None:
    add_run(session, sermon, [(4, 9, 1, "rejected")], model="first")
    add_run(session, sermon, [(5, 9, None, "proposed"), (30, 35, 1, "proposed")])
    board = build_board(session, sermon.id)
    rejected = next(m for m in board.moments if m.lead.status == "rejected")
    assert rejected.found_again is False and rejected.found_in == 1
    assert ranges(board.worth_a_look) == [(5, 9)]


def test_overlaps_are_never_chained(session: Session, sermon: Sermon) -> None:
    add_run(session, sermon, [(8, 13, 1, "proposed")], model="oldest")
    add_run(session, sermon, [(6, 11, 1, "proposed")], model="middle")
    add_run(session, sermon, [(4, 9, 1, "proposed")], model="newest")
    board = build_board(session, sermon.id)
    assert [(m.lead.start_index, len(m.others)) for m in board.moments] == [(4, 1), (8, 0)]
    assert [(o.start_index, o.end_index) for o in board.moments[0].others] == [(6, 11)]


def test_clips_of_one_run_never_fold_together(session: Session, sermon: Sermon) -> None:
    add_run(session, sermon, [(4, 9, 1, "proposed"), (5, 9, 2, "proposed")])
    board = build_board(session, sermon.id)
    assert len(board.moments) == 2 and all(not m.others for m in board.moments)


def test_a_nudge_does_not_move_a_card(session: Session, sermon: Sermon) -> None:
    add_run(session, sermon, [(4, 9, 1, "proposed")], model="first")
    new = add_run(session, sermon, [(5, 9, 1, "proposed")])
    before = build_board(session, sermon.id)
    new.candidates[0].edited_start_index = 30
    new.candidates[0].edited_end_index = 35
    session.flush()
    after = build_board(session, sermon.id)
    assert lead_ids(after) == lead_ids(before)
    assert only_moment(after).found_in == 2 and len(only_moment(after).others) == 1


def test_order_is_newest_run_then_earlier(session: Session, sermon: Sermon) -> None:
    add_run(session, sermon, [(10, 15, 1, "proposed"), (20, 25, 2, "proposed")], model="first")
    add_run(session, sermon, [(30, 35, 1, "proposed"), (40, 45, 2, "proposed")])
    board = build_board(session, sermon.id)
    assert [(m.lead.start_index) for m in board.moments] == [30, 40, 10, 20]


def test_decisions_survive_a_new_transcript(session: Session, sermon: Sermon) -> None:
    old = add_run(session, sermon, [(4, 9, 1, "approved")], model="first")
    newer = add_transcript(session, sermon, shift=3)
    new = add_run(session, sermon, [(7, 12, 1, "proposed")], transcript=newer)
    board = build_board(session, sermon.id)
    moment = only_moment(board)
    assert moment.lead.run_id == old.id and moment.lead.status == "approved"
    assert [o.run_id for o in moment.others] == [new.id]
    assert moment.found_in == 2
    assert [c.id for c in approved_clips(board)] == [moment.lead.id]


def test_shown_clips_of_an_older_transcript_stay_listed(session: Session, sermon: Sermon) -> None:
    add_run(session, sermon, [(4, 9, 1, "proposed"), (20, 25, 2, "rejected")], model="first")
    newer = add_transcript(session, sermon, shift=3)
    add_run(session, sermon, [(33, 38, 1, "proposed")], transcript=newer)
    board = build_board(session, sermon.id)
    assert sorted(m.lead.start_index for m in board.moments) == [4, 20, 33]


def test_a_rejected_clip_still_collects_later_versions(session: Session, sermon: Sermon) -> None:
    add_run(session, sermon, [(6, 11, 1, "rejected")], model="one")
    add_run(session, sermon, [(8, 13, 1, "approved")], model="two")
    add_run(session, sermon, [(4, 9, 1, "proposed")], model="three")
    board = build_board(session, sermon.id)
    assert len(board.moments) == 2
    rejected = next(m for m in board.moments if m.lead.status == "rejected")
    assert [(o.start_index, o.end_index) for o in rejected.others] == [(4, 9)]
    assert rejected.found_again is True and rejected.found_in == 3


def test_undo_on_an_older_transcript_keeps_the_clip_listed(
    session: Session, sermon: Sermon
) -> None:
    old = add_run(session, sermon, [(4, 9, None, "approved")], model="first")
    newer = add_transcript(session, sermon, shift=3)
    add_run(session, sermon, [(33, 38, 1, "proposed")], transcript=newer)
    assert [c.id for c in approved_clips(build_board(session, sermon.id))] == [old.candidates[0].id]
    old.candidates[0].status = "proposed"
    session.flush()
    board = build_board(session, sermon.id)
    assert [c.id for c in board.worth_a_look] == [old.candidates[0].id]


def test_two_rejected_clips_of_one_moment_both_lead(session: Session, sermon: Sermon) -> None:
    add_run(session, sermon, [(4, 9, 1, "rejected")], model="first")
    add_run(session, sermon, [(5, 9, 1, "rejected")])
    board = build_board(session, sermon.id)
    assert len(board.moments) == 2 and all(not m.others for m in board.moments)


def test_found_in_does_not_change_when_a_clip_is_approved(session: Session, sermon: Sermon) -> None:
    old = add_run(session, sermon, [(4, 9, 1, "proposed")], model="first")
    new = add_run(session, sermon, [(5, 9, 1, "proposed")])
    assert only_moment(build_board(session, sermon.id)).found_in == 2
    new.candidates[0].status = "approved"
    session.flush()
    assert only_moment(build_board(session, sermon.id)).found_in == 2
    old.candidates[0].status = "approved"
    session.flush()
    board = build_board(session, sermon.id)
    assert len(board.moments) == 2 and [m.found_in for m in board.moments] == [2, 2]


def test_a_nudged_clip_with_an_impossible_range_is_still_listed(
    session: Session, sermon: Sermon
) -> None:
    run = add_run(session, sermon, [(30, 35, None, "approved")])
    c = run.candidates[0]
    c.start_index, c.end_index = 70, 75  # the model's range was outside the sermon
    session.flush()
    board = build_board(session, sermon.id)
    assert [x.id for x in approved_clips(board)] == [c.id] and board.unusable == []


def test_new_transcript_without_a_new_run(session: Session, sermon: Sermon) -> None:
    old = add_run(session, sermon, [(4, 9, 1, "proposed"), (20, 25, 2, "proposed")])
    before = build_board(session, sermon.id)
    add_transcript(session, sermon, shift=3)
    after = build_board(session, sermon.id)
    assert after.run is not None and after.run.id == old.id
    assert lead_ids(after) == lead_ids(before) and len(after.moments) == 2


def test_failed_rerun_changes_nothing(session: Session, sermon: Sermon) -> None:
    add_run(session, sermon, [(4, 9, 1, "proposed"), (20, 25, None, "proposed")])
    before = build_board(session, sermon.id)
    failed = add_run(session, sermon, [(4, 9, 1, "proposed")], status="failed")
    after = build_board(session, sermon.id)
    assert failed.id in [r.id for r in after.runs]
    assert after.run is before.run
    assert lead_ids(after) == lead_ids(before)
    assert [m.found_in for m in after.moments] == [m.found_in for m in before.moments]
    assert [c.id for c in after.worth_a_look] == [c.id for c in before.worth_a_look]


def test_single_run_view_and_unknown_run(session: Session, sermon: Sermon) -> None:
    old = add_run(session, sermon, [(4, 9, 1, "proposed")], model="first")
    new = add_run(session, sermon, [(5, 9, 1, "proposed"), (30, 35, 2, "proposed")])
    failed = add_run(session, sermon, [], status="failed")

    one = build_board(session, sermon.id, old.id)
    assert one.only is True and one.run is not None and one.run.id == old.id
    assert [c.run_id for m in one.moments for c in [m.lead, *m.others]] == [old.id]
    assert [r.id for r in one.runs] == [failed.id, new.id, old.id]

    for run_id in (9999, failed.id):
        combined = build_board(session, sermon.id, run_id)
        assert combined.only is False and combined.run is not None and combined.run.id == new.id
        assert len(combined.moments) == 2


def test_second_chance_groups(settings: Settings, tmp_path: Path) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    engine = make_engine(settings)
    with make_session_factory(engine)() as session:
        sermon = session.get(Sermon, sermon_id)
        assert sermon is not None
        board = build_board(session, sermon_id)
        assert ranges(board.worth_a_look) == [(26, 31), (34, 39), (50, 55)]
        assert ranges(board.needs_a_fix) == [(2, 7), (18, 23), (41, 48)]
        assert ranges(board.unusable) == [(70, 75)]
        assert len(board.moments) == 4

        # A newer run that holds one of the same ranges takes it over.
        newer = add_run(session, sermon, [(26, 31, None, "proposed")])
        board = build_board(session, sermon_id)
        assert ranges(board.worth_a_look) == [(26, 31), (34, 39), (50, 55)]
        assert board.worth_a_look[0].run_id == newer.id
        assert {c.run_id for c in board.worth_a_look[1:]} == {run_id}
    engine.dispose()


def test_a_range_already_in_a_moment_is_not_offered_again(session: Session, sermon: Sermon) -> None:
    add_run(session, sermon, [(4, 9, 1, "proposed")], model="first")
    add_run(session, sermon, [(4, 9, None, "proposed")])
    board = build_board(session, sermon.id)
    assert board.worth_a_look == []


def test_a_nudged_clip_is_listed_even_when_a_newer_run_proposes_the_same_range(
    session: Session, sermon: Sermon
) -> None:
    older = add_run(session, sermon, [(26, 31, None, "proposed")], model="first")
    newer = add_run(session, sermon, [(26, 31, None, "proposed")])
    board = build_board(session, sermon.id)
    assert [c.run_id for c in board.worth_a_look] == [newer.id]  # not nudged: once

    nudged = older.candidates[0]
    nudged.edited_start_index, nudged.edited_end_index = 26, 32
    session.flush()
    board = build_board(session, sermon.id)
    assert sorted(c.run_id for c in board.worth_a_look) == [older.id, newer.id]


def test_a_clip_without_times_is_unusable_even_if_rejected(
    session: Session, sermon: Sermon
) -> None:
    run = add_run(session, sermon, [(4, 9, 1, "proposed"), (30, 35, None, "proposed")])
    bad = run.candidates[1]
    bad.start_index, bad.end_index = 70, 75
    bad.start_time = bad.end_time = None
    bad.status = "rejected"
    session.flush()
    board = build_board(session, sermon.id)
    assert [c.id for c in board.unusable] == [bad.id]
    assert len(board.moments) == 1 and board.worth_a_look == []


def test_no_finished_run(session: Session, sermon: Sermon) -> None:
    empty = build_board(session, sermon.id)
    assert empty.run is None and empty.runs == [] and empty.only is False

    failed = add_run(session, sermon, [], status="failed")
    board = build_board(session, sermon.id, failed.id)
    assert board.run is None and [r.id for r in board.runs] == [failed.id]
    assert board.moments == [] and board.worth_a_look == []
    assert board.needs_a_fix == [] and board.unusable == []
    assert approved_clips(board) == []


def test_unknown_sermon(session: Session) -> None:
    with pytest.raises(LookupError):
        build_board(session, 12345)


def test_building_the_board_changes_nothing(session: Session, sermon: Sermon) -> None:
    add_run(session, sermon, [(4, 9, 1, "approved"), (20, 25, None, "proposed")], model="first")
    add_run(session, sermon, [(5, 9, 1, "proposed")])
    session.commit()
    build_board(session, sermon.id)
    assert not session.dirty and not session.new and not session.deleted
    assert session.query(Run).count() == 2
