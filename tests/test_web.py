from __future__ import annotations

import csv
import html
import io
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from churchclips import __version__
from churchclips.core.database import make_engine, make_session_factory, upgrade_database
from churchclips.core.models import CandidateRow, Run, Sermon, Transcript
from churchclips.core.models import Sentence as SentenceRow
from churchclips.core.settings import Settings, settings_from_dict
from churchclips.export.render import render_clip
from churchclips.finder.llm_finder import LLMFinder
from churchclips.finder.service import run_and_store
from churchclips.finder.validators import OVERRIDABLE
from churchclips.web.app import create_app
from tests.board_fixture import add_run
from tests.finder_fixture import recorded, synthetic_sentences

VIDEO = bytes(range(256)) * 400  # stands in for a video file: only bytes are served


def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings), base_url="http://127.0.0.1")


def seed(settings: Settings, tmp_path: Path) -> tuple[int, int]:
    """A synthetic sermon with a recorded finder run. Returns (sermon id, run id)."""
    upgrade_database(settings)
    video = tmp_path / "sermon.mp4"
    video.write_bytes(VIDEO)
    engine = make_engine(settings)
    try:
        sessions = make_session_factory(engine)
        with sessions.begin() as session:
            sermon = Sermon(
                title="Synthetic sermon",
                source_path=str(video),
                file_hash="ab" * 32,
                file_size=len(VIDEO),
                duration_seconds=400.0,
                video_codec="h264",
            )
            sermon.transcripts.append(
                Transcript(
                    engine="fake",
                    model="fake",
                    settings={},
                    language="en",
                    words=[],
                    transcribe_seconds=1.0,
                    sentences=[
                        SentenceRow(
                            index=s.index,
                            start=s.start,
                            end=s.end,
                            text=s.text,
                            pause_before=s.pause_before,
                            pause_after=s.pause_after,
                            first_word=s.first_word,
                            last_word=s.last_word,
                        )
                        for s in synthetic_sentences()
                    ],
                )
            )
            session.add(sermon)
        with sessions() as session:
            sermon = session.scalars(select(Sermon)).one()
            stored = run_and_store(session, LLMFinder(settings, recorded()), sermon, shown=8)
            return sermon.id, stored.run_id
    finally:
        engine.dispose()


def candidate_id(settings: Settings, start: int, end: int) -> int:
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            return session.scalars(
                select(CandidateRow.id).where(
                    CandidateRow.start_index == start, CandidateRow.end_index == end
                )
            ).one()
    finally:
        engine.dispose()


def candidate(settings: Settings, cid: int) -> CandidateRow:
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            c = session.get(CandidateRow, cid)
            assert c is not None
            session.expunge(c)
            return c
    finally:
        engine.dispose()


# --- basics ------------------------------------------------------------------------------


def test_health(settings: Settings) -> None:
    response = client(settings).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_empty_sermon_list_explains_how_to_start(settings: Settings) -> None:
    page = client(settings).get("/sermons")
    assert page.status_code == 200
    assert "No sermons yet" in page.text
    assert "/static/htmx.min.js" in page.text and "/static/app.css" in page.text


def test_every_page_can_say_that_a_request_failed(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    c = client(settings)
    for address in ("/", "/sermons", f"/sermons/{sermon_id}", "/settings", "/whats-new"):
        page = c.get(address).text
        assert page.count('<div id="trouble" role="status"></div>') == 1
        assert "/static/trouble.js" in page
    script = c.get("/static/trouble.js").text
    assert "That clip was removed. Reload the page to see your clips as they are now." in script
    assert "That didn't work. Try again, or reload the page." in script
    assert "The app isn't answering. Check that it's still open." in script
    assert "innerHTML" not in script


def test_static_theme_and_fonts(settings: Settings) -> None:
    c = client(settings)
    css = c.get("/static/app.css").text
    assert "--accent: #c9471f" in css and "prefers-color-scheme: dark" in css
    assert c.get("/static/icon.svg").status_code == 200
    assert c.get("/static/fonts/fraunces-latin-opsz-normal.woff2").status_code == 200
    assert c.get("/static/review.js").status_code == 200


def test_status_partial(settings: Settings) -> None:
    fragment = client(settings).get("/partials/status")
    assert fragment.status_code == 200
    assert "anthropic" in fragment.text
    assert "<html" not in fragment.text


# --- local-only protection ---------------------------------------------------------------


def test_other_host_names_are_refused(settings: Settings) -> None:
    app = create_app(settings)
    assert TestClient(app, base_url="http://evil.example").get("/health").status_code == 403
    assert TestClient(app, base_url="http://localhost").get("/health").status_code == 200


def test_cross_site_posts_are_refused(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    cid = candidate_id(settings, 4, 9)
    c = client(settings)
    refused = c.post(
        f"/candidates/{cid}/decide",
        data={"action": "approve"},
        headers={"Origin": "https://evil.example"},
    )
    assert refused.status_code == 403
    assert candidate(settings, cid).status == "proposed"
    same = c.post(
        f"/candidates/{cid}/decide",
        data={"action": "approve"},
        headers={"Origin": "http://127.0.0.1:8000"},
    )
    assert same.status_code == 200


# --- pages --------------------------------------------------------------------------------


def test_sermon_list_and_review_page(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    c = client(settings)
    listing = c.get("/sermons").text
    assert "Synthetic sermon" in listing and f'href="/sermons/{sermon_id}"' in listing

    page = c.get(f"/sermons/{sermon_id}").text
    assert "Grace meets people before they are ready." in page  # big idea
    order = [page.index(t) for t in ("The lighthouse keeper", "Who is really welcome?",
                                     "Go in grace", "But he said yes")]  # fmt: skip
    assert order == sorted(order)  # best first
    assert 'class="why">Works alone: lighthouse.</p>' in page
    assert "opens with a connective" in page
    assert "Second chance" in page and "Worth a look" in page and "Needs a fix" in page
    assert "Found twice" not in page  # one run only
    assert "without its whole answer" in page
    assert f'src="/media/sermons/{sermon_id}/video"' in page
    assert f"/sermons/{sermon_id}/clips.csv" in page
    assert 'data-start="22.75"' in page  # cut point from the transcript


def test_unknown_sermon(settings: Settings) -> None:
    assert client(settings).get("/sermons/999").status_code == 404


# --- video --------------------------------------------------------------------------------


def test_video_supports_byte_ranges(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    c = client(settings)
    url = f"/media/sermons/{sermon_id}/video"
    whole = c.get(url)
    assert whole.status_code == 200 and whole.content == VIDEO
    assert whole.headers["content-type"] == "video/mp4"
    part = c.get(url, headers={"Range": "bytes=100-199"})
    assert part.status_code == 206
    assert part.content == VIDEO[100:200]
    assert part.headers["content-range"] == f"bytes 100-199/{len(VIDEO)}"
    assert c.get(url, headers={"Range": f"bytes={len(VIDEO) + 10}-"}).status_code == 416
    assert c.get("/media/sermons/999/video").status_code == 404


def test_changed_or_missing_video_is_refused(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    c = client(settings)
    (tmp_path / "sermon.mp4").write_bytes(VIDEO + b"more")
    assert c.get(f"/media/sermons/{sermon_id}/video").status_code == 409
    (tmp_path / "sermon.mp4").unlink()
    assert c.get(f"/media/sermons/{sermon_id}/video").status_code == 404
    assert "has been removed from" in c.get(f"/sermons/{sermon_id}").text


# --- decisions -----------------------------------------------------------------------------


def test_approve_reject_and_undo(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    cid = candidate_id(settings, 4, 9)
    c = client(settings)
    response = c.post(f"/candidates/{cid}/decide", data={"action": "approve"})
    card = response.text
    assert "Approved" in card and "<html" not in card
    assert response.headers["HX-Trigger"] == "decided"
    assert candidate(settings, cid).status == "approved"
    panel = c.get(f"/sermons/{sermon_id}/export-panel").text
    assert "1 approved" in panel and 'hx-trigger="decided from:body"' in panel

    c.post(f"/candidates/{cid}/decide", data={"action": "undo"})
    missing = c.post(f"/candidates/{cid}/decide", data={"action": "reject"}).text
    assert "Choose why" in missing
    other = c.post(f"/candidates/{cid}/decide", data={"action": "reject", "reason": "other"}).text
    assert "Say why" in other
    c.post(
        f"/candidates/{cid}/decide",
        data={"action": "reject", "reason": "weak_ending", "note": "trails off"},
    )
    row = candidate(settings, cid)
    assert (row.status, row.decision_reason) == ("rejected", "Weak ending: trails off")


def test_failed_check_cant_be_approved(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    cid = candidate_id(settings, 18, 23)  # setup without its answer
    card = client(settings).post(f"/candidates/{cid}/decide", data={"action": "approve"}).text
    assert "t approve: Raises something without" in card
    assert candidate(settings, cid).status == "proposed"


def test_nudge_rechecks_and_uses_transcript_times(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    sentences = synthetic_sentences()
    c = client(settings)

    # 18-23 plays the setup (20-21) without its answer (22-24); one more sentence fixes it.
    cid = candidate_id(settings, 18, 23)
    card = c.post(f"/candidates/{cid}/nudge", data={"edge": "end", "delta": 1}).text
    row = candidate(settings, cid)
    assert (row.edited_start_index, row.edited_end_index) == (18, 24)
    assert row.failed_check is None
    assert row.end_time == pytest.approx(sentences[24].end + 0.25)
    assert row.text.endswith(sentences[24].text)
    assert "nudged" in card and "Fails a check" not in card
    assert c.post(f"/candidates/{cid}/decide", data={"action": "approve"}).status_code == 200
    assert candidate(settings, cid).status == "approved"

    # Moving the end back undoes the fix, re-checks and un-approves.
    c.post(f"/candidates/{cid}/nudge", data={"edge": "end", "delta": -1})
    row = candidate(settings, cid)
    assert row.status == "proposed"
    assert "without its whole answer" in (row.failed_check or "")
    assert row.edited_start_index is None  # back to the original proposal


def test_nudge_limits(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    cid = candidate_id(settings, 56, 59)
    c = client(settings)
    past = c.post(f"/candidates/{cid}/nudge", data={"edge": "end", "delta": 1}).text
    assert "past the start or end" in past
    for _ in range(3):
        c.post(f"/candidates/{cid}/nudge", data={"edge": "end", "delta": -1})
    empty = c.post(f"/candidates/{cid}/nudge", data={"edge": "end", "delta": -1}).text
    assert "at least one sentence" in empty


def set_row(settings: Settings, cid: int, **values: object) -> None:
    """Change a stored candidate directly, as a damaged or older database could have it."""
    engine = make_engine(settings)
    try:
        with make_session_factory(engine).begin() as session:
            row = session.get(CandidateRow, cid)
            assert row is not None
            for name, value in values.items():
                setattr(row, name, value)
    finally:
        engine.dispose()


def decide_post(settings: Settings, cid: int, action: str) -> str:
    return client(settings).post(f"/candidates/{cid}/decide", data={"action": action}).text


def test_overridable_never_includes_a_missing_answer_or_bad_range() -> None:
    assert "range" not in OVERRIDABLE and "unanswered_setup" not in OVERRIDABLE


def test_approve_anyway_records_what_was_accepted(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    cid = candidate_id(settings, 41, 48)  # 46 s, too long
    c = client(settings)
    refused = html.unescape(c.post(f"/candidates/{cid}/decide", data={"action": "approve"}).text)
    assert "Can't approve: Too long: " in refused
    assert refused.count("Nudge it into shape, or approve it anyway.") == 1
    assert "Approve anyway" in refused and "Include the answer" not in refused
    assert candidate(settings, cid).status == "proposed"

    form = re.search(r"<form[^>]*>(?=(?:\s*<input[^>]*>)*?\s*<input[^>]*approve_anyway)", refused)
    assert form and "hx-confirm=" in form.group(0)
    assert re.search(r'hx-confirm="Approve this clip anyway\? Too long: ', form.group(0))
    card = c.post(f"/candidates/{cid}/decide", data={"action": "approve_anyway"}).text
    row = candidate(settings, cid)
    assert row.status == "approved"
    assert [o["code"] for o in row.override] == ["too_long"]
    assert "Approved anyway" in card

    c.post(f"/candidates/{cid}/decide", data={"action": "undo"})
    row = candidate(settings, cid)
    assert row.override is None and row.status == "proposed"

    c.post(f"/candidates/{cid}/decide", data={"action": "approve_anyway"})
    assert candidate(settings, cid).override
    c.post(f"/candidates/{cid}/nudge", data={"edge": "end", "delta": -1})
    row = candidate(settings, cid)
    assert row.override is None and row.status == "proposed"


def test_an_excluded_section_can_be_approved_anyway(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    cid = candidate_id(settings, 2, 7)
    c = client(settings)
    c.post(f"/candidates/{cid}/decide", data={"action": "approve_anyway"})
    row = candidate(settings, cid)
    assert row.status == "approved"
    assert "excluded" in [o["code"] for o in row.override]
    c.post(f"/candidates/{cid}/decide", data={"action": "reject", "reason": "weak_opening"})
    assert candidate(settings, cid).override is None


@pytest.mark.parametrize("action", ["approve", "approve_anyway"])
def test_a_missing_answer_is_always_refused(
    settings: Settings, tmp_path: Path, action: str
) -> None:
    seed(settings, tmp_path)
    cid = candidate_id(settings, 18, 23)  # setup without its answer
    for stored in ("keep", None, "too long"):
        if stored != "keep":
            set_row(settings, cid, failed_check=stored)
        card = html.unescape(decide_post(settings, cid, action))
        assert "Can't approve: Raises something without the pastor's whole answer" in card
        assert "Include the answer first." in card
        assert "Include the answer (makes it " in card and "Approve anyway" not in card
        row = candidate(settings, cid)
        assert row.status == "proposed" and row.override is None


def test_include_the_answer(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    cid = candidate_id(settings, 18, 23)
    c = client(settings)
    response = c.post(f"/candidates/{cid}/include-answer")
    assert response.headers["HX-Trigger"] == "decided"
    row = candidate(settings, cid)
    assert (row.edited_start_index, row.edited_end_index) == (18, 24)
    assert row.failed_check is None
    assert c.post(f"/candidates/{cid}/decide", data={"action": "approve"}).status_code == 200
    assert candidate(settings, cid).status == "approved"
    c.post(f"/candidates/{cid}/include-answer")  # editing never leaves a clip approved
    assert candidate(settings, cid).status == "proposed"


def test_including_the_answer_can_make_a_clip_too_long(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    cid = candidate_id(settings, 18, 23)  # 33 s; with the answer 39 s
    short = settings_from_dict(
        {"paths": {"data_dir": "data"}, "clips": {"max_seconds": 36, "target_seconds": 30}},
        base_dir=tmp_path,
    )
    card = html.unescape(client(short).post(f"/candidates/{cid}/include-answer").text)
    assert "too long" in card and "Approve anyway" in card
    assert "Include the answer" not in card
    row = candidate(settings, cid)
    assert (row.edited_start_index, row.edited_end_index) == (18, 24)
    assert row.failed_check and "too long" in row.failed_check


def test_changed_lengths_dont_block_clips_that_passed(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    cid = candidate_id(settings, 4, 9)  # 33 s and passed when the run was made
    assert candidate(settings, cid).failed_check is None
    shorter = settings_from_dict(
        {"paths": {"data_dir": "data"}, "clips": {"max_seconds": 25, "target_seconds": 25}},
        base_dir=tmp_path,
    )
    client(shorter).post(f"/candidates/{cid}/decide", data={"action": "approve"})
    row = candidate(settings, cid)
    assert row.status == "approved" and row.override is None


def test_changed_limits_dont_mark_an_approved_clip(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    cid = candidate_id(settings, 41, 48)  # 46 s: too long when it was found
    roomy = settings_from_dict(
        {"paths": {"data_dir": "data"}, "clips": {"max_seconds": 60}}, base_dir=tmp_path
    )
    client(roomy).post(f"/candidates/{cid}/decide", data={"action": "approve"})
    row = candidate(settings, cid)
    assert (row.status, row.override) == ("approved", None)
    assert "Too long" not in card_of(page_of(settings, sermon_id), cid)  # the limit is 45 s here
    undone = client(settings).post(f"/candidates/{cid}/decide", data={"action": "undo"}).text
    assert "Too long" in undone  # it counts again while the clip is being decided


@pytest.mark.parametrize("status", ["proposed", "approved", "rejected"])
@pytest.mark.parametrize("override", [None, [{"code": "too_long", "message": "too long"}]])
def test_a_missing_answer_or_bad_range_shows_whatever_the_status(
    settings: Settings, tmp_path: Path, status: str, override: list[dict[str, str]] | None
) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    cid = candidate_id(settings, 18, 23)
    set_row(settings, cid, status=status, override=override)
    missing = "Raises something without the pastor"
    assert f">{missing}" in card_of(page_of(settings, sermon_id), cid)
    set_row(settings, cid, edited_end_index=99)
    assert ">The model pointed to sentences" in card_of(page_of(settings, sermon_id), cid)


@pytest.mark.parametrize("action", ["approve", "approve_anyway"])
def test_bad_range_cannot_be_approved(settings: Settings, tmp_path: Path, action: str) -> None:
    seed(settings, tmp_path)
    cid = candidate_id(settings, 70, 75)
    card = html.unescape(decide_post(settings, cid, action))
    assert "Can't approve: The model pointed to sentences that aren't in this sermon." in card
    assert "Nudge it" not in card and "Include the answer first" not in card
    assert "Approve anyway" not in card and "Include the answer" not in card
    assert candidate(settings, cid).status == "proposed"


def test_the_review_page_shows_every_problem(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    page = html.unescape(client(settings).get(f"/sermons/{sermon_id}").text)
    assert "Approve anyway" in page and "Include the answer" in page


# --- one list of clips --------------------------------------------------------------------


def shown_ranges(settings: Settings) -> list[tuple[int, int, int]]:
    """Start, end and rank of the first run's shown clips."""
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            first = session.scalars(select(Run.id).order_by(Run.id)).first()
            rows = session.scalars(
                select(CandidateRow).where(
                    CandidateRow.run_id == first, CandidateRow.rank.is_not(None)
                )
            )
            return sorted((c.start_index, c.end_index, c.rank or 0) for c in rows)
    finally:
        engine.dispose()


def same_again(settings: Settings, times: int = 1) -> list[int]:
    ids = []
    for _ in range(times):
        shown = [(s, e, r, "proposed") for s, e, r in shown_ranges(settings)]
        ids.append(second_run(settings, *shown))
    return ids


def lead_cards(page: str) -> list[str]:
    return re.findall(r'<article id="cand-(\d+)"', page)


def test_two_identical_runs_show_each_clip_once(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    count = len(shown_ranges(settings))
    same_again(settings)
    page = client(settings).get(f"/sermons/{sermon_id}").text
    assert page.count("Found twice") == count
    assert "Found 3 times" not in page
    assert "Other cuts of this moment" in page
    assert len(lead_cards(page)) == len(set(lead_cards(page)))


def test_three_runs_say_found_3_times(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    count = len(shown_ranges(settings))
    same_again(settings, 2)
    page = client(settings).get(f"/sermons/{sermon_id}").text
    assert page.count("Found 3 times") == count and "Found twice" not in page


def test_a_rejected_clip_found_again_says_so(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    start, end, _ = shown_ranges(settings)[0]
    client(settings).post(
        f"/candidates/{candidate_id(settings, start, end)}/decide",
        data={"action": "reject", "reason": "weak_opening"},
    )
    assert "Found again" not in client(settings).get(f"/sermons/{sermon_id}").text
    same_again(settings)
    page = client(settings).get(f"/sermons/{sermon_id}").text
    assert page.count("Found again") == 1


def cuts_sections(page: str) -> list[str]:
    """The text of each <details class="cuts">, up to its own closing tag. Cards hold
    <details> of their own, so the tags are counted."""
    found = []
    for opening in re.finditer(r'<details class="cuts">', page):
        depth, pos = 1, opening.end()
        for tag in re.finditer(r"<details\b|</details>", page[pos:]):
            depth += 1 if tag.group().startswith("<details") else -1
            if depth == 0:
                found.append(page[pos : pos + tag.start()])
                break
    return found


def test_the_others_sit_inside_other_cuts(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    start, end, _ = shown_ranges(settings)[0]
    older = first_run_clip(settings, start, end)  # the first run's clip becomes an other
    (new_id,) = same_again(settings)
    newer = first_run_clip_in(settings, start, end, new_id)
    page = client(settings).get(f"/sermons/{sermon_id}").text
    inside = "".join(cuts_sections(page))
    assert f'id="cand-{older}"' in inside
    assert f'id="cand-{newer}"' not in inside and f'id="cand-{newer}"' in page


def first_run_clip_in(settings: Settings, start: int, end: int, run_id: int) -> int:
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            return session.scalars(
                select(CandidateRow.id).where(
                    CandidateRow.run_id == run_id,
                    CandidateRow.start_index == start,
                    CandidateRow.end_index == end,
                )
            ).one()
    finally:
        engine.dispose()


def first_run_clip(settings: Settings, start: int, end: int) -> int:
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            return (
                session.scalars(
                    select(CandidateRow.id)
                    .where(CandidateRow.start_index == start, CandidateRow.end_index == end)
                    .order_by(CandidateRow.run_id)
                ).first()
                or 0
            )
    finally:
        engine.dispose()


def test_second_chance_groups_and_unusable_has_no_buttons(
    settings: Settings, tmp_path: Path
) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    page = client(settings).get(f"/sermons/{sermon_id}").text
    assert "Second chance" in page and "Worth a look" in page and "Needs a fix" in page
    page = html.unescape(page)
    assert "Couldn't use" in page  # the seeded run has a clip whose range is impossible
    unusable = page[page.index("Couldn't use") :]
    unusable = unusable[: unusable.index("</details>")]
    assert "Approve" not in unusable and "<button" not in unusable
    assert "Out of range" in unusable and "reversed or outside" in unusable


def test_an_empty_group_has_no_heading(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine).begin() as session:
            for c in session.scalars(
                select(CandidateRow).where(CandidateRow.title == "Out of range")
            ):
                session.delete(c)
    finally:
        engine.dispose()
    page = html.unescape(client(settings).get(f"/sermons/{sermon_id}").text)
    assert "Second chance" in page and "Couldn't use" not in page


def test_the_run_filter(settings: Settings, tmp_path: Path) -> None:
    sermon_id, first = seed(settings, tmp_path)
    (second,) = same_again(settings)
    c = client(settings)
    page = c.get(f"/sermons/{sermon_id}").text
    assert "All runs" in page
    assert f'value="{first}"' in page and f'value="{second}"' in page
    only = c.get(f"/sermons/{sermon_id}?run={first}").text
    assert "Found twice" not in only and "Other cuts of this moment" not in only
    assert "All runs" in only


def test_the_filter_leaves_out_failed_runs(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    same_again(settings)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine).begin() as session:
            sermon = session.get(Sermon, sermon_id)
            assert sermon is not None
            failed = add_run(session, sermon, [], status="failed").id
    finally:
        engine.dispose()
    page = client(settings).get(f"/sermons/{sermon_id}").text
    assert f'value="{failed}"' not in page


def test_the_sermon_list_counts_the_combined_list(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    count = len(shown_ranges(settings))
    same_again(settings)
    listing = client(settings).get("/sermons").text
    row = listing[listing.index("<tbody>") :]
    assert f"<td>{count}</td>" in row  # twins count once
    start, end, _ = shown_ranges(settings)[0]
    lead = first_run_clip(settings, start, end)
    client(settings).post(f"/candidates/{lead}/decide", data={"action": "approve"})
    listing = client(settings).get("/sermons").text
    assert '<span class="pill ok">1</span>' in listing


def test_a_sermon_without_a_finished_run_still_offers_find_clips(
    settings: Settings, tmp_path: Path
) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine).begin() as session:
            for run in session.scalars(select(Run)):
                session.delete(run)
    finally:
        engine.dispose()
    c = client(settings)
    assert "Find clips" in c.get("/sermons").text
    assert "Find clips" in c.get(f"/sermons/{sermon_id}").text


@pytest.mark.parametrize("provider", ["anthropic", "builtin"])
def test_a_first_search_says_when_claude_will_read_the_text(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    monkeypatch.setattr("churchclips.web.model_status.find_ant", lambda: None)
    sermon_id, run_id = seed(settings, tmp_path)
    set_run(settings, run_id, status="failed")
    chosen = settings_from_dict(
        {"paths": {"data_dir": "data"}, "llm": {"provider": provider}}, base_dir=tmp_path
    )
    page = client(chosen).get(f"/sermons/{sermon_id}").text
    said = "Claude reads the transcript's text at Anthropic. The video stays here."
    assert "Find clips" in page
    assert (said in page) == (provider == "anthropic")


@pytest.mark.parametrize(("provider", "learning"), [
    ("anthropic", True), ("anthropic", False), ("builtin", True), ("builtin", False),
])  # fmt: skip
def test_the_first_search_adds_the_examples_line_only_when_they_will_be_sent(
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    learning: bool,
) -> None:
    monkeypatch.setattr("churchclips.web.model_status.find_ant", lambda: None)
    sermon_id, run_id = seed(settings, tmp_path)
    set_run(settings, run_id, status="failed")
    chosen = settings_from_dict(
        {
            "paths": {"data_dir": "data"},
            "llm": {"provider": provider},
            "finder": {"learn_from_decisions": learning},
        },
        base_dir=tmp_path,
    )
    page = client(chosen).get(f"/sermons/{sermon_id}").text
    line = (
        "With Claude, up to 5 clips you approved and 5 you rejected on other sermons "
        "are sent as examples too."
    )
    assert (line in page) == (provider == "anthropic" and learning)


# --- export --------------------------------------------------------------------------------


def approve(settings: Settings, *ranges: tuple[int, int]) -> None:
    c = client(settings)
    for r in ranges:
        c.post(f"/candidates/{candidate_id(settings, *r)}/decide", data={"action": "approve"})


def second_run(settings: Settings, *clips: tuple[int, int, int | None, str]) -> int:
    """A second finished run on the seeded sermon, with hand-made clips. Returns its id."""
    engine = make_engine(settings)
    try:
        with make_session_factory(engine).begin() as session:
            sermon = session.scalars(select(Sermon)).one()
            return add_run(session, sermon, list(clips), model="second").id
    finally:
        engine.dispose()


def test_cut_list_json_and_csv(settings: Settings, tmp_path: Path) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    approve(settings, (56, 59), (4, 9))
    c = client(settings)
    data = c.get(f"/sermons/{sermon_id}/clips.json")
    assert "synthetic-sermon-clips.json" in data.headers["content-disposition"]
    assert "attachment" in data.headers["content-disposition"]
    body = json.loads(data.text)
    assert "run" not in body and "model" not in body
    clips = body["clips"]
    assert {x["run"] for x in clips} == {run_id} and {x["model"] for x in clips} == {
        "recorded-model"
    }
    assert [(x["number"], x["first_sentence"], x["last_sentence"]) for x in clips] == [
        (1, 4, 9),
        (2, 56, 59),
    ]  # in sermon order
    first = clips[0]
    assert first["start"] == "00:00:22.8" and first["title"] == "The lighthouse keeper"
    assert first["file"] == "01-the-lighthouse-keeper.mp4"
    assert first["text"].startswith("Have you ever met a lighthouse keeper?")
    sheet = c.get(f"/sermons/{sermon_id}/clips.csv")
    assert "synthetic-sermon-clips.csv" in sheet.headers["content-disposition"]
    assert sheet.content.startswith(b"\xef\xbb\xbf")  # Excel on Windows needs the mark
    rows = list(csv.DictReader(io.StringIO(sheet.content.decode("utf-8-sig"))))
    assert [r["number"] for r in rows] == ["1", "2"]
    assert rows[1]["kind"] == "closing"
    assert list(rows[0])[-3:] == ["run", "model", "made_by"]


def test_cut_list_combines_runs(settings: Settings, tmp_path: Path) -> None:
    sermon_id, first = seed(settings, tmp_path)
    second = second_run(settings, (20, 24, 1, "approved"))
    approve(settings, (56, 59), (4, 9))
    c = client(settings)
    clips = json.loads(c.get(f"/sermons/{sermon_id}/clips.json").text)["clips"]
    assert [(x["number"], x["first_sentence"], x["run"], x["model"]) for x in clips] == [
        (1, 4, first, "recorded-model"),
        (2, 20, second, "second"),
        (3, 56, first, "recorded-model"),
    ]
    assert clips[1]["file"] == "02-clip-20-24.mp4"
    sheet = c.get(f"/sermons/{sermon_id}/clips.csv").content.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(sheet)))
    assert [(r["number"], r["run"], r["model"]) for r in rows][1] == ("2", str(second), "second")


def test_nothing_to_download_without_a_finished_run(settings: Settings, tmp_path: Path) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine).begin() as session:
            session.get(Run, run_id).status = "failed"  # type: ignore[union-attr]
    finally:
        engine.dispose()
    c = client(settings)
    for name in ("clips.json", "clips.csv"):
        r = c.get(f"/sermons/{sermon_id}/{name}")
        assert r.status_code == 409 and "No approved clips" in r.text
        assert c.get(f"/sermons/999/{name}").status_code == 404
    assert "0 approved" in c.get(f"/sermons/{sermon_id}/export-panel").text
    assert c.get("/sermons/999/export-panel").status_code == 404
    assert c.post("/sermons/999/export").status_code == 404


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")
def test_render_clip_is_frame_accurate(tmp_path: Path) -> None:
    ffmpeg = Path(shutil.which("ffmpeg") or "ffmpeg")
    source = tmp_path / "src.mp4"
    subprocess.run(
        [
            str(ffmpeg), "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=440", "-t", "6", "-c:v", "libx264",
            "-c:a", "aac", "-shortest", str(source),
        ],
        check=True,
    )  # fmt: skip
    out = render_clip(ffmpeg, source, 1.24, 4.36, tmp_path / "clip.mp4")
    probe = subprocess.run(
        [
            str(ffmpeg.with_name("ffprobe")), "-v", "error", "-select_streams", "v:0",
            "-count_frames", "-show_entries", "stream=nb_read_frames,width,height",
            "-of", "json", str(out),
        ],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    stream = json.loads(probe.stdout)["streams"][0]
    assert (stream["width"], stream["height"]) == (320, 180)  # shape kept
    assert abs(int(stream["nb_read_frames"]) - round(3.12 * 25)) <= 1


def test_mp4_export_job(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    second_run(settings, (20, 24, 1, "approved"))
    approve(settings, (4, 9))
    cuts: list[tuple[float, float, str]] = []

    def fake_render(ffmpeg, source, start, end, dest):  # type: ignore[no-untyped-def]
        cuts.append((start, end, dest.name))
        dest.write_bytes(b"mp4")
        return dest

    monkeypatch.setattr("churchclips.export.render.render_clip", fake_render)
    monkeypatch.setattr("churchclips.web.routes.export.find_ffmpeg", lambda s: Path("ffmpeg"))
    c = client(settings)
    started = c.post(f"/sermons/{sermon_id}/export").text
    job_id = int(started.split("/jobs/")[1].split('"')[0]) if "/jobs/" in started else None
    import time

    for _ in range(50):
        if job_id is None or "Working" not in c.get(f"/jobs/{job_id}").text:
            break
        time.sleep(0.05)
    final = c.get(f"/jobs/{job_id}").text if job_id else started
    assert "2 clips and the cut list" in final
    assert cuts == [
        (pytest.approx(22.75), pytest.approx(55.75), "01-the-lighthouse-keeper.mp4"),
        (pytest.approx(111.0), pytest.approx(138.0), "02-clip-20-24.mp4"),
    ]
    out = settings.paths.data_dir / "exports" / f"synthetic-sermon-{sermon_id}"
    assert {p.name for p in out.iterdir()} == {
        "clips.json",
        "clips.csv",
        "01-the-lighthouse-keeper.mp4",
        "02-clip-20-24.mp4",
    }
    assert not (settings.paths.data_dir / "exports" / f"synthetic-sermon-run{run_id}").exists()


def test_export_with_nothing_approved_fails_clearly(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from churchclips.export.render import RenderError, export_clips

    sermon_id, _ = seed(settings, tmp_path)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            sermon = session.get(Sermon, sermon_id)
            with pytest.raises(RenderError, match="No approved clips"):
                export_clips(sermon, [], tmp_path / "out")
    finally:
        engine.dispose()


def test_cli_export_cut_list(settings: Settings, tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from churchclips.cli import app

    seed(settings, tmp_path)
    runner = CliRunner()
    nothing = runner.invoke(app, ["export", "ab" * 6])
    assert nothing.exit_code == 1 and "No approved clips" in nothing.output
    approve(settings, (4, 9))
    result = runner.invoke(app, ["export", "ab" * 6, "--out", str(tmp_path / "cut")])
    assert result.exit_code == 0, result.output
    assert sorted(p.name for p in (tmp_path / "cut").iterdir()) == ["clips.csv", "clips.json"]
    sheet = (tmp_path / "cut" / "clips.csv").read_bytes()
    assert sheet.startswith(b"\xef\xbb\xbf")  # the exported file has the mark too
    assert (tmp_path / "cut" / "clips.json").read_bytes()[:1] == b"{"  # JSON has none


def test_cli_export_combines_runs_or_takes_one(settings: Settings, tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from churchclips.cli import app

    sermon_id, first = seed(settings, tmp_path)
    second = second_run(settings, (20, 24, 1, "approved"))
    approve(settings, (4, 9))
    runner = CliRunner()
    exports = settings.paths.data_dir / "exports"

    both = runner.invoke(app, ["export", "ab" * 6])
    assert both.exit_code == 0, both.output
    clips = json.loads((exports / f"synthetic-sermon-{sermon_id}" / "clips.json").read_text())
    assert [(x["run"], x["number"]) for x in clips["clips"]] == [(first, 1), (second, 2)]

    one = runner.invoke(app, ["export", "ab" * 6, "--run", str(second)])
    assert one.exit_code == 0, one.output
    clips = json.loads((exports / f"synthetic-sermon-run{second}" / "clips.json").read_text())
    assert [(x["run"], x["number"]) for x in clips["clips"]] == [(second, 1)]

    unknown = runner.invoke(app, ["export", "ab" * 6, "--run", "999"])
    assert unknown.exit_code == 1 and "no such finished run" in unknown.output.lower()


def test_home_is_add_a_sermon(settings: Settings) -> None:
    page = client(settings).get("/").text
    assert "Drag a sermon video here" in page
    assert 'href="/golden"' not in page  # the golden set is for development, not the menu


def test_removing_a_sermon_keeps_the_video(settings: Settings, tmp_path: Path) -> None:
    from churchclips.core.models import Run, Sermon

    sermon_id, _ = seed(settings, tmp_path)
    c = client(settings)
    with c.app.state.sessions() as session:  # type: ignore[attr-defined]
        sermon = session.get(Sermon, sermon_id)
        video = Path(sermon.source_path)
        audio = settings.paths.data_dir / "audio" / "x.wav"
        audio.parent.mkdir(parents=True, exist_ok=True)
        audio.write_bytes(b"wav")
        sermon.audio_path = str(audio)
        session.commit()
    video_existed = video.is_file()
    assert "video removed" in c.get("/sermons").text or video_existed
    r = c.post(f"/sermons/{sermon_id}/remove")
    assert r.headers["HX-Redirect"] == "/sermons"
    with c.app.state.sessions() as session:  # type: ignore[attr-defined]
        assert session.get(Sermon, sermon_id) is None
        assert session.query(Run).count() == 0
    assert not audio.exists()  # the app's own copy is gone
    assert video.is_file() == video_existed  # the video itself is never touched
    assert c.post(f"/sermons/{sermon_id}/remove").status_code == 404


# --- plain words, the way back, and the page's layout ---------------------------------------


def page_of(settings: Settings, sermon_id: int, query: str = "") -> str:
    return html.unescape(client(settings).get(f"/sermons/{sermon_id}{query}").text)


def card_of(page: str, cid: int) -> str:
    start = page.index(f'<article id="cand-{cid}"')
    return page[start : page.index("</article>", start)]


def test_reasons_are_plain_words_with_the_technical_text_in_the_title(
    settings: Settings, tmp_path: Path
) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    page = page_of(settings, sermon_id)
    long_card = card_of(page, candidate_id(settings, 41, 48))
    assert re.search(r"Too long: \d+\.\d s, and your longest is 45 s", long_card)
    assert "Fails a check" not in long_card and "too long (" not in long_card.split("title=")[0]
    assert re.search(r'title="too long \(\d+\.\d s; maximum 45 s\)"', long_card)
    assert re.search(r"Approve this clip anyway\? Too long: ", long_card)

    excluded = card_of(page, candidate_id(settings, 2, 7))
    assert re.search(r"Includes a part marked not to clip: \w", excluded)
    assert "overlaps excluded sentences" in excluded  # in the title

    missing = card_of(page, candidate_id(settings, 18, 23))
    assert "Raises something without the pastor's whole answer: " in missing
    assert "without its whole answer (22-24)" in missing  # sentence numbers, in the title

    unusable = page[page.index("Couldn't use") :]
    unusable = unusable[: unusable.index("</details>")]
    assert "The model pointed to sentences that aren't in this sermon" in unusable
    assert "reversed or outside" in unusable


def test_each_problem_is_its_own_line(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    cid = candidate_id(settings, 18, 23)
    short = settings_from_dict(
        {"paths": {"data_dir": "data"}, "clips": {"max_seconds": 30, "target_seconds": 25}},
        base_dir=tmp_path,
    )
    seed_page = page_of(short, sermon_id)
    lines = re.findall(r'<p class="notice no"[^>]*>', card_of(seed_page, cid))
    assert len(lines) == 2  # too long, and the missing answer


def test_the_plain_wording_of_each_problem() -> None:
    from churchclips.finder.validators import Problem
    from churchclips.web.cards import plain_reason

    short = Problem("too_short", "x", length=19.62, limit=20)
    long_ = Problem("too_long", "x", length=157.2, limit=60)
    under = Problem("too_long", "x", length=47.14, limit=45)
    assert plain_reason(short) == "Too short: 19.6 s, and your shortest is 20 s"
    assert plain_reason(long_) == "Too long: 2:37, and your longest is 1:00"
    assert plain_reason(under) == "Too long: 47.1 s, and your longest is 45 s"
    assert plain_reason(Problem("excluded", "x", detail="prayer")) == (
        "Includes a part marked not to clip: prayer"
    )
    assert plain_reason(Problem("unanswered_setup", "x", detail="why we wait")) == (
        "Raises something without the pastor's whole answer: why we wait"
    )
    assert plain_reason(Problem("range", "x")) == (
        "The model pointed to sentences that aren't in this sermon"
    )


def test_an_approved_anyway_note_uses_plain_words_and_old_rows_still_show(
    settings: Settings, tmp_path: Path
) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    cid = candidate_id(settings, 41, 48)
    client(settings).post(f"/candidates/{cid}/decide", data={"action": "approve_anyway"})
    row = candidate(settings, cid)
    assert [set(o) for o in row.override] == [{"code", "message"}]
    note = card_of(page_of(settings, sermon_id), cid)
    assert re.search(r"Approved anyway: Too long: \d+\.\d s, and your longest is 45 s", note)
    set_row(settings, cid, override=[{"code": "too_long", "message": "too long (46.0 s)"}])
    assert "Approved anyway: too long (46.0 s)" in card_of(page_of(settings, sermon_id), cid)


def test_the_button_says_how_long_the_clip_will_become(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    cid = candidate_id(settings, 18, 23)
    before = candidate(settings, cid)
    label = re.search(
        r"Include the answer \(makes it ([^)]+)\)", card_of(page_of(settings, sermon_id), cid)
    )
    assert label
    assert candidate(settings, cid).edited_start_index is None  # showing it changed nothing
    assert (candidate(settings, cid).start_time, candidate(settings, cid).end_time) == (
        before.start_time,
        before.end_time,
    )
    client(settings).post(f"/candidates/{cid}/include-answer")
    after = candidate(settings, cid)
    seconds = after.end_time - after.start_time
    assert label.group(1) == f"{seconds:.1f} s"  # under a minute


def test_the_label_is_minutes_for_a_long_answer() -> None:
    from churchclips.web.cards import clock_length

    assert clock_length(157.2) == "2:37"
    assert clock_length(59.96) == "1:00"
    assert clock_length(47.14) == "47.1 s"


def test_reset_goes_back_to_the_clip_as_found(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    cid = candidate_id(settings, 18, 23)
    c = client(settings)
    original = candidate(settings, cid)
    assert "/reset" not in card_of(page_of(settings, sermon_id), cid)
    c.post(f"/candidates/{cid}/include-answer")
    page = page_of(settings, sermon_id)
    assert f'hx-post="/candidates/{cid}/reset"' in card_of(page, cid)
    assert 'title="Back to the clip as it was found"' in card_of(page, cid)
    c.post(f"/candidates/{cid}/decide", data={"action": "approve"})
    assert candidate(settings, cid).status == "approved"

    response = c.post(f"/candidates/{cid}/reset")
    assert response.status_code == 200 and response.headers["HX-Trigger"] == "decided"
    row = candidate(settings, cid)
    assert row.edited_start_index is None and row.edited_end_index is None
    assert row.status == "proposed" and row.override is None
    assert (row.start_time, row.end_time, row.text) == (
        original.start_time,
        original.end_time,
        original.text,
    )
    assert row.failed_check == original.failed_check
    assert "/reset" not in card_of(page_of(settings, sermon_id), cid)


def test_reset_changes_nothing_on_a_clip_that_was_not_edited(
    settings: Settings, tmp_path: Path
) -> None:
    seed(settings, tmp_path)
    cid = candidate_id(settings, 4, 9)
    c = client(settings)
    c.post(f"/candidates/{cid}/decide", data={"action": "approve"})
    before = candidate(settings, cid)
    c.post(f"/candidates/{cid}/reset")
    after = candidate(settings, cid)
    assert after.status == "approved" and after.decision_reason == before.decision_reason
    assert after.override == before.override
    assert c.post("/candidates/999999/reset").status_code == 404


def test_reset_drops_an_override(settings: Settings, tmp_path: Path) -> None:
    seed(settings, tmp_path)
    cid = candidate_id(settings, 41, 48)  # too long
    c = client(settings)
    c.post(f"/candidates/{cid}/nudge", data={"edge": "end", "delta": -1})
    c.post(f"/candidates/{cid}/decide", data={"action": "approve_anyway"})
    c.post(f"/candidates/{cid}/reset")
    row = candidate(settings, cid)
    assert row.override is None and row.status == "proposed"
    assert (row.edited_start_index, row.edited_end_index) == (None, None)


@pytest.mark.parametrize("action", ["approve", "approve_anyway"])
def test_a_missing_answer_stays_refused_after_reset(
    settings: Settings, tmp_path: Path, action: str
) -> None:
    seed(settings, tmp_path)
    cid = candidate_id(settings, 18, 23)
    c = client(settings)
    c.post(f"/candidates/{cid}/nudge", data={"edge": "end", "delta": 1})
    c.post(f"/candidates/{cid}/decide", data={"action": "approve"})
    assert candidate(settings, cid).status == "approved"
    c.post(f"/candidates/{cid}/reset")
    row = candidate(settings, cid)
    assert row.status == "proposed" and "without its whole answer" in (row.failed_check or "")
    refused = html.unescape(decide_post(settings, cid, action))
    assert "Can't approve: " in refused and "Include the answer first." in refused
    row = candidate(settings, cid)
    assert row.status == "proposed" and row.override is None


def test_numbers_run_through_the_combined_list(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    same_again(settings)
    combined = page_of(settings, sermon_id)
    assert '<section class="combined">' in combined
    assert combined.count('<div class="moment">') > 1
    only = page_of(settings, sermon_id, "?run=1")
    assert '<section class="combined">' not in only and 'class="rank"' in only
    css = (Path(__file__).parents[1] / "src/churchclips/web/static/app.css").read_text("utf-8")
    assert "counter-increment: moment" in css and "counter(moment)" in css
    assert ".combined .candidate .rank { display: none" in css


def test_the_left_column_scrolls_and_the_page_fits_a_phone() -> None:
    css = (Path(__file__).parents[1] / "src/churchclips/web/static/app.css").read_text("utf-8")
    sticky = re.search(r"@media \(min-width: 1101px\) \{ \.player \{([^}]*)\}", css)
    assert sticky and "max-height: calc(100vh - 2.4rem)" in sticky.group(1)
    assert "overflow-y: auto" in sticky.group(1)
    assert re.search(
        r"max-width: 1100px\) \{ \.review \{ grid-template-columns: minmax\(0, 1fr\)", css
    )
    assert re.search(r"\.actions form \{[^}]*flex-wrap: wrap", css)


def test_the_export_card_comes_before_the_story(settings: Settings, tmp_path: Path) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    page = page_of(settings, sermon_id)
    assert "How it came together" in page
    assert page.index("Export approved clips") < page.index("How it came together")


def set_run(settings: Settings, run_id: int, **values: object) -> None:
    engine = make_engine(settings)
    try:
        with make_session_factory(engine).begin() as session:
            run = session.get(Run, run_id)
            assert run is not None
            for name, value in values.items():
                setattr(run, name, value)
    finally:
        engine.dispose()


def test_runs_are_named_for_people(settings: Settings, tmp_path: Path) -> None:
    from datetime import UTC, datetime

    sermon_id, run_id = seed(settings, tmp_path)
    set_run(
        settings,
        run_id,
        provider="builtin",
        model="gemma-4-e4b",
        created_at=datetime(2026, 12, 4, 22, 8),
    )
    same_again(settings)
    combined = page_of(settings, sermon_id)
    assert "Gemma 4 E4B (Q4_0)" in combined and "builtin gemma" not in combined
    assert re.search(r"Newest run: [^<]*, \w{3} \d{1,2}, \d{4} at \d\d:\d\d", combined)
    assert f"Run {run_id} · Gemma 4 E4B (Q4_0)" in combined  # the run filter
    only = page_of(settings, sermon_id, f"?run={run_id}")
    when = datetime(2026, 12, 4, 22, 8, tzinfo=UTC).astimezone()  # shown in the local zone
    assert (
        f"Run {run_id}: Gemma 4 E4B (Q4_0), {when:%b} {when.day}, {when.year} at {when:%H:%M}"
        in only
    )
    assert "Newest run" not in only


def test_other_models_are_named_by_their_id(settings: Settings, tmp_path: Path) -> None:
    sermon_id, run_id = seed(settings, tmp_path)
    set_run(settings, run_id, provider="anthropic", model="claude-test-model")
    same_again(settings)  # the run filter shows with more than one run
    assert f"Run {run_id} · claude-test-model" in page_of(settings, sermon_id)
    assert "anthropic claude-test-model" not in page_of(settings, sermon_id)


def test_the_sermon_list_names_the_model_as_the_review_page_does(
    settings: Settings, tmp_path: Path
) -> None:
    _, run_id = seed(settings, tmp_path)
    set_run(settings, run_id, provider="builtin", model="gemma-4-e4b")
    listing = client(settings).get("/sermons").text
    assert "Gemma 4 E4B (Q4_0)" in listing and "gemma-4-e4b" not in listing


@pytest.mark.parametrize("run", ["²", "٣", "1.5", "-1", "x"])
def test_the_run_filter_takes_only_plain_digits(
    settings: Settings, tmp_path: Path, run: str
) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    response = client(settings).get(f"/sermons/{sermon_id}", params={"run": run})
    assert response.status_code == 200
    assert "Showing run" not in response.text


def test_a_length_that_rounds_to_the_limit_shows_tenths() -> None:
    from churchclips.finder.validators import Problem
    from churchclips.web.cards import clock_length, plain_reason

    assert plain_reason(Problem("too_long", "x", length=60.3, limit=60)) == (
        "Too long: 1:00.3, and your longest is 1:00"
    )
    assert plain_reason(Problem("too_short", "x", length=59.6, limit=60)) == (
        "Too short: 59.6 s, and your shortest is 1:00"
    )
    for length, said in ((59.95, "59.95 s"), (59.96, "59.96 s"), (59.999, "59.99 s")):
        assert plain_reason(Problem("too_short", "x", length=length, limit=60)) == (
            f"Too short: {said}, and your shortest is 1:00"
        )
    assert clock_length(59.96) == "1:00"
    assert clock_length(59.9) == "59.9 s"
    assert clock_length(60.0) == "1:00"
    assert clock_length(157.2) == "2:37"


def test_a_summary_ending_in_a_full_stop_is_not_doubled() -> None:
    from churchclips.finder.validators import Problem
    from churchclips.web.cards import plain_reason, refusal

    p = Problem("unanswered_setup", "x", detail="why we wait.")
    assert plain_reason(p) == "Raises something without the pastor's whole answer: why we wait"
    assert refusal([p]).endswith("why we wait. Include the answer first.")


def test_times_are_shown_in_the_computers_zone() -> None:
    from datetime import UTC, datetime, timedelta, timezone

    from churchclips.web.cards import local_time

    stored = datetime(2026, 12, 17, 19, 40)  # SQLite hands back UTC without a zone
    assert local_time(stored, timezone(timedelta(hours=-6))).hour == 13
    assert local_time(stored.replace(tzinfo=UTC), timezone(timedelta(hours=2))).hour == 21


def test_the_page_shows_run_times_in_local_time(settings: Settings, tmp_path: Path) -> None:
    from datetime import UTC, datetime

    sermon_id, run_id = seed(settings, tmp_path)
    stamp = datetime(2026, 12, 4, 22, 8)
    set_run(settings, run_id, created_at=stamp)
    expected = stamp.replace(tzinfo=UTC).astimezone()
    page = page_of(settings, sermon_id)
    assert f"{expected:%b} {expected.day}, {expected.year} at {expected:%H:%M}" in page


# --- a card that is out of date ------------------------------------------------------------

OUTDATED = "This clip changed in another tab. Here it is now."


@pytest.mark.parametrize(
    ("path", "form"),
    [
        ("decide", {"action": "approve"}),
        ("decide", {"action": "approve_anyway"}),
        ("decide", {"action": "reject", "reason": "weak_ending"}),
        ("include-answer", {}),
        ("reset", {}),
    ],
)
def test_a_decision_on_an_outdated_card_is_refused(
    settings: Settings, tmp_path: Path, path: str, form: dict[str, str]
) -> None:
    seed(settings, tmp_path)
    c = client(settings)
    cid = candidate_id(settings, 4, 9)
    c.post(f"/candidates/{cid}/nudge", data={"edge": "end", "delta": -1})  # in another tab
    before = candidate(settings, cid)
    card = c.post(f"/candidates/{cid}/{path}", data={**form, "shown_start": 4, "shown_end": 9}).text
    after = candidate(settings, cid)
    assert OUTDATED in card
    assert "sentences 4\u20138" in card  # the card as it is now
    assert (after.status, after.edited_end_index) == (before.status, before.edited_end_index)


def test_a_decision_on_a_current_card_or_without_the_range_still_works(
    settings: Settings, tmp_path: Path
) -> None:
    seed(settings, tmp_path)
    c = client(settings)
    cid = candidate_id(settings, 4, 9)
    shown = {"shown_start": 4, "shown_end": 9}
    card = c.post(f"/candidates/{cid}/decide", data={"action": "approve", **shown}).text
    assert OUTDATED not in card and candidate(settings, cid).status == "approved"
    c.post(f"/candidates/{cid}/decide", data={"action": "undo"})
    c.post(f"/candidates/{cid}/decide", data={"action": "approve"})
    assert candidate(settings, cid).status == "approved"


def test_every_decision_form_on_a_card_sends_the_range_it_shows(
    settings: Settings, tmp_path: Path
) -> None:
    sermon_id, _ = seed(settings, tmp_path)
    page = client(settings).get(f"/sermons/{sermon_id}").text
    for article in re.findall(
        r'<article id="cand-\d+" class="card candidate.*?</article>', page, re.S
    ):
        for form in re.findall(r"<form[^>]*/decide.*?</form>", article, re.S):
            assert 'name="shown_start"' in form and 'name="shown_end"' in form
        for button in re.findall(r"<button[^>]*/(?:include-answer|reset)\"[^>]*>", article):
            assert "shown_start" in button
