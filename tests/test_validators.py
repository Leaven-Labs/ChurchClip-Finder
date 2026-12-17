"""Every problem with a clip is reported, so a missing answer is never hidden."""

from churchclips.finder.schemas import Proposal, SermonMap
from churchclips.finder.validators import problems, rejection, with_answers

SETUP = {
    "summary": "earn it",
    "raise_start": 20,
    "raise_end": 21,
    "answer_start": 22,
    "answer_end": 24,
}


def sermon_map(setups=(), excluded=()) -> SermonMap:
    return SermonMap.model_validate(
        {
            "big_idea": "grace",
            "points": [],
            "stories": [],
            "setups": list(setups),
            "excluded": list(excluded),
        }
    )


def clip(start: int, end: int) -> Proposal:
    return Proposal(start=start, end=end, kind="other", idea="idea", why="because", title="A title")


def test_too_long_does_not_hide_a_missing_answer():
    found = problems(clip(12, 21), 60, sermon_map(setups=[SETUP]), 52.0, 20, 45)
    assert [p.code for p in found] == ["too_long", "unanswered_setup"]


def test_rejection_is_still_the_first_problem():
    first = rejection(clip(12, 21), 60, sermon_map(setups=[SETUP]), 52.0, 20, 45)
    assert first.startswith("too long")


def test_bad_range_is_the_only_problem():
    found = problems(clip(70, 75), 60, sermon_map(), None, 20, 45)
    assert [p.code for p in found] == ["range"]


def test_too_short_and_every_excluded_range_are_reported():
    excluded = [
        {"start": 1, "end": 3, "reason": "announcements"},
        {"start": 4, "end": 5, "reason": "prayer"},
    ]
    found = problems(clip(2, 5), 60, sermon_map(excluded=excluded), 10.0, 20, 45)
    assert [p.code for p in found] == ["too_short", "excluded", "excluded"]


def test_a_good_clip_has_no_problems():
    assert problems(clip(30, 35), 60, sermon_map(setups=[SETUP]), 30.0, 20, 45) == []
    assert rejection(clip(30, 35), 60, sermon_map(setups=[SETUP]), 30.0, 20, 45) is None


def test_answers_are_included_wherever_they_are():
    assert with_answers(18, 21, sermon_map(setups=[SETUP])) == (18, 24)  # later
    early = {**SETUP, "answer_start": 10, "answer_end": 12}
    assert with_answers(18, 21, sermon_map(setups=[early])) == (10, 21)  # earlier
    second = {**SETUP, "raise_start": 24, "raise_end": 25, "answer_start": 26, "answer_end": 29}
    assert with_answers(18, 21, sermon_map(setups=[second, SETUP])) == (18, 29)  # leads to another
    assert with_answers(30, 35, sermon_map(setups=[SETUP])) == (30, 35)  # nothing to do


def test_a_problem_carries_its_facts_without_changing_equality():
    from churchclips.finder.validators import Problem

    found = problems(clip(30, 35), 60, sermon_map(), 52.0, 20, 45)
    assert found == [Problem("too_long", "too long (52.0 s; maximum 45 s)")]
    assert (found[0].length, found[0].limit) == (52.0, 45)
