from __future__ import annotations

import json
from pathlib import Path

import pytest

from churchclips.segment import format_timecode, split_sentences
from churchclips.segment.sentences import ends_sentence
from churchclips.transcribe import Word

FIXTURES = Path(__file__).parent / "fixtures" / "words"


def load(name: str) -> list[Word]:
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return [Word.from_dict(w) for w in data]


def texts(sentences) -> list[str]:  # type: ignore[no-untyped-def]
    return [s.text for s in sentences]


def test_splits_on_end_punctuation_but_not_abbreviations() -> None:
    sentences = split_sentences(load("basic"))
    assert texts(sentences) == [
        "Good morning, church.",
        "Mr. Jones and Dr. Lee walked to St. Mark's today.",
        "Amen.",
        "Right?",
        'She said, "Go home."',
        "Then she left, and",
    ]
    assert [s.index for s in sentences] == list(range(6))


def test_word_ranges_and_times_come_from_the_words() -> None:
    words = load("basic")
    sentences = split_sentences(words)
    assert [(s.first_word, s.last_word) for s in sentences] == [
        (0, 2),
        (3, 12),
        (13, 13),
        (14, 14),
        (15, 18),
        (19, 22),
    ]
    for s in sentences:
        assert s.start == words[s.first_word].start
        assert s.end == words[s.last_word].end
    # Every word belongs to exactly one sentence, in order.
    covered = [i for s in sentences for i in range(s.first_word, s.last_word + 1)]
    assert covered == list(range(len(words)))


def test_one_word_sentences_are_kept() -> None:
    amen, right = split_sentences(load("basic"))[2:4]
    assert (amen.text, right.text) == ("Amen.", "Right?")
    assert amen.duration == pytest.approx(0.3)


def test_pauses_between_sentences_and_at_the_ends() -> None:
    words = load("basic")
    sentences = split_sentences(words, audio_seconds=20.0)
    first, second, amen = sentences[:3]
    assert first.pause_before == pytest.approx(0.5)  # from the start of the audio
    assert first.pause_after == pytest.approx(0.7)
    assert second.pause_before == first.pause_after
    assert amen.pause_after == pytest.approx(0.5)
    assert sentences[-1].pause_after == pytest.approx(20.0 - words[-1].end)


def test_last_pause_is_zero_without_audio_length() -> None:
    assert split_sentences(load("basic"))[-1].pause_after == 0.0


def test_run_on_sentence_splits_at_its_longest_pause() -> None:
    words = load("runon_pause")
    assert words[-1].end - words[0].start > 30
    sentences = split_sentences(words)
    assert [(s.first_word, s.last_word) for s in sentences] == [(0, 24), (25, 59)]
    assert all(s.duration <= 20 for s in sentences)
    assert sentences[0].pause_after == pytest.approx(0.9)


def test_run_on_without_pauses_splits_at_the_comma_nearest_the_middle() -> None:
    sentences = split_sentences(load("runon_commas"))
    assert [(s.first_word, s.last_word) for s in sentences] == [(0, 28), (29, 59)]
    assert sentences[0].text.endswith("word,")
    assert all(s.duration <= 20 for s in sentences)


def test_run_on_without_pause_or_comma_stays_whole() -> None:
    sentences = split_sentences(load("runon_plain"))
    assert len(sentences) == 1
    assert sentences[0].duration > 29


def test_long_pieces_split_again_until_they_fit() -> None:
    words = load("runon_commas")
    sentences = split_sentences(words, max_seconds=10)
    assert len(sentences) > 2
    covered = [i for s in sentences for i in range(s.first_word, s.last_word + 1)]
    assert covered == list(range(len(words)))


def test_split_threshold_is_respected() -> None:
    # A 0.9 s pause is not enough when the minimum is 1 s: fall back to commas.
    sentences = split_sentences(load("runon_pause"), min_split_pause=1.0)
    assert sentences[0].text.endswith("word,")


def test_text_is_the_words_exactly() -> None:
    words = load("basic")
    joined = " ".join(s.text for s in split_sentences(words))
    assert joined == "".join(w.text for w in words).strip()


def test_empty_input() -> None:
    assert split_sentences([]) == []


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        (" today.", True),
        (" Right?", True),
        (" Amen!", True),
        (' home."', True),
        (" (amen.)", True),
        (" home.”", True),
        (" Mr.", False),
        (" st.", False),
        (" e.g.", False),
        (" church,", False),
        (" 3.5", False),
        (" well", False),
    ],
)
def test_ends_sentence(token: str, expected: bool) -> None:
    assert ends_sentence(token) is expected


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(0, "00:00:00.0"), (59.96, "00:01:00.0"), (3725.46, "01:02:05.5"), (-1, "00:00:00.0")],
)
def test_format_timecode(seconds: float, expected: str) -> None:
    assert format_timecode(seconds) == expected
