"""The queue: one video at a time, checked again just before it goes."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

import httpx2
import pytest

from churchclips.core.database import make_engine, make_session_factory
from churchclips.core.models import CandidateRow, UploadRow
from churchclips.core.settings import Settings
from churchclips.youtube.sender import Sender
from tests.fakes.youtube import error
from tests.test_youtube_service import change, sent, set_status
from tests.youtube_fixture import CLIP, Ready, database, ready


@pytest.fixture
def clip(settings: Settings, tmp_path: Path) -> Ready:
    return ready(settings, tmp_path)


@pytest.fixture
def sender(clip: Ready):  # type: ignore[no-untyped-def]
    engine = make_engine(clip.settings)
    yield Sender(make_session_factory(engine), lambda: clip.settings, clip.vault, clip.fake.client)
    if clip.fake.hold:
        clip.fake.hold.set()
    engine.dispose()


def until(true) -> None:  # type: ignore[no-untyped-def]
    for _ in range(500):
        if true():
            return
        time.sleep(0.01)
    raise AssertionError("it never happened")


def finished(clip: Ready, upload_id: int) -> UploadRow:
    until(lambda: clip.row(upload_id).status not in ("waiting", "sending"))
    return clip.row(upload_id)


def several(clip: Ready, count: int) -> list[int]:
    """Rows waiting for the same clip, as if they were different videos."""
    ids = []
    for _ in range(count):
        ids.append(sent(clip, again=True).id)
        set_status(clip, ids[-1], "sent")
    for i in ids:
        set_status(clip, i, "waiting")
    return ids


def test_a_confirmed_clip_is_sent(clip: Ready, sender: Sender) -> None:
    row = sent(clip, title="Grace & 🎉")
    assert not sender.busy()
    sender.put(row.id)
    done = finished(clip, row.id)
    assert (done.status, done.video_id, done.message) == ("sent", "VIDEO1", None)
    assert done.finished_at is not None
    assert clip.fake.videos == [CLIP]
    assert clip.fake.sessions[0]["snippet"]["title"] == "Grace & 🎉"
    until(lambda: not sender.busy())


def test_one_at_a_time_and_a_failure_doesnt_stop_the_rest(clip: Ready, sender: Sender) -> None:
    ids = several(clip, 3)
    starts = [0]

    def second_fails(request: httpx2.Request) -> httpx2.Response | None:
        if request.method == "POST" and "/upload/" in request.url.path:
            starts[0] += 1
            if starts[0] == 2:
                return error(400, "invalidTitle")
        return None

    clip.fake.trouble = second_fails
    for i in ids:
        sender.put(i)
    rows = [finished(clip, i) for i in ids]
    assert [r.status for r in rows] == ["sent", "failed", "sent"]
    assert "refused the title" in (rows[1].message or "")
    assert clip.fake.most_at_once == 1 and len(clip.fake.videos) == 2


def test_a_waiting_one_can_be_cancelled(clip: Ready, sender: Sender) -> None:
    clip.fake.hold = threading.Event()
    first, second = several(clip, 2)
    sender.put(first)
    sender.put(second)
    until(lambda: clip.fake.uploading == 1)
    assert sender.busy()
    assert sender.cancel(second) is True
    assert sender.cancel(first) is False  # its only piece has gone
    clip.fake.hold.set()
    assert finished(clip, first).status == "sent"
    assert finished(clip, second).status == "cancelled"
    until(lambda: not sender.busy())
    assert len(clip.fake.sessions) == 1


def test_cancelling_part_way(clip: Ready, sender: Sender, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("churchclips.youtube.upload.PIECE", 500)
    clip.fake.hold = threading.Event()
    row = sent(clip)
    sender.put(row.id)
    until(lambda: clip.fake.uploading == 1)
    assert sender.cancel(row.id) is True
    clip.fake.hold.set()
    done = finished(clip, row.id)
    assert done.status == "cancelled" and clip.fake.videos == []


def test_progress_is_what_youtube_has(
    clip: Ready, sender: Sender, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("churchclips.youtube.upload.PIECE", len(CLIP) // 2)
    row = sent(clip)
    seen: list[float] = []

    def look(request: httpx2.Request) -> None:
        if request.method == "PUT":
            seen.append(sender.sent_share(row.id))

    clip.fake.trouble = look
    sender.put(row.id)
    finished(clip, row.id)
    assert seen == [0.0, 0.5]


def test_it_is_checked_again_before_it_goes(clip: Ready, sender: Sender) -> None:
    row = sent(clip)
    change(clip, status="proposed")
    sender.put(row.id)
    done = finished(clip, row.id)
    assert (done.status, done.message) == ("failed", "Approve the clip first.")
    assert clip.fake.requests == []


def test_youtube_choosing_another_visibility_is_said(clip: Ready, sender: Sender) -> None:
    clip.fake.privacy = "private"
    row = sent(clip, visibility="public")
    sender.put(row.id)
    done = finished(clip, row.id)
    assert (done.status, done.message) == (
        "sent",
        "Sent, but YouTube made it private. Check it in YouTube Studio.",
    )


def test_a_scheduled_one_has_nothing_to_say(clip: Ready, sender: Sender) -> None:
    row = sent(clip, visibility="scheduled", date="2099-01-05", time="12:00")
    sender.put(row.id)
    done = finished(clip, row.id)
    assert (done.status, done.message) == ("sent", None)


def test_not_knowing_is_said_and_never_sent_twice(
    clip: Ready, sender: Sender, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("UPLOAD-KEY")

    monkeypatch.setattr("churchclips.youtube.sender.upload", broken)
    caplog.set_level(logging.DEBUG, logger="churchclips")
    row = sent(clip)
    sender.put(row.id)
    done = finished(clip, row.id)
    assert (done.status, done.message) == (
        "unfinished",
        "Didn't finish. Check YouTube Studio before sending it again.",
    )
    assert "UPLOAD-KEY" not in caplog.text and "RuntimeError" in caplog.text


def test_a_record_that_is_gone_doesnt_stop_the_queue(clip: Ready, sender: Sender) -> None:
    sender.put(999)
    row = sent(clip)
    sender.put(row.id)
    assert finished(clip, row.id).status == "sent"
    with database(clip.settings) as session:
        assert session.get(CandidateRow, clip.clip_id) is not None


def test_a_file_that_cant_be_opened_is_a_failure(
    clip: Ready, sender: Sender, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = sent(clip)

    def gone(*args: object) -> Path:
        return clip.path.with_name("gone.mp4")

    monkeypatch.setattr("churchclips.youtube.sender.recheck", gone)
    sender.put(row.id)
    done = finished(clip, row.id)
    assert (done.status, done.message) == ("failed", "The file can't be read.")


def test_the_outcome_is_kept_when_the_database_is_busy(clip: Ready, sender: Sender) -> None:
    from sqlalchemy.exc import OperationalError

    row = sent(clip)
    real, left = sender._sessions, [2]

    def busy_at_first():  # type: ignore[no-untyped-def]
        if clip.fake.videos and left[0]:
            left[0] -= 1
            raise OperationalError("busy", {}, Exception("locked"))
        return real()

    sender._sessions = busy_at_first  # type: ignore[assignment]
    sender.put(row.id)
    assert finished(clip, row.id).status == "sent" and left == [0]


def test_a_busy_database_at_the_start_only_delays_it(
    clip: Ready, sender: Sender, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import OperationalError

    from churchclips.youtube import sender as module

    row, real, left = sent(clip), module.recheck, [2]

    def busy(*args):  # type: ignore[no-untyped-def]
        if left[0]:
            left[0] -= 1
            raise OperationalError("busy", {}, Exception("locked"))
        return real(*args)

    monkeypatch.setattr(module, "recheck", busy)
    sender.put(row.id)
    assert finished(clip, row.id).status == "sent"


def test_trouble_before_it_starts_is_a_failure_not_a_wait(
    clip: Ready, sender: Sender, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object) -> Path:
        raise RuntimeError("something odd")

    monkeypatch.setattr("churchclips.youtube.sender.recheck", broken)
    row = sent(clip)
    sender.put(row.id)
    done = finished(clip, row.id)
    assert (done.status, done.message) == ("failed", "It couldn't be started. Try again.")
    assert clip.fake.requests == []


def test_a_cancel_that_cant_be_saved_can_be_tried_again(clip: Ready, sender: Sender) -> None:
    from sqlalchemy.exc import OperationalError

    clip.fake.hold = threading.Event()
    first, second = several(clip, 2)
    sender.put(first)
    until(lambda: clip.fake.uploading == 1)
    sender.put(second)
    real = sender._sessions

    def busy():  # type: ignore[no-untyped-def]
        raise OperationalError("busy", {}, Exception("locked"))

    sender._sessions = busy  # type: ignore[assignment]
    with pytest.raises(OperationalError):
        sender.cancel(second)
    sender._sessions = real
    assert sender.can_cancel(second) and sender.cancel(second)
    assert clip.row(second).status == "cancelled"
    clip.fake.hold.set()
    until(lambda: not sender.busy())
