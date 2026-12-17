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
    assert "t approve: plays setup" in card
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
    assert "Can't approve: too long" in refused
    assert "Approve anyway" in refused and "Include the answer" not in refused
    assert candidate(settings, cid).status == "proposed"

    form = re.search(r"<form[^>]*>(?=\s*<input[^>]*approve_anyway)", refused)
    assert form and "hx-confirm=" in form.group(0) and "too long" in form.group(0)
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
        assert "Can't approve: plays setup" in card
        assert "Include the answer" in card and "Approve anyway" not in card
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


@pytest.mark.parametrize("action", ["approve", "approve_anyway"])
def test_bad_range_cannot_be_approved(settings: Settings, tmp_path: Path, action: str) -> None:
    seed(settings, tmp_path)
    cid = candidate_id(settings, 70, 75)
    card = html.unescape(decide_post(settings, cid, action))
    assert "Can't approve: sentence range" in card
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
    rows = list(csv.DictReader(io.StringIO(sheet.text)))
    assert [r["number"] for r in rows] == ["1", "2"]
    assert rows[1]["kind"] == "closing"
    assert list(rows[0])[-2:] == ["run", "model"]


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
    rows = list(csv.DictReader(io.StringIO(c.get(f"/sermons/{sermon_id}/clips.csv").text)))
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
