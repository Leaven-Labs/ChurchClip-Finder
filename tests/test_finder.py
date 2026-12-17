from __future__ import annotations

import json
import time

import numpy as np
import pytest

from churchclips.core.settings import Settings
from churchclips.finder.cutpoints import cut_points, quietest_point
from churchclips.finder.llm_finder import LLMFinder, numbered_transcript
from churchclips.finder.ranking import Rankable, rank
from churchclips.finder.structured import InvalidAnswer
from tests.finder_fixture import FIXTURES, recorded, synthetic_sentences

SENTENCES = synthetic_sentences()


def run(settings: Settings, provider=None, shown: int = 8):  # type: ignore[no-untyped-def]
    finder = LLMFinder(settings, provider or recorded())
    return finder, finder.run(SENTENCES, shown=shown)


def by_range(result, start: int, end: int):  # type: ignore[no-untyped-def]
    return next(a for a in result.assessed if (a.proposal.start, a.proposal.end) == (start, end))


def test_full_run_shows_the_best_varied_candidates(settings: Settings) -> None:
    _, result = run(settings)
    shown = [(c.start_sentence, c.end_sentence) for c in result.shown]
    # Scores: 4-9 = 14, 27-32 = 13, 56-59 = 12, 10-15 = 9 (26-31 is a duplicate).
    assert shown == [(4, 9), (27, 32), (56, 59), (10, 15)]
    assert [by_range(result, *r).rank for r in shown] == [1, 2, 3, 4]
    assert result.sermon_map is not None
    assert result.sermon_map.big_idea.startswith("Grace")


def test_times_and_text_come_from_the_transcript(settings: Settings) -> None:
    _, result = run(settings)
    first = result.shown[0]
    assert first.text.startswith("Have you ever met a lighthouse keeper?")
    s4, s9 = SENTENCES[4], SENTENCES[9]
    # Cut points: 0.25 s (half the 0.5 s pause) outside the words, never inside them.
    assert first.start == pytest.approx(s4.start - 0.25)
    assert first.end == pytest.approx(s9.end + 0.25)
    assert first.label == "The lighthouse keeper"


def test_but_he_opening_is_flagged_not_rejected(settings: Settings) -> None:
    _, result = run(settings)
    item = by_range(result, 10, 15)
    assert item.rejected is None
    assert item.flags == ["opens with a connective ('but')"]


def test_setup_without_its_answer_is_rejected(settings: Settings) -> None:
    _, result = run(settings)
    item = by_range(result, 18, 23)
    assert item.rejected is not None
    assert "without its whole answer (22-24)" in item.rejected
    assert item.cold_read is None  # never sent to the cold read


def test_46_second_clip_is_rejected(settings: Settings) -> None:
    _, result = run(settings)
    item = by_range(result, 41, 48)
    assert item.length == pytest.approx(46.0)
    assert item.rejected == "too long (46.0 s; maximum 45 s)"


def test_overlapping_candidates_keep_the_higher_score(settings: Settings) -> None:
    _, result = run(settings)
    loser = by_range(result, 26, 31)
    assert loser.rank is None
    assert loser.dropped is not None and loser.dropped.startswith("duplicate")


def test_excluded_and_out_of_range(settings: Settings) -> None:
    _, result = run(settings)
    assert "overlaps excluded sentences 0-3" in (by_range(result, 2, 7).rejected or "")
    bad = by_range(result, 70, 75)
    assert "outside 0-59" in (bad.rejected or "")
    assert bad.cut_start is None


def test_misread_and_inconsistent_candidates_are_dropped(settings: Settings) -> None:
    _, result = run(settings)
    assert (by_range(result, 34, 39).dropped or "").startswith("high misread risk")
    assert (by_range(result, 50, 55).dropped or "").startswith("inconsistent")


def test_cold_read_sees_only_the_clip(settings: Settings) -> None:
    provider = recorded()
    _, result = run(settings, provider)
    reads = [r for r in provider.asked if r.purpose == "coldread"]
    assert len(reads) == 7
    for request, item in zip(
        reads, [a for a in result.assessed if a.cold_read is not None], strict=True
    ):
        assert request.blocks == [f"<clip>\n{item.text}\n</clip>"]
        assert "<transcript>" not in request.system
        assert request.light
    clip = reads[0].blocks[0]
    assert "lighthouse keeper" in clip
    assert "Hear the reading" not in clip and "Sentence number 10" not in clip


def test_passes_share_the_cached_transcript(settings: Settings) -> None:
    provider = recorded()
    run(settings, provider)
    map_req, cand_req = provider.asked[0], provider.asked[1]
    assert (map_req.purpose, cand_req.purpose) == ("map", "candidates")
    assert map_req.system == cand_req.system
    assert map_req.blocks[0] == cand_req.blocks[0] == numbered_transcript(SENTENCES)
    assert map_req.cache_first_block and cand_req.cache_first_block
    assert "<sermon_map>" in cand_req.blocks[1]
    assert "about 15 candidate clips" in cand_req.blocks[1]
    assert "20\u201345 seconds" in cand_req.blocks[1]


def test_numbered_transcript_gives_start_times() -> None:
    line = numbered_transcript(SENTENCES).splitlines()[5]
    assert line == "[4] (00:23.0, 5.0 s) Have you ever met a lighthouse keeper?"


def test_invalid_json_is_retried_once(settings: Settings) -> None:
    provider = recorded(
        map=["this is not JSON", (FIXTURES / "map.json").read_text(encoding="utf-8")]
    )
    _, result = run(settings, provider)
    maps = [r for r in provider.asked if r.purpose == "map"]
    assert len(maps) == 2
    assert "could not be used: it was not valid JSON" in maps[1].blocks[-1]
    assert result.shown


def test_invalid_json_twice_fails_the_run(settings: Settings) -> None:
    provider = recorded(map=["{", "{"])
    finder = LLMFinder(settings, provider)
    with pytest.raises(InvalidAnswer, match="unusable twice"):
        finder.run(SENTENCES, shown=8)
    assert finder.last_run is not None and finder.last_run.sermon_map is None


def test_empty_candidate_list_is_sent_back(settings: Settings) -> None:
    provider = recorded(
        candidates=[
            '{"candidates": []}',
            (FIXTURES / "candidates.json").read_text(encoding="utf-8"),
        ]
    )
    _, result = run(settings, provider)
    retry = [r for r in provider.asked if r.purpose == "candidates"][1]
    assert "it proposed no candidates" in retry.blocks[-1]
    assert result.shown


def test_raw_answers_are_kept(settings: Settings) -> None:
    provider = recorded(map=["oops", (FIXTURES / "map.json").read_text(encoding="utf-8")])
    _, result = run(settings, provider)
    assert [(r["purpose"], r["attempt"]) for r in result.raw[:3]] == [
        ("map", 1),
        ("map", 2),
        ("candidates", 1),
    ]
    assert result.raw[0]["text"] == "oops"
    assert len(result.raw) == 17  # 2 map + 1 candidates + 7 cold reads + 7 checks


def test_map_ranges_outside_the_sermon_are_sent_back(settings: Settings) -> None:
    bad = json.loads((FIXTURES / "map.json").read_text(encoding="utf-8"))
    bad["points"][0]["end"] = 99
    provider = recorded(map=[json.dumps(bad), (FIXTURES / "map.json").read_text(encoding="utf-8")])
    run(settings, provider)
    retry = [r for r in provider.asked if r.purpose == "map"][1]
    assert "not within sentences 0-59" in retry.blocks[-1]


def test_schema_errors_are_retried(settings: Settings) -> None:
    wrong = json.dumps({"candidates": [{"start": 4, "end": 9, "kind": "sermon"}]})
    provider = recorded(
        candidates=[wrong, (FIXTURES / "candidates.json").read_text(encoding="utf-8")]
    )
    _, result = run(settings, provider)
    assert len(result.shown) == 4


def test_usage_and_cost(settings: Settings) -> None:
    _, result = run(settings)
    # 2 passes + 7 cold reads + 7 consistency checks.
    assert result.usage.calls == 16
    assert result.cost is None  # the recorded model has no price in config
    assert result.answered_by == {"recorded-model"}


def test_shown_limit_keeps_variety(settings: Settings) -> None:
    _, result = run(settings, shown=2)
    assert [(c.start_sentence, c.end_sentence) for c in result.shown] == [(4, 9), (27, 32)]


def test_describe_records_prompt_versions(settings: Settings) -> None:
    finder, _ = run(settings)
    info = finder.describe()
    assert info["prompt_versions"] == {
        "system": "v1",
        "map": "v1",
        "candidates": "v1",
        "coldread": "v1",
        "consistency": "v1",
    }
    assert info["provider"] == "recorded"


# --- ranking -----------------------------------------------------------------------


def test_rank_dedupes_then_spreads_across_groups() -> None:
    items = [
        Rankable(0, 0, 30, 14, "a"),
        Rankable(1, 10, 40, 13, "a"),  # 67% overlap with 0: duplicate
        Rankable(2, 100, 130, 12, "a"),
        Rankable(3, 200, 230, 10, "b"),
    ]
    order, left_out = rank(items, shown=2)
    assert order == [0, 3]  # b gets a place before a's second-best
    assert left_out[1].startswith("duplicate")
    assert left_out[2] == "not in the top shown"


# --- cut points --------------------------------------------------------------------


def test_short_pause_snaps_to_the_quietest_point() -> None:
    from churchclips.segment import Sentence

    sentences = [
        Sentence(0, 1.0, 2.0, "One.", 1.0, 0.2, 0, 0),
        Sentence(1, 2.2, 3.0, "Two.", 0.2, 1.0, 1, 1),
    ]
    rng = np.random.default_rng(0)
    audio = (rng.standard_normal(16_000 * 4) * 0.3).astype(np.float32)
    quiet = int(2.13 * 16_000)
    audio[quiet : quiet + 160] = 0.0  # 10 ms of silence at 2.13-2.14 s
    _, end = cut_points(sentences, 0, 0, audio)
    assert end == pytest.approx(2.135, abs=0.006)
    start, _ = cut_points(sentences, 1, 1, audio)
    assert start == pytest.approx(2.135, abs=0.006)
    # Without audio: the pause midpoint.
    assert cut_points(sentences, 0, 0)[1] == pytest.approx(2.1)


def test_long_pause_uses_lead_in_and_tail() -> None:
    from churchclips.segment import Sentence

    s = [Sentence(0, 5.0, 8.0, "Alone.", 3.0, 3.0, 0, 0)]
    assert cut_points(s, 0, 0) == pytest.approx((4.7, 8.6))


def test_quietest_point_in_a_tiny_gap_is_its_middle() -> None:
    assert quietest_point(np.zeros(16_000, np.float32), 0.5, 0.505) == pytest.approx(0.5025)


def test_run_records_the_clock_time_of_each_step(settings: Settings) -> None:
    _, result = run(settings)
    assert set(result.timings) == {"map", "candidates", "checks", "choose"}
    assert all(seconds >= 0 for seconds in result.timings.values())


def test_checks_are_timed_as_one_stage_not_summed(settings: Settings) -> None:
    class Slow(type(recorded())):  # type: ignore[misc]
        parallel = 4

        def complete(self, request):  # type: ignore[no-untyped-def]
            if request.light:
                time.sleep(0.05)
            return super().complete(request)

    provider = Slow(recorded().answers)
    _, result = run(settings, provider)
    light_calls = sum(1 for r in provider.asked if r.light)
    assert light_calls >= 8
    assert result.timings["checks"] < light_calls * 0.05
