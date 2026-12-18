"""Looks: how captions, titles and end cards are drawn. The words never change."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from churchclips.vertical import draw, fonts
from churchclips.vertical.captions import CaptionWord, chunks, states
from churchclips.vertical.framing import SHAPES
from churchclips.vertical.looks import BUILT_IN, CLASSIC, Look, contrast, look_for_words
from tests import legacy_draw

LONG = ("Unbelievably", "extraordinary", "transformational", "grace.")


def same(a: Image.Image, b: Image.Image) -> bool:
    return a.size == b.size and a.tobytes() == b.tobytes()


def ink(picture: Image.Image) -> tuple[int, int, int, int] | None:
    """The box around everything drawn (not transparent)."""
    return picture.getchannel("A").getbbox()


# --- Classic is today's look -------------------------------------------------------------


def test_classic_draws_the_same_pixels_as_before() -> None:
    assert Look() == CLASSIC and BUILT_IN["classic"] == CLASSIC
    assert same(
        draw.caption(("Grace", "comes", "first."), 1),
        legacy_draw.caption(("Grace", "comes", "first."), 1),
    )
    assert same(draw.caption(LONG, 3, look=CLASSIC), legacy_draw.caption(LONG, 3))
    title = "A title that is long enough to wrap onto two lines"
    assert same(draw.title(title, look=CLASSIC), legacy_draw.title(title))
    assert same(
        draw.end_card("Watch the full message", "Our church", look=CLASSIC),
        legacy_draw.end_card("Watch the full message", "Our church"),
    )


def test_classic_keeps_todays_grouping_of_words() -> None:
    words = [
        CaptionWord(w, i * 0.4, i * 0.4 + 0.3)
        for i, w in enumerate(
            [
                "Grace",
                "comes",
                "first,",
                "and",
                "it",
                "never",
                "runs",
                "out",
                "for",
                "anyone",
                "at",
                "all",
                "today.",
            ]
        )
    ]
    assert chunks(words) == chunks(words, CLASSIC)


# --- other looks -------------------------------------------------------------------------


@pytest.mark.parametrize("key", list(BUILT_IN))
@pytest.mark.parametrize("shape", list(SHAPES))
def test_each_built_in_look_draws_inside_the_frame_in_two_lines(key: str, shape: str) -> None:
    look, size = BUILT_IN[key], SHAPES[shape]
    for active in range(len(LONG)):
        picture = draw.caption(LONG, active, size, look)
        box = ink(picture)
        assert picture.size == size and box is not None
        assert box[0] >= 0 and box[2] <= size[0] and box[3] <= size[1]
    as_words = [CaptionWord(w, i * 0.4, i * 0.4 + 0.3) for i, w in enumerate(LONG)]
    for group in chunks(as_words, look):
        assert draw.caption_lines(tuple(w.text for w in group), size, look) <= 2
    assert draw.title("A clip title", size, look).size == size
    assert draw.end_card("Watch the full message", "Our church", size, look).size == size


def test_pop_leaves_every_other_word_where_it_was() -> None:
    words = ("Grace", "comes", "first.")
    color = Look(highlight="color")
    pop = Look(highlight="pop")
    for active in range(3):
        assert draw.placed(words, active, draw.SIZE, pop) == draw.placed(
            words, active, draw.SIZE, color
        )


def test_all_caps_draws_capitals_and_keeps_the_words() -> None:
    caps = Look(caps=True)
    words = [CaptionWord("Grace", 0.0, 0.5), CaptionWord("abounds.", 0.6, 1.1)]
    assert [s.words for s in states(words, 2.0, caps)] == [s.words for s in states(words, 2.0)]
    assert states(words, 2.0, caps)[0].words == ("Grace", "abounds.")
    assert not same(draw.caption(("Grace",), 0, look=caps), draw.caption(("Grace",), 0))
    assert same(draw.caption(("Grace",), 0, look=caps), draw.caption(("GRACE",), 0))


def test_words_at_a_time_and_size_change_the_grouping() -> None:
    words = [
        CaptionWord(w, i * 0.3, i * 0.3 + 0.25)
        for i, w in enumerate(
            ["God", "is", "faithful", "and", "his", "love", "endures", "for", "ever", "and", "ever"]
        )
    ]
    assert all(len(g) == 1 for g in chunks(words, Look(words=1)))
    assert all(len(g) <= 2 for g in chunks(words, Look(words=2)))
    big, small = chunks(words, Look(size=160, words=4)), chunks(words, Look(size=60, words=4))
    assert len(big) > len(small)


@pytest.mark.parametrize(
    ("shape", "low", "high"),
    [("9:16", 0.45, 0.80), ("4:5", 0.45, 0.80), ("1:1", 0.15, 0.90), ("16:9", 0.15, 0.90)],
)
def test_the_caption_stays_out_of_the_places_shorts_and_reels_cover(
    shape: str, low: float, high: float
) -> None:
    size = SHAPES[shape]
    for asked, kept in ((0.05, low), (0.99, high)):
        box = ink(draw.caption(("Grace",), 0, size, Look(position=asked)))
        expected = ink(draw.caption(("Grace",), 0, size, Look(position=kept)))
        assert box == expected


def test_a_font_without_a_letter_falls_back_for_the_whole_clip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert fonts.covers("instrument-sans", "Grace") is True
    assert fonts.covers("instrument-sans", "中") is False  # not in a Latin font
    look, missing = look_for_words(Look(font="fraunces"), ["Grace", "中文"])
    assert missing and look.font == "instrument-sans" and look.text == Look().text
    look, missing = look_for_words(Look(font="fraunces"), ["Grace"])
    assert not missing and look.font == "fraunces"
    monkeypatch.setitem(fonts.BUNDLED, "gone", ("Gone", "gone-latin.woff2", 400))
    look, missing = look_for_words(Look(font="gone"), ["Grace"])  # its file isn't there
    assert missing and look.font == "instrument-sans"
    assert Look(font="not-a-font").font == "instrument-sans"  # unknown: the default


def test_contrast() -> None:
    assert contrast(Look(text="#ffffff", edge="#ffffff")) == pytest.approx(1.0)
    assert contrast(CLASSIC) > 15
    assert contrast(Look(behind="none", text="#ffffff")) < contrast(CLASSIC)


def test_looks_keep_their_values_in_range() -> None:
    look = Look.model_validate(
        {"size": 400, "words": 9, "position": 2, "text": "red", "behind": "glow", "extra": 1}
    )
    assert (look.size, look.words, look.position) == (160, 4, 0.9)
    assert look.text == CLASSIC.text and look.behind == CLASSIC.behind


def test_a_caption_picture_for_each_state(tmp_path: Path) -> None:
    from churchclips.vertical.render import caption_track

    words = [CaptionWord(w, i * 0.4, i * 0.4 + 0.3) for i, w in enumerate(["Amen", "and", "amen."])]
    track = caption_track(words, 2.0, tmp_path, (1080, 1080), Look(words=1, caps=True))
    pictures = sorted(tmp_path.glob("cap*.png"))
    assert len(pictures) == 3 and track.is_file()
    assert Image.open(pictures[0]).size == (1080, 1080)


def test_every_bundled_font_is_there_with_its_license() -> None:
    keys = [f.key for f in fonts.available()]
    assert keys[: len(fonts.BUNDLED)] == list(fonts.BUNDLED)
    for key in fonts.BUNDLED:
        found = fonts.choice(key)
        assert found is not None and found.path.is_file(), key
        licenses = list(found.path.parent.glob("*-OFL.txt"))
        stem = found.path.name.split("-")[0].split(".")[0].lower().replace("_", "")
        assert any(stem[:5] in p.name.lower() for p in licenses), key
        assert "SIL OPEN FONT LICENSE Version 1.1" in next(
            p for p in licenses if stem[:5] in p.name.lower()
        ).read_text(encoding="utf-8")


@pytest.mark.parametrize("key", list(BUILT_IN))
def test_each_built_in_look_draws_in_its_own_font(key: str) -> None:
    look = BUILT_IN[key]
    drawn, missing = look_for_words(look, ["Grace", "upon", "grace", "Café", "naïve"])
    assert not missing and drawn.font == look.font


def test_a_letter_the_fallback_lacks_picks_a_font_that_has_it() -> None:
    # Instrument Sans here is a Latin-only cut: no "ł". A bundled font that has it is used.
    assert fonts.covers("instrument-sans", "Wałęsa") is False
    look, note = look_for_words(Look(), ["Pray", "for", "Wałęsa"])
    assert look.font != "instrument-sans" and fonts.covers(look.font, "Pray for Wałęsa")
    assert note is not None and fonts.choice(look.font).name in note  # type: ignore[union-attr]
    assert "Instrument Sans" not in note


def test_letters_no_font_has_say_so_honestly() -> None:
    look, note = look_for_words(Look(font="fraunces"), ["Grace", "中文"])
    assert look.font == "instrument-sans"
    assert note is not None and "boxes" in note and "uses Instrument Sans" not in note
