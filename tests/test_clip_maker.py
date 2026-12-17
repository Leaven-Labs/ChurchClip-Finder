"""Picking sentences on the review page to make a clip, through the real routes."""

from __future__ import annotations

import html
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from churchclips.core.database import make_engine, make_session_factory
from churchclips.core.models import CandidateRow, Run, Sermon
from churchclips.core.settings import Settings
from churchclips.review.own_clips import remove_clip
from churchclips.web.cards import clock_length
from churchclips.web.routes import actions, vertical
from churchclips.web.routes.common import sentences_of_run
from churchclips.web.routes.own_clips import paragraphs
from tests.board_fixture import add_run, add_transcript
from tests.finder_fixture import synthetic_sentences
from tests.helpers import evenly, make_sentences
from tests.test_web import candidate, client, seed

FIND_FIRST = "Find clips first. Then you can also make your own."


@contextmanager
def database(settings: Settings) -> Iterator[Session]:
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            yield session
    finally:
        engine.dispose()


def own_clips(settings: Settings) -> list[CandidateRow]:
    with database(settings) as session:
        query = select(CandidateRow).where(CandidateRow.made_by == "person")
        return list(session.scalars(query.order_by(CandidateRow.id)))


def check(c: TestClient, sermon_id: int, run_id: int, start: int, end: int) -> str:
    response = c.get(
        f"/sermons/{sermon_id}/clip-maker/check", params={"run": run_id, "start": start, "end": end}
    )
    assert response.status_code == 200
    return html.unescape(response.text)


def make(
    c: TestClient,
    sermon_id: int,
    run_id: int,
    start: int,
    end: int,
    title: str = "",
    here: str = "",
) -> str:
    """``here`` is the cards the page has, as it would send them."""
    response = c.post(
        f"/sermons/{sermon_id}/clip-maker",
        data={"run": run_id, "start": start, "end": end, "title": title, "here": here},
    )
    assert response.status_code == 200
    return html.unescape(response.text)


# --- the transcript ----------------------------------------------------------------------


def test_the_transcript_has_every_sentence_once_in_order(
    settings: Settings, tmp_path: Path
) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    page = client(settings).get(f"/sermons/{sermon_id}/clip-maker").text
    found = re.findall(
        r'<button type="button" class="sentence" data-n="(\d+)"[^>]*>(.*?)</button>', page
    )
    assert [(int(n), html.unescape(text)) for n, text in found] == [
        (s.index, s.text) for s in synthetic_sentences()
    ]
    assert f'name="run" value="{run_id}"' in page
    assert page.count('aria-pressed="false"') == 60
    assert page.count('tabindex="0"') == 1  # one stop for Tab, not sixty
    assert "Click the first sentence, then the last." in page
    assert 'maxlength="80"' in page and "Leave empty to use the first words" in page


def test_a_paragraph_ends_at_a_pause_or_after_eight_sentences() -> None:
    def sizes(sentences: list[Any]) -> list[int]:
        return [len(p.sentences) for p in paragraphs(sentences)]

    assert sizes(evenly(20)) == [8, 8, 4]
    # a pause of exactly a second after the second sentence; just under one after the third
    spans = [(0.0, 2.0), (2.5, 4.0), (5.0, 6.0), (6.99, 8.0)]
    assert sizes(make_sentences(spans)) == [2, 2]
    # after a pause, eight are counted from there
    late = [(0.0, 1.0), *[(3.0 + i, 3.9 + i) for i in range(9)]]
    parts = paragraphs(make_sentences(late))
    assert [len(p.sentences) for p in parts] == [1, 8, 1]
    assert [n for p in parts for n, _ in p.sentences] == list(range(10))
    assert paragraphs(make_sentences([(353.96, 355.0)]))[0].time == "00:05:53"


def test_the_transcript_is_escaped(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    with database(settings) as session:
        transcript = session.get(Sermon, sermon_id).transcripts[0]  # type: ignore[union-attr]
        transcript.sentences[5].text = "<script>alert(1)</script>"
        session.commit()
    page = client(settings).get(f"/sermons/{sermon_id}/clip-maker").text
    assert "<script>" not in page and "&lt;script&gt;alert(1)&lt;/script&gt;" in page


# --- the check ---------------------------------------------------------------------------


def test_the_check_shows_what_the_clip_will_be(settings: Settings, tmp_path: Path) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    shown = check(c, sermon_id, run_id, 27, 32)
    assert own_clips(settings) == []  # it stores nothing
    make(c, sermon_id, run_id, 27, 32)
    clip = own_clips(settings)[0]
    assert clip.start_time is not None and clip.end_time is not None
    assert f"{clock_length(clip.end_time - clip.start_time)} · sentences 27\u201332" in shown
    assert (
        f'<button type="button" class="play" data-start="{clip.start_time}" '
        f'data-end="{clip.end_time}"' in shown
    )
    assert "notice" not in shown


def test_the_check_says_the_answer_is_missing(settings: Settings, tmp_path: Path) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    shown = check(c, sermon_id, run_id, 18, 21)
    assert "Raises something without the pastor's whole answer: " in shown
    assert "You can still make it, then use Include the answer." in shown
    made = make(c, sermon_id, run_id, 18, 21)
    assert "Added to the top of your clips." in made and "Include the answer (makes it" in made


def test_the_check_gives_the_length_problem_in_plain_words(
    settings: Settings, tmp_path: Path
) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    shown = check(client(settings), sermon_id, run_id, 27, 27)
    assert "sentence 27" in shown and "Too short: " in shown
    assert "Include the answer" not in shown


def test_a_backwards_range_is_put_in_order(settings: Settings, tmp_path: Path) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    assert "sentences 27\u201332" in check(c, sermon_id, run_id, 32, 27)
    make(c, sermon_id, run_id, 32, 27)
    clip = own_clips(settings)[0]
    assert (clip.start_index, clip.end_index) == (27, 32)


@pytest.mark.parametrize(("start", "end"), [(55, 60), (-1, 3), (0, 10**30)])
def test_a_range_outside_the_sermon_gets_a_plain_message(
    settings: Settings, tmp_path: Path, start: int, end: int
) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    for answer in (
        check(c, sermon_id, run_id, start, end),
        make(c, sermon_id, run_id, start, end, "Kept title"),
    ):
        assert "Those sentences aren't in this sermon." in answer
    assert 'value="Kept title"' in answer  # what was typed stays
    assert own_clips(settings) == []


def test_a_run_that_is_not_of_this_sermon_gets_a_plain_message(
    settings: Settings, tmp_path: Path
) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    for answer in (
        check(c, sermon_id, run_id + 9, 27, 32),
        make(c, sermon_id, run_id + 9, 27, 32),
    ):
        assert "That run isn't a finished run of this sermon." in answer


def test_wrong_types_are_refused(settings: Settings, tmp_path: Path) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    for wrong in (
        {"run": "x", "start": 1, "end": 2},
        {"run": 10**30, "start": 1, "end": 2},
        {"run": run_id, "start": "", "end": 2},
        {"run": run_id, "start": 1, "end": "1.5"},
        {"run": run_id, "start": 1},
    ):
        assert c.get(f"/sermons/{sermon_id}/clip-maker/check", params=wrong).status_code == 422
        assert c.post(f"/sermons/{sermon_id}/clip-maker", data=wrong).status_code == 422


def test_play_is_left_out_without_a_video_player(settings: Settings, tmp_path: Path) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    (tmp_path / "sermon.mp4").unlink()
    assert c.get(f"/sermons/{sermon_id}/clip-maker").status_code == 200
    shown = check(c, sermon_id, run_id, 27, 32)
    assert "sentences 27\u201332" in shown and "Play" not in shown
    assert "Added to the top" in make(c, sermon_id, run_id, 27, 32)


def test_play_waits_for_the_preview_copy(settings: Settings, tmp_path: Path) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    with database(settings) as session:
        session.get(Sermon, sermon_id).video_codec = "mpeg2video"  # type: ignore[union-attr]
        session.commit()
    c = client(settings)
    assert "Play" not in check(c, sermon_id, run_id, 27, 32)
    with database(settings) as session:
        preview = tmp_path / "preview.mp4"
        preview.write_bytes(b"x")
        session.get(Sermon, sermon_id).proxy_path = str(preview)  # type: ignore[union-attr]
        session.commit()
    assert "Play" in check(c, sermon_id, run_id, 27, 32)


# --- making a clip -----------------------------------------------------------------------


def test_making_a_clip_puts_its_card_first(settings: Settings, tmp_path: Path) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    answer = make(c, sermon_id, run_id, 27, 32, "My <b>pick</b>")
    clip = own_clips(settings)[0]
    picker, card = answer.split('<div id="own-clips" hx-swap-oob="afterbegin">')
    assert "Added to the top of your clips." in picker
    assert 'name="start" value=""' in picker and 'name="end" value=""' in picker
    assert "pick" not in re.findall(r'<input[^>]*name="title"[^>]*>', picker)[0]
    assert 'class="sentence"' not in picker  # the open transcript is not sent again
    assert re.match(rf'\s*<div class="moment">\s*<article id="cand-{clip.id}"', card)
    assert ">Yours</span>" in card and "Remove</button>" in card
    assert "Remove this clip? Any captions you fixed on it go too. Files you've made stay." in card
    assert "pill kind" not in card and ">other<" not in card
    raw = c.get(f"/sermons/{sermon_id}").text
    assert "My <b>pick" not in raw and "My &lt;b&gt;pick" in raw


def test_the_page_lists_undecided_own_clips_in_own_clips(
    settings: Settings, tmp_path: Path
) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    make(c, sermon_id, run_id, 27, 32)
    cid = own_clips(settings)[0].id

    def own_part() -> tuple[str, str]:
        page = c.get(f"/sermons/{sermon_id}").text
        assert page.count(f'id="cand-{cid}"') == 1
        before, _, rest = page.partition('<div id="own-clips">')
        assert "Make your own clip</button>" in before
        own, _, after = rest.partition("</div><!-- /own-clips -->")
        return own, after

    own, after = own_part()
    assert f'id="cand-{cid}"' in own and own.count('class="moment"') == 1
    assert "pill kind" not in own and "pill kind" in after
    c.post(f"/candidates/{cid}/decide", data={"action": "approve"})
    own, after = own_part()
    assert own.strip() == "" and f'id="cand-{cid}"' in after


@pytest.mark.parametrize(
    ("decision", "said"),
    [
        (None, "You already have that clip.</a></p>"),
        ({"action": "approve"}, "You already have that clip.</a> You approved it.</p>"),
        (
            {"action": "reject", "reason": "weak_ending"},
            "You already have that clip.</a> You rejected it.</p>",
        ),
    ],
)
def test_making_it_again_leads_to_the_clip(
    settings: Settings, tmp_path: Path, decision: dict[str, str] | None, said: str
) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    make(c, sermon_id, run_id, 27, 32)
    cid = own_clips(settings)[0].id
    if decision:
        c.post(f"/candidates/{cid}/decide", data=decision)
    here = f"cand-{cid}0 cand-{cid} cand-9"
    answer = make(c, sermon_id, run_id, 32, 27, "Another title", here)
    assert f'<a href="#cand-{cid}">{said}' in answer
    assert "hx-swap-oob" not in answer and "<article" not in answer
    assert len(own_clips(settings)) == 1


@pytest.mark.parametrize("here", ["", "cand-1 cand-2", "{card}0"])
def test_a_clip_made_in_another_tab_brings_its_card(
    settings: Settings, tmp_path: Path, here: str
) -> None:
    """The message links to the card, so a page that doesn't have it gets it."""
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    make(c, sermon_id, run_id, 27, 32)
    cid = own_clips(settings)[0].id
    answer = make(c, sermon_id, run_id, 27, 32, here=here.format(card=f"cand-{cid}"))
    assert f'<a href="#cand-{cid}">You already have that clip.</a>' in answer
    assert answer.count('<div id="own-clips" hx-swap-oob="afterbegin">') == 1
    assert answer.count(f'<article id="cand-{cid}"') == 1
    assert len(own_clips(settings)) == 1


def test_a_new_clip_always_brings_its_card(settings: Settings, tmp_path: Path) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    everything = " ".join(f"cand-{n}" for n in range(200))
    answer = make(client(settings), sermon_id, run_id, 27, 32, here=everything)
    assert answer.count(f'<article id="cand-{own_clips(settings)[0].id}"') == 1


def test_a_removed_clips_number_is_never_used_again(settings: Settings, tmp_path: Path) -> None:
    """A card left open in another tab must not act on a newer clip."""
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    make(c, sermon_id, run_id, 27, 32)
    first = own_clips(settings)[0].id
    c.post(f"/candidates/{first}/remove")
    make(c, sermon_id, run_id, 40, 45)
    assert own_clips(settings)[0].id > first
    assert c.post(f"/candidates/{first}/decide", data={"action": "approve"}).status_code == 404


def test_the_bar_cannot_be_typed_in_while_a_clip_is_made(
    settings: Settings, tmp_path: Path
) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    page = client(settings).get(f"/sermons/{sermon_id}/clip-maker").text
    form = re.findall(r'<form id="maker-make"[^>]*>', page)[0]
    assert 'hx-disabled-elt="find input, find button"' in form


def test_the_clip_comes_from_the_transcript_the_person_saw(
    settings: Settings, tmp_path: Path
) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    with database(settings) as session:
        sermon = session.get(Sermon, sermon_id)
        assert sermon is not None
        transcript = add_transcript(session, sermon)
        for row in transcript.sentences:  # one sentence further on, as a new transcript can be
            row.text = f"Newer {row.index - 1}."
        newer = add_run(session, sermon, [], transcript=transcript)
        session.commit()
        newer_id = newer.id
    assert f'name="run" value="{newer_id}"' in c.get(f"/sermons/{sermon_id}/clip-maker").text
    make(c, sermon_id, run_id, 27, 32)
    clip = own_clips(settings)[0]
    assert clip.run_id == run_id
    assert clip.text == " ".join(s.text for s in synthetic_sentences()[27:33])


# --- removing ----------------------------------------------------------------------------


@pytest.mark.parametrize("approved", [False, True])
def test_remove_takes_the_whole_moment_away(
    settings: Settings, tmp_path: Path, approved: bool
) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    make(c, sermon_id, run_id, 27, 32)
    cid = own_clips(settings)[0].id
    if approved:
        c.post(f"/candidates/{cid}/decide", data={"action": "approve"})
    page = c.get(f"/sermons/{sermon_id}").text
    button = re.findall(rf'<button[^>]*hx-post="/candidates/{cid}/remove"[^>]*>', page)
    assert len(button) == 1
    assert 'hx-target="closest .moment"' in button[0] and 'hx-swap="outerHTML"' in button[0]
    response = c.post(f"/candidates/{cid}/remove")
    assert (response.status_code, response.text) == (200, "")
    assert response.headers["HX-Trigger"] == "decided"
    assert own_clips(settings) == []
    assert f"cand-{cid}" not in c.get(f"/sermons/{sermon_id}").text
    assert c.post(f"/candidates/{cid}/remove").status_code == 404


def test_a_finders_clip_is_not_removed(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    c = client(settings)
    assert "/remove" not in c.get(f"/sermons/{sermon_id}").text
    with database(settings) as session:
        cid = session.scalars(select(CandidateRow.id)).first()
    response = c.post(f"/candidates/{cid}/remove")
    assert "Only a clip you made can be removed." in response.text
    assert response.headers["HX-Retarget"] == f"#cand-{cid}"  # its card, not the whole moment
    assert "HX-Trigger" not in response.headers
    assert candidate(settings, cid or 0).id == cid


# --- a clip removed in another tab -------------------------------------------------------


def removed_by_another(settings: Settings, cid: int) -> None:
    with database(settings) as other:
        remove_clip(other, cid)


@pytest.mark.parametrize(
    ("action", "data"),
    [
        ("decide", {"action": "approve"}),
        ("nudge", {"edge": "end", "delta": "1"}),
        ("include-answer", {}),
        ("reset", {}),
    ],
)
def test_changing_a_clip_that_was_just_removed_is_a_404(
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    data: dict[str, str],
) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    make(c, sermon_id, run_id, 27, 32)
    cid = own_clips(settings)[0].id

    def then_removed(session: Session, run: Run) -> Any:
        found = sentences_of_run(session, run)
        removed_by_another(settings, cid)
        return found

    monkeypatch.setattr(actions, "sentences_of_run", then_removed)
    assert c.post(f"/candidates/{cid}/{action}", data=data).status_code == 404


@pytest.mark.parametrize(
    ("action", "data"),
    [("decide", {"action": "approve"}), ("nudge", {"edge": "end", "delta": "1"})],
)
def test_a_clip_removed_just_before_its_card_is_drawn_is_a_404(
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    data: dict[str, str],
) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    make(c, sermon_id, run_id, 27, 32)
    cid = own_clips(settings)[0].id
    change = getattr(actions, action)

    def then_removed(*args: Any, **kwargs: Any) -> Any:
        changed = change(*args, **kwargs)
        removed_by_another(settings, cid)
        return changed

    monkeypatch.setattr(actions, action, then_removed)
    assert c.post(f"/candidates/{cid}/{action}", data=data).status_code == 404


def test_another_stale_row_is_not_taken_for_a_removed_clip(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    make(c, sermon_id, run_id, 27, 32)

    def broken(*_: object, **__: object) -> None:
        raise StaleDataError("another row")

    monkeypatch.setattr(actions, "reset", broken)
    with pytest.raises(StaleDataError):
        c.post(f"/candidates/{own_clips(settings)[0].id}/reset")


def test_moving_the_framing_of_a_clip_that_was_just_removed_is_a_404(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    make(c, sermon_id, run_id, 27, 32)
    cid = own_clips(settings)[0].id
    real = vertical.session_for

    @contextmanager
    def removed_after_loading(request: Any) -> Iterator[Session]:
        with real(request) as session:
            load = session.get

            def get(*args: Any, **kwargs: Any) -> Any:
                found = load(*args, **kwargs)
                monkeypatch.setattr(session, "get", load)
                removed_by_another(settings, cid)
                return found

            monkeypatch.setattr(session, "get", get)
            yield session

    monkeypatch.setattr(vertical, "session_for", removed_after_loading)
    assert c.post(f"/candidates/{cid}/vertical", data={"crop_x": "0.3"}).status_code == 404


def keep_nothing(clip: CandidateRow) -> None:
    pass


def keep_a_track(clip: CandidateRow) -> None:
    clip.track = {"key": []}


@pytest.mark.parametrize("found", [keep_nothing, keep_a_track])
def test_saving_the_framing_of_a_clip_that_was_just_removed_is_a_404(
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    found: Callable[[CandidateRow], None],
) -> None:
    """Following the speaker takes seconds, long enough to remove the clip meanwhile."""
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    make(c, sermon_id, run_id, 27, 32)
    cid = own_clips(settings)[0].id
    c.post(f"/candidates/{cid}/decide", data={"action": "approve"})

    def slow_track(clip: CandidateRow, *_: object) -> None:
        removed_by_another(settings, cid)
        found(clip)

    monkeypatch.setattr(vertical, "find_ffmpeg", lambda _: Path("ffmpeg"))
    monkeypatch.setattr(vertical, "track_for", slow_track)
    response = c.post(f"/candidates/{cid}/vertical", data={"follow": "true", "title": "New"})
    assert response.status_code == 404


# --- where it is offered -----------------------------------------------------------------


def test_the_button_is_in_the_combined_view_only(settings: Settings, tmp_path: Path) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    combined = c.get(f"/sermons/{sermon_id}").text
    assert "Make your own clip</button>" in combined and "clipmaker.js" in combined
    assert 'class="sentence"' not in combined  # the transcript loads when asked for
    single = c.get(f"/sermons/{sermon_id}", params={"run": run_id}).text
    assert "Make your own clip" not in single and "own-clips" not in single
    assert "clipmaker.js" not in single


def test_without_a_finished_run_the_page_says_to_find_clips_first(
    settings: Settings, tmp_path: Path
) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    with database(settings) as session:
        session.get(Run, run_id).status = "failed"  # type: ignore[union-attr]
        session.commit()
    c = client(settings)
    page = c.get(f"/sermons/{sermon_id}").text
    assert FIND_FIRST in page and "Make your own clip</button>" not in page
    maker = c.get(f"/sermons/{sermon_id}/clip-maker")
    assert maker.status_code == 200 and FIND_FIRST in maker.text
    assert "finished run" in make(c, sermon_id, run_id, 27, 32)


def test_an_unknown_sermon_is_a_404(settings: Settings, tmp_path: Path) -> None:
    _, run_id = seed(settings, tmp_path)
    c = client(settings)
    picked = {"run": run_id, "start": 27, "end": 32}
    assert c.get("/sermons/99/clip-maker").status_code == 404
    assert c.get("/sermons/99/clip-maker/check", params=picked).status_code == 404
    assert c.post("/sermons/99/clip-maker", data=picked).status_code == 404
    assert c.post("/candidates/9999/remove").status_code == 404
