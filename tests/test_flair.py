"""The animated parts of the pages: what the server hands them. The motion itself is CSS and
small scripts; these tests pin the facts it is drawn from."""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest
from sqlalchemy import select

from churchclips.core.database import make_engine, make_session_factory
from churchclips.core.models import Transcript
from churchclips.core.settings import Settings
from churchclips.segment import Sentence
from churchclips.web.app import templates
from churchclips.web.cards import word_times
from churchclips.web.jobs import Job, scene
from tests.test_web import candidate_id, client, seed


def sentence(index: int, text: str, first: int, last: int) -> Sentence:
    return Sentence(index, 0.0, 1.0, text, 0.0, 0.0, first, last)


def word(text: str, start: float) -> dict:
    return {"text": text, "start": start, "end": start + 0.2, "probability": None}


WORDS = [word(" Grace", 1.0), word(" is", 1.5), word(" free", 1.75), word(".", 2.0),
         word("But", 3.0), word(" he", 3.333), word(" ran.", 4.0)]  # fmt: skip
SENTENCES = [sentence(0, "Grace is free.", 0, 3), sentence(1, "But he ran.", 4, 6)]


# --- karaoke -----------------------------------------------------------------------------


def test_each_shown_word_gets_its_own_start() -> None:
    times = word_times("Grace is free. But he ran.", WORDS, SENTENCES, 0, 1)
    assert times == "1.00 1.50 1.75 3.00 3.33 4.00"  # the full stop belongs to "free."
    assert word_times("But he ran.", WORDS, SENTENCES, 1, 1) == "3.00 3.33 4.00"


@pytest.mark.parametrize(
    ("text", "words", "first", "last"),
    [
        ("Grace was free.", WORDS, 0, 0),  # not the transcript's words
        ("Grace is free.", [], 0, 0),  # no word timings
        ("Grace is free.", WORDS[:2], 0, 0),  # some missing
        ("Grace is free.", WORDS, 0, 9),  # a range the transcript doesn't have
        ("", WORDS, 1, 0),
    ],
)
def test_words_that_dont_match_are_not_lit(text: str, words: list, first: int, last: int) -> None:
    assert word_times(text, words, SENTENCES, first, last) is None


def give_words(settings: Settings) -> None:
    """Word timings for the seeded sermon, a quarter second a word."""
    engine = make_engine(settings)
    try:
        with make_session_factory(engine).begin() as session:
            transcript = session.scalars(select(Transcript)).one()
            words: list[dict] = []
            for s in transcript.sentences:
                s.first_word = len(words)
                words += [word(f" {w}", s.start + n / 4) for n, w in enumerate(s.text.split())]
                s.last_word = len(words) - 1
            transcript.words = words
    finally:
        engine.dispose()


def test_a_card_carries_its_word_times_and_a_nudge_changes_them(
    settings: Settings, tmp_path: Path
) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    c = client(settings)
    assert "data-times" not in c.get(f"/sermons/{sermon_id}").text  # no timings: plain text
    give_words(settings)
    cid = candidate_id(settings, 4, 9)

    def shown(page: str) -> tuple[int, int]:
        card = page[page.index(f'id="cand-{cid}"') :]
        found = re.search(r'<div class="text" data-times="([^"]+)">([^<]+)</div>', card)
        assert found
        return len(found[1].split()), len(found[2].split())

    times, words = shown(c.get(f"/sermons/{sermon_id}").text)
    assert times == words > 0
    nudged = shown(c.post(f"/candidates/{cid}/nudge", data={"edge": "end", "delta": 1}).text)
    assert nudged[0] == nudged[1] > words


# --- while it works ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "message", "expected"),
    [
        ("add", "a.mp4: Transcribing", ("listen", 0, 0)),
        ("add", "Grace (1 of 3).mp4: Transcribing", ("listen", 0, 0)),
        ("find", "a: finding clips…", ("read", 0, 0)),
        ("add", "a.mp4: finding clips…", ("read", 0, 0)),
        ("find", "a: Reading the whole sermon (1 of 3)", ("read", 0, 0)),
        ("find", "Grace (1 of 3): Proposing clips (2 of 3)", ("propose", 0, 0)),
        ("find", "a: Checking each clip on its own (3 of 3): 4 of 12 done", ("check", 4, 12)),
    ],
)
def test_the_scene_follows_the_step(kind: str, message: str, expected: tuple) -> None:
    job = Job(1, kind, "1", message=message)
    shown = scene(job)
    assert shown and (shown.step, shown.done, shown.total) == expected


def test_only_a_running_search_has_a_scene() -> None:
    assert scene(Job(1, "export", "1", message="Making clips")) is None
    assert scene(Job(1, "find", "1", status="done", message="a: 8 clips found.")) is None
    assert scene(Job(1, "find", "1", status="failed", message="x (2 of 3)")) is None


def test_the_scene_lights_the_real_count() -> None:
    message = "a: Checking each clip on its own (3 of 3): 4 of 12 done"
    page = templates.get_template("partials/job.html").render(
        job=Job(1, "find", "1", message=message)
    )
    assert page.count('class="chk') == 12 and page.count('class="chk lit"') == 4
    assert page.count('class="chk next"') == 1
    assert "4 of 12 done" in page  # the words stay: the picture is decoration
    assert re.search(r'class="scene check" aria-hidden="true" style="--clock: -\d+\.\d\ds"', page)


# --- the reveal --------------------------------------------------------------------------


def test_new_clips_are_revealed_once(settings: Settings, tmp_path: Path) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    c = client(settings)
    page = f"/sermons/{sermon_id}"
    assert "data-reveal" not in c.get(page).text  # an older run, not found just now
    jobs = c.app.state.jobs  # type: ignore[attr-defined]
    job = jobs.start("find", str(sermon_id), lambda job: setattr(job, "new_run", run_id))
    while job.status == "running":
        time.sleep(0.01)
    assert "data-reveal" not in c.get(f"{page}?run={run_id}").text  # one run's own view
    assert "data-reveal" in c.get(page).text
    assert "data-reveal" not in c.get(page).text


def test_motion_can_be_turned_off(settings: Settings) -> None:
    c = client(settings)
    for script in ("review.js", "flair.js"):
        assert "prefers-reduced-motion: reduce" in c.get(f"/static/{script}").text
    css = c.get("/static/app.css").text
    calm = re.sub(
        r"@media \(prefers-reduced-motion: no-preference\) \{.*?\n\}", "", css, flags=re.S
    )
    assert not re.search(r"(?<![-\w])animation\s*:", calm)
