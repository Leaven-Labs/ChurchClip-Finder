from __future__ import annotations

import pytest

from churchclips.eval.matching import coverage, overall_found_at_k, score_sermon
from churchclips.finder import Candidate


def cand(start: float, end: float) -> Candidate:
    return Candidate(0, 0, start, end, "text")


def test_coverage() -> None:
    assert coverage(10, 40, cand(10, 40)) == 1
    assert coverage(10, 40, cand(25, 60)) == pytest.approx(0.5)
    assert coverage(10, 40, cand(0, 5)) == 0
    assert coverage(10, 40, cand(0, 100)) == 1


def test_exactly_half_covered_counts_as_found() -> None:
    score = score_sermon([(10.0, 40.0)], [cand(25.0, 55.0)])
    assert score.found == 1
    assert score.matched_by == [0]


def test_just_under_half_is_a_miss() -> None:
    score = score_sermon([(10.0, 40.0)], [cand(25.3, 55.0)])
    assert score.found == 0
    assert score.misses == [0]
    assert score.surprises == [0]


def test_best_candidate_is_reported() -> None:
    score = score_sermon([(100.0, 130.0)], [cand(110, 140), cand(95, 128), cand(0, 30)])
    assert score.matched_by == [1]
    # Candidate 0 also covers more than half, so it is no surprise; candidate 2 is.
    assert score.surprises == [2]


def test_one_candidate_can_find_two_golden_clips() -> None:
    score = score_sermon([(10.0, 20.0), (22.0, 30.0)], [cand(8, 32)])
    assert score.found == 2
    assert score.found_at_k == 1
    assert score.surprises == []


def test_no_candidates_and_no_golden() -> None:
    none_shown = score_sermon([(10.0, 40.0)], [])
    assert (none_shown.found, none_shown.misses) == (0, [0])
    nothing = score_sermon([], [cand(0, 30)])
    assert nothing.found_at_k is None
    assert nothing.surprises == [0]


def test_overall_is_pooled_over_clips() -> None:
    a = score_sermon([(0.0, 30.0)], [cand(0, 30)])  # 1 of 1
    b = score_sermon([(0.0, 30.0), (100.0, 130.0), (200.0, 230.0)], [cand(0, 30)])  # 1 of 3
    assert overall_found_at_k([a, b]) == pytest.approx(2 / 4)
    assert overall_found_at_k([]) is None
