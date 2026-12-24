"""What may be sent to YouTube: only what a person confirmed, as it was when they did."""

from __future__ import annotations

import os
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from churchclips.core.models import CandidateRow, UploadRow
from churchclips.core.settings import Settings
from churchclips.review import own_clips
from churchclips.review.service import ReviewError
from churchclips.youtube import service
from churchclips.youtube.service import (
    SendError,
    add,
    clip_item,
    confirm_mark,
    earlier,
    mark_unfinished,
    read_details,
    recheck,
)
from tests.youtube_fixture import Ready, database, make_file, ready

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)
CHICAGO = ZoneInfo("America/Chicago")
FORM = {
    "title": "Grace",
    "description": "Sundays at 9",
    "visibility": "private",
    "kids": "no",
}


@pytest.fixture
def clip(settings: Settings, tmp_path: Path) -> Ready:
    return ready(settings, tmp_path)


def sent(clip: Ready, again: bool = False, **form: str) -> UploadRow:
    with database(clip.settings) as session:
        item = clip_item(session, clip.clip_id, clip.settings)
        d = read_details(FORM | form, NOW, CHICAGO)
        row = add(session, item, d, clip.settings, confirm_mark(item, d, "UC1"), again)
        session.refresh(row)
        session.expunge(row)
        return row


def change(clip: Ready, **values: object) -> None:
    with database(clip.settings) as session:
        c = session.get(CandidateRow, clip.clip_id)
        for name, value in values.items():
            setattr(c, name, value)
        session.commit()


def set_status(clip: Ready, upload_id: int, status: str) -> None:
    with database(clip.settings) as session:
        row = session.get(UploadRow, upload_id)
        assert row is not None
        row.status = status
        session.commit()


# --- the form -----------------------------------------------------------------------------


def test_a_release_time_is_this_computers_time() -> None:
    form = FORM | {"visibility": "scheduled", "date": "2027-01-05", "time": "12:00"}
    d = read_details(form, NOW, CHICAGO)
    assert (d.visibility, d.publish_at) == (
        "scheduled",
        datetime(2027, 1, 5, 18, 0, tzinfo=UTC),
    )
    assert read_details(form | {"visibility": "public"}, NOW, CHICAGO).publish_at is None


def test_a_time_the_clocks_skip_is_refused() -> None:
    form = FORM | {"visibility": "scheduled", "date": "2027-03-14", "time": "02:30"}
    with pytest.raises(SendError, match="That time doesn't exist that day"):
        read_details(form, NOW, CHICAGO)


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"title": "  "}, "Give it a title"),
        ({"title": "x" * 101}, "100 characters"),
        ({"title": "a < b"}, "can't contain < or >"),
        ({"description": "x" * 5001}, "5,000 characters"),
        ({"description": "a > b"}, "can't contain < or >"),
        ({"kids": ""}, r"Say whether it is made for kids\. YouTube requires an answer\."),
        ({"visibility": "everyone"}, "who can see it"),
        ({"visibility": ""}, "who can see it"),
        ({"visibility": "scheduled"}, "Choose a date and time"),
        ({"visibility": "scheduled", "date": "x", "time": "12:00"}, "Choose a date and time"),
        (
            {"visibility": "scheduled", "date": "2026-12-23", "time": "09:14"},
            r"Choose a time at least 15 minutes from now\.",
        ),
    ],
)
def test_what_the_form_refuses(change: dict[str, str], said: str) -> None:
    with pytest.raises(SendError, match=said):
        read_details(FORM | change, NOW, CHICAGO)


def test_the_form_as_a_browser_sends_it() -> None:
    d = read_details(
        FORM
        | {"title": ' Grace &  "Peace" 🎉 ', "description": "One\r\nTwo\r\n", "kids": "yes"}
        | {"visibility": "scheduled", "date": "2026-12-23", "time": "09:15"},
        NOW,
        CHICAGO,
    )
    assert (d.title, d.description, d.made_for_kids) == ('Grace & "Peace" 🎉', "One\nTwo", True)


# --- the clip -----------------------------------------------------------------------------


def refused(clip: Ready, said: str) -> None:
    with database(clip.settings) as session, pytest.raises(SendError, match=said):
        clip_item(session, clip.clip_id, clip.settings)


def test_the_made_file_is_what_would_go(clip: Ready) -> None:
    with database(clip.settings) as session:
        item = clip_item(session, clip.clip_id, clip.settings)
    assert (item.kind, item.sermon_id, item.candidate_id) == ("clip", clip.sermon_id, clip.clip_id)
    assert item.path == clip.path and item.size == clip.path.stat().st_size


def test_only_an_approved_clip(clip: Ready) -> None:
    change(clip, status="proposed")
    refused(clip, r"Approve the clip first\.")


def test_only_a_made_clip(clip: Ready) -> None:
    clip.path.unlink()
    refused(clip, r"Make the clip first\.")
    change(clip, made_from=None)
    refused(clip, r"Make the clip first\.")


CHANGED = r"This clip changed since it was made\. Make it again first\."


def test_not_a_clip_that_changed_since(clip: Ready) -> None:
    change(clip, title_override="Another title")
    refused(clip, CHANGED)


def test_the_sermon_video_can_be_gone_but_changes_still_count(clip: Ready) -> None:
    (clip.path.parents[3].parent / "sermon.mp4").unlink()
    with database(clip.settings) as session:
        clip_item(session, clip.clip_id, clip.settings)
    change(clip, title_override="Another title")
    refused(clip, CHANGED)


def test_not_a_file_another_clip_wrote_over(clip: Ready) -> None:
    os.utime(clip.path, ns=(1, 1))
    refused(clip, CHANGED)


def test_a_file_made_before_this_version(clip: Ready) -> None:
    with database(clip.settings) as session:
        c = session.get(CandidateRow, clip.clip_id)
        assert c is not None
        old = {k: v for k, v in (c.made_from or {}).items() if k in ("file", "fingerprint")}
        c.made_from = old
        session.commit()
        clip_item(session, clip.clip_id, clip.settings)
        other = next(x for x in c.run.candidates if x.id != c.id)
        other.made_from = dict(old)  # it was made to the same name: whose file is it?
        session.commit()
    refused(clip, CHANGED)


def test_a_clip_that_is_gone(clip: Ready) -> None:
    with database(clip.settings) as session, pytest.raises(LookupError):
        clip_item(session, 999, clip.settings)


# --- confirming ---------------------------------------------------------------------------


def test_the_mark_covers_everything_shown(clip: Ready) -> None:
    with database(clip.settings) as session:
        item = clip_item(session, clip.clip_id, clip.settings)
    d = read_details(FORM, NOW, CHICAGO)
    when = NOW + timedelta(days=1)
    marks = {
        confirm_mark(item, d, "UC1"),
        confirm_mark(item, d, "UC2"),
        confirm_mark(item, replace(d, title="Other"), "UC1"),
        confirm_mark(item, replace(d, description="Other"), "UC1"),
        confirm_mark(item, replace(d, visibility="public"), "UC1"),
        confirm_mark(item, replace(d, visibility="scheduled", publish_at=when), "UC1"),
        confirm_mark(
            item, replace(d, visibility="scheduled", publish_at=when + timedelta(minutes=1)), "UC1"
        ),
        confirm_mark(item, replace(d, made_for_kids=True), "UC1"),
        confirm_mark(replace(item, size=1), d, "UC1"),
        confirm_mark(replace(item, mtime_ns=1), d, "UC1"),
        confirm_mark(replace(item, fingerprint="x"), d, "UC1"),
        confirm_mark(replace(item, path=item.path.with_name("b.mp4")), d, "UC1"),
    }
    assert len(marks) == 12


def test_a_confirmed_clip_waits_its_turn(clip: Ready) -> None:
    row = sent(clip)
    assert (row.status, row.kind, row.candidate_id) == ("waiting", "clip", clip.clip_id)
    assert (row.channel_id, row.channel_title, row.title) == ("UC1", "Our Church", "Grace")
    assert row.file_size == clip.path.stat().st_size


@pytest.mark.parametrize("mark", ["", "0" * 64])
def test_nothing_goes_without_the_review(clip: Ready, mark: str) -> None:
    with database(clip.settings) as session:
        item = clip_item(session, clip.clip_id, clip.settings)
        with pytest.raises(SendError, match=r"Something changed since you reviewed this"):
            add(session, item, read_details(FORM, NOW), clip.settings, mark, False)
        assert session.query(UploadRow).count() == 0


def test_a_channel_is_needed(clip: Ready, settings: Settings) -> None:
    with database(clip.settings) as session:
        item = clip_item(session, clip.clip_id, clip.settings)
        d = read_details(FORM, NOW)
        with pytest.raises(SendError, match="Connect your YouTube channel"):
            add(session, item, d, settings, confirm_mark(item, d, ""), False)


def test_a_double_click_sends_one(clip: Ready) -> None:
    results: list[str] = []
    together = threading.Barrier(2)

    def click() -> None:
        together.wait(5)
        try:
            sent(clip)
            results.append("added")
        except SendError as exc:
            results.append(str(exc))

    clicks = [threading.Thread(target=click) for _ in range(2)]
    for t in clicks:
        t.start()
    for t in clicks:
        t.join(10)
    assert sorted(results) == ["This is already being sent.", "added"]


def test_sending_it_again_must_be_asked_for(clip: Ready) -> None:
    first = sent(clip)
    with pytest.raises(SendError, match="already being sent"):
        sent(clip, again=True)
    for status in ("sent", "unfinished"):
        set_status(clip, first.id, status)
        with pytest.raises(SendError, match=r"You sent this before\."):
            sent(clip)
        with database(clip.settings) as session:
            item = clip_item(session, clip.clip_id, clip.settings)
            assert [r.id for r in earlier(session, item)] == [first.id]
    for status in ("failed", "cancelled"):
        set_status(clip, first.id, status)
        with database(clip.settings) as session:
            assert earlier(session, clip_item(session, clip.clip_id, clip.settings)) == []
    set_status(clip, first.id, "sent")
    assert sent(clip, again=True).id > first.id


# --- just before it goes ------------------------------------------------------------------


def stopped(clip: Ready, row: UploadRow, said: str, settings: Settings | None = None) -> None:
    with database(clip.settings) as session:
        found = session.get(UploadRow, row.id)
        assert found is not None
        with pytest.raises(SendError, match=said):
            recheck(session, found, settings or clip.settings, NOW)


def test_what_was_confirmed_still_holds(clip: Ready) -> None:
    row = sent(clip)
    with database(clip.settings) as session:
        found = session.get(UploadRow, row.id)
        assert found is not None
        assert recheck(session, found, clip.settings, NOW) == clip.path


def test_changes_while_waiting_stop_it(clip: Ready) -> None:
    row = sent(clip)
    change(clip, edited_start_index=5, edited_end_index=9)
    stopped(clip, row, CHANGED)
    change(clip, edited_start_index=None, edited_end_index=None, status="proposed")
    stopped(clip, row, r"Approve the clip first\.")
    change(clip, status="approved")
    with database(clip.settings) as session:  # made again: right for the clip, not confirmed
        c = session.get(CandidateRow, clip.clip_id)
        assert c is not None
        make_file(session, c, clip.settings, clip.path.name, b"longer than it was" * 200)
    stopped(clip, row, "changed after you confirmed it")


def test_another_channel_while_waiting_stops_it(clip: Ready) -> None:
    row = sent(clip)
    other = clip.settings.youtube.model_copy(update={"channel_id": "UC2"})
    stopped(clip, row, "another channel", clip.settings.model_copy(update={"youtube": other}))


def test_a_release_time_that_passed_stops_it(clip: Ready) -> None:
    row = sent(clip, visibility="scheduled", date="2026-12-23", time="09:20")
    with database(clip.settings) as session:
        found = session.get(UploadRow, row.id)
        assert found is not None
        soon = datetime(2026, 12, 23, 15, 19, tzinfo=UTC)
        assert recheck(session, found, clip.settings, soon)
        with pytest.raises(SendError, match="release time passed while it waited"):
            recheck(session, found, clip.settings, soon + timedelta(minutes=1))


# --- after a restart, and removing --------------------------------------------------------


def test_what_a_restart_leaves(clip: Ready) -> None:
    one = sent(clip)
    set_status(clip, one.id, "sending")
    with database(clip.settings) as session:
        mark_unfinished(session)
    assert clip.row(one.id).status == "unfinished"
    assert clip.row(one.id).message == (
        "Didn't finish. Check YouTube Studio before sending it again."
    )
    two = sent(clip, again=True)
    with database(clip.settings) as session:
        mark_unfinished(session)
    assert clip.row(two.id).status == "cancelled"
    assert clip.row(two.id).message == "The app closed before this was sent."


BUSY = r"Wait for the YouTube upload to finish, or cancel it\."


def test_a_clip_being_sent_cant_be_removed(clip: Ready) -> None:
    row = sent(clip)
    change(clip, made_by="person")
    for status in ("waiting", "sending"):
        set_status(clip, row.id, status)
        with database(clip.settings) as session, pytest.raises(ReviewError, match=BUSY):
            own_clips.remove_clip(session, clip.clip_id)
    set_status(clip, row.id, "sent")
    with database(clip.settings) as session:
        own_clips.remove_clip(session, clip.clip_id)
        assert session.query(UploadRow).count() == 0


def test_a_sermon_being_sent_cant_be_removed(clip: Ready) -> None:
    web = clip.web()
    row = sent(clip)
    answer = web.post(f"/sermons/{clip.sermon_id}/remove")
    assert answer.status_code == 409 and "YouTube upload" in answer.text
    set_status(clip, row.id, "sent")
    assert web.post(f"/sermons/{clip.sermon_id}/remove").status_code == 200


def test_a_clip_being_sent_isnt_made_again(clip: Ready, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("churchclips.web.routes.vertical.find_ffmpeg", lambda s: Path("ffmpeg"))
    web = clip.web()
    sent(clip)
    before = clip.path.read_bytes()
    card = web.post(f"/candidates/{clip.clip_id}/vertical/render")
    assert "Wait for the YouTube upload to finish, or cancel it." in card.text
    web.post(f"/sermons/{clip.sermon_id}/vertical")
    job = web.app.state.jobs.find("vertical", f"sermon-{clip.sermon_id}")  # type: ignore[attr-defined]
    for _ in range(200):
        if job.status != "running":
            break
        threading.Event().wait(0.02)
    assert job.status == "done", job.message
    assert "being sent to YouTube" in job.message
    assert clip.path.read_bytes() == before


def test_active_finds_by_clip_and_by_sermon(clip: Ready) -> None:
    with database(clip.settings) as session:
        assert service.active(session, candidate_id=clip.clip_id) is None
        sent(clip)
        assert service.active(session, candidate_id=clip.clip_id) is not None
        assert service.active(session, sermon_id=clip.sermon_id) is not None
        assert service.active(session, sermon_id=999) is None
