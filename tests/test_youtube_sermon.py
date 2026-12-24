"""Sending the full sermon: the video the person added, with a thumbnail if they like."""

from __future__ import annotations

import io
import os
import re
import threading
import time
from html import unescape
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from churchclips.core.models import CandidateRow, Run, Sermon, UploadRow
from churchclips.core.settings import Settings
from churchclips.youtube import upload as upload_module
from churchclips.youtube.api import YouTubeError
from churchclips.youtube.auth import Access
from churchclips.youtube.service import (
    MAX_THUMBNAIL,
    SendError,
    drop_thumbnails,
    keep_thumbnail,
    mark_unfinished,
    sermon_item,
    thumbnails_folder,
)
from churchclips.youtube.upload import Details, set_thumbnail, upload
from tests.fakes.youtube import FakeYouTube, error
from tests.test_web import VIDEO
from tests.test_youtube_pages import FORM, finish, mark_in, until
from tests.youtube_fixture import Ready, database, full_vault, ready


@pytest.fixture
def sermon(settings: Settings, tmp_path: Path) -> Ready:
    return ready(settings, tmp_path)


@pytest.fixture
def web(sermon: Ready):  # type: ignore[no-untyped-def]
    yield sermon.web()
    if sermon.fake.hold:
        sermon.fake.hold.set()


def picture(kind: str = "JPEG", color: str = "red") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (640, 360), color).save(out, kind)
    return out.getvalue()


def change(sermon: Ready, **values: object) -> None:
    with database(sermon.settings) as session:
        s = session.get(Sermon, sermon.sermon_id)
        for name, value in values.items():
            setattr(s, name, value)
        session.commit()


def source(sermon: Ready) -> Path:
    with database(sermon.settings) as session:
        s = session.get(Sermon, sermon.sermon_id)
        assert s is not None
        return Path(s.source_path)


def url(sermon: Ready, what: str) -> str:
    return f"/youtube/sermons/{sermon.sermon_id}/{what}"


def review(web: TestClient, sermon: Ready, thumb: bytes | None = None, **form: str) -> str:
    files = {"picture": ("anything.txt", thumb, "text/plain")} if thumb is not None else None
    return web.post(url(sermon, "review"), data=FORM | form, files=files).text


def thumb_in(page: str) -> str:
    found = re.search(r'name="thumbnail" value="([^"]*)"', page)
    assert found, page
    return found.group(1)


def send(web: TestClient, sermon: Ready, page: str, **form: str) -> str:
    data = FORM | {"thumbnail": thumb_in(page), "mark": mark_in(page)} | form
    return web.post(url(sermon, "send"), data=data).text


def page_of(web: TestClient, sermon: Ready) -> str:
    return unescape(web.get(f"/sermons/{sermon.sermon_id}").text)


# --- which file ---------------------------------------------------------------------------


def test_the_original_is_sent_and_never_the_preview_copy(
    sermon: Ready, web: TestClient, tmp_path: Path
) -> None:
    copy = tmp_path / "proxy.mp4"
    copy.write_bytes(b"a smaller copy")
    change(sermon, proxy_path=str(copy), video_codec="prores")
    page = review(web, sermon)
    assert "sermon.mp4" in page and "Our Church" in page
    assert "Sent to Our Church" in finish(web, send(web, sermon, page))
    assert sermon.fake.videos == [VIDEO]
    row = sermon.row(1)
    assert (row.kind, row.candidate_id, row.thumbnail) == ("sermon", None, None)


def test_a_moved_or_different_video_is_not_sent(sermon: Ready, web: TestClient) -> None:
    path = source(sermon)
    path.write_bytes(VIDEO + b"more")
    said = "The file at that place isn't the video you added."
    assert said in page_of(web, sermon) and said in unescape(review(web, sermon))
    path.unlink()
    said = f"The sermon video isn't where it was: {path}"
    assert said in page_of(web, sermon) and said in unescape(review(web, sermon))
    with database(sermon.settings) as session, pytest.raises(LookupError):
        sermon_item(session, 999, sermon.settings)
    assert sermon.fake.requests == []


def test_a_video_changed_while_it_waits_is_not_sent(sermon: Ready, web: TestClient) -> None:
    sermon.fake.hold = threading.Event()
    clip = web.post(f"/youtube/clips/{sermon.clip_id}/review", data=FORM).text
    web.post(f"/youtube/clips/{sermon.clip_id}/send", data=FORM | {"mark": mark_in(clip)})
    until(lambda: sermon.fake.uploading == 1)
    page = send(web, sermon, review(web, sermon))
    assert "Waiting its turn" in page
    source(sermon).write_bytes(VIDEO[::-1])  # the same size, another time
    sermon.fake.hold.set()
    assert "The video changed after you confirmed it. Review it again." in finish(web, page)
    assert len(sermon.fake.sessions) == 1


def test_it_needs_no_clip_and_no_finished_run(sermon: Ready, web: TestClient) -> None:
    with database(sermon.settings) as session:
        for run in session.query(Run):
            session.delete(run)
        session.commit()
        assert session.query(CandidateRow).count() == 0
        s = session.get(Sermon, sermon.sermon_id)
        assert s is not None
        s.duration_seconds = 1260.0
        session.commit()
    page = page_of(web, sermon)
    assert "Full sermon" in page and "21:00" in page and "Send full sermon to YouTube" in page
    assert "youtube.com/verify" in page  # over 15 minutes
    assert "Sent to Our Church" in finish(web, send(web, sermon, review(web, sermon)))
    assert "watch?v=VIDEO1" in page_of(web, sermon)


def test_the_form_starts_with_the_sermons_title(sermon: Ready, web: TestClient) -> None:
    page = web.get(url(sermon, "form")).text
    assert 'value="Synthetic sermon"' in page and 'type="file"' in page
    assert 'hx-encoding="multipart/form-data"' in page
    assert 'type="file"' not in web.get(f"/youtube/clips/{sermon.clip_id}/form").text


def test_a_sermon_and_its_clip_are_told_apart(sermon: Ready, web: TestClient) -> None:
    finish(web, send(web, sermon, review(web, sermon)))
    clip = web.post(f"/youtube/clips/{sermon.clip_id}/review", data=FORM).text
    assert "You sent this before" not in clip
    page = review(web, sermon)
    assert "You sent this before" in page
    assert "You sent this before" in send(web, sermon, page)
    assert len(sermon.fake.sessions) == 1


def test_only_from_this_computer(sermon: Ready) -> None:
    network = sermon.settings.web.model_copy(update={"host": "0.0.0.0"})
    sermon.settings = sermon.settings.model_copy(update={"web": network})
    web = sermon.web(client=("192.168.1.20", 50000))
    for what in ("review", "send"):
        assert web.post(url(sermon, what), data=FORM).status_code == 403
    assert "Send full sermon to YouTube" not in page_of(web, sermon)


# --- the thumbnail ------------------------------------------------------------------------


@pytest.mark.parametrize(("kind", "said"), [("JPEG", "image/jpeg"), ("PNG", "image/png")])
def test_a_thumbnail_goes_with_it(sermon: Ready, web: TestClient, kind: str, said: str) -> None:
    thumb = picture(kind)
    page = review(web, sermon, thumb)
    shown = web.get(f"/youtube/thumbnails/{thumb_in(page)}")
    assert shown.content == thumb and f"/youtube/thumbnails/{thumb_in(page)}" in page
    assert "Sent to Our Church" in finish(web, send(web, sermon, page))
    assert sermon.fake.thumbnails == [("VIDEO1", said, thumb)]
    until(lambda: not list(thumbnails_folder(sermon.settings).iterdir()))


def test_what_isnt_a_thumbnail_is_refused(sermon: Ready) -> None:
    gif, good = picture("GIF"), picture()
    for data in (b"", b"not a picture", gif, good[:200]):
        with pytest.raises(SendError, match="JPG or PNG"):
            keep_thumbnail(data, sermon.settings)
    with pytest.raises(SendError, match="2 MB"):
        keep_thumbnail(good + b"\0" * MAX_THUMBNAIL, sermon.settings)


def test_a_refused_thumbnail_keeps_what_was_typed(sermon: Ready, web: TestClient) -> None:
    page = unescape(review(web, sermon, b"no", title="My title"))
    assert "JPG or PNG" in page and 'value="My title"' in page and 'name="mark"' not in page


def test_another_thumbnail_needs_another_review(sermon: Ready, web: TestClient) -> None:
    first = review(web, sermon, picture())
    other = thumb_in(review(web, sermon, picture(color="blue")))
    page = send(web, sermon, first, thumbnail=other)
    assert "Something changed since you reviewed this" in page
    assert "Something changed" in send(web, sermon, first, thumbnail="")
    assert sermon.fake.requests == []


def test_back_keeps_the_thumbnail_and_it_can_be_taken_off(sermon: Ready, web: TestClient) -> None:
    name = thumb_in(review(web, sermon, picture()))
    back = review(web, sermon, thumbnail=name, back="1")
    assert thumb_in(back) == name and 'name="no_thumbnail"' in back
    assert thumb_in(review(web, sermon, thumbnail=name)) == name
    assert thumb_in(review(web, sermon, thumbnail=name, no_thumbnail="yes")) == ""


@pytest.mark.parametrize("name", ["../churchclips.db", "f" * 64 + ".jpg", "x.png"])
def test_a_made_up_thumbnail_name(sermon: Ready, web: TestClient, name: str) -> None:
    assert "Choose the thumbnail again." in review(web, sermon, thumbnail=name)
    assert web.get(f"/youtube/thumbnails/{name}").status_code == 404


def test_a_thumbnail_youtube_refuses_leaves_it_sent(sermon: Ready, web: TestClient) -> None:
    sermon.fake.trouble = lambda r: (
        error(403, "forbidden", "Verify your channel.") if "thumbnails" in r.url.path else None
    )
    page = unescape(finish(web, send(web, sermon, review(web, sermon, picture()))))
    assert "Sent, but YouTube didn't take the thumbnail: " in page and "Verify your" in page
    assert "watch?v=VIDEO1" in page and sermon.row(1).status == "sent"


def test_a_thumbnail_is_tried_again_after_a_lost_connection(
    sermon: Ready, web: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("churchclips.youtube.upload.THUMBNAIL_WAIT", 0.0)
    left = [2]

    def trouble(request: httpx2.Request) -> None:
        if "thumbnails" in request.url.path and left[0]:
            left[0] -= 1
            raise httpx2.ConnectError("gone")

    sermon.fake.trouble = trouble
    assert "Sent to Our Church" in finish(web, send(web, sermon, review(web, sermon, picture())))
    assert len(sermon.fake.thumbnails) == 1


def test_a_stop_during_the_thumbnail_is_still_sent(sermon: Ready) -> None:
    """The video is known to be on YouTube, so a restart must not call it unfinished."""
    with database(sermon.settings) as session:
        session.add(
            UploadRow(
                kind="sermon", sermon_id=sermon.sermon_id, channel_id="UC1",
                channel_title="Our Church", title="T", description="", visibility="private",
                made_for_kids=False, file_name="a", file_size=1, file_mtime_ns=1,
                status="sending", video_id="VIDEO9", thumbnail="x.jpg",
            )
        )  # fmt: skip
        session.commit()
        mark_unfinished(session)
    row = sermon.row(1)
    assert (row.status, row.video_id) == ("sent", "VIDEO9")
    assert row.message and "thumbnail" in row.message


def test_the_video_is_recorded_before_its_thumbnail_goes(sermon: Ready, web: TestClient) -> None:
    seen: list[tuple[str, str | None]] = []

    def trouble(request: httpx2.Request) -> None:
        if "thumbnails" in request.url.path:
            seen.append((sermon.row(1).status, sermon.row(1).video_id))

    sermon.fake.trouble = trouble
    finish(web, send(web, sermon, review(web, sermon, picture())))
    assert seen == [("sending", "VIDEO1")]


def test_old_thumbnails_go_when_the_app_starts(sermon: Ready) -> None:
    name = keep_thumbnail(picture(), sermon.settings)
    kept = thumbnails_folder(sermon.settings) / name
    assert kept.is_file()
    two_days_ago = time.time() - 2 * 24 * 3600
    os.utime(kept, (two_days_ago, two_days_ago))
    sermon.web()
    assert not kept.exists()


# --- large files --------------------------------------------------------------------------


def test_a_large_video_is_read_a_piece_at_a_time(tmp_path: Path) -> None:
    size, asked = 100 * 1024 * 1024, list[int]()
    path = tmp_path / "large.mp4"
    with path.open("wb") as f:
        f.truncate(size)

    class Counted(io.FileIO):
        def read(self, count: int = -1) -> bytes:  # type: ignore[override]
            asked.append(count)
            return super().read(count)

    class Counting(FakeYouTube):
        taken = 0

        def piece(self, request: httpx2.Request) -> httpx2.Response:
            self.taken += len(request.content)
            if self.taken < size:
                return httpx2.Response(308, headers={"Range": f"bytes=0-{self.taken - 1}"})
            return httpx2.Response(200, json={"id": "BIG", "status": {}})

    fake = Counting()
    http = fake.client()
    d = Details("T", "", "private", None, False)
    with Counted(path) as file:
        done = upload(
            http, file, size, d, Access(http, "client", full_vault()),
            progress=lambda n: None, cancelled=lambda: False,
        )  # fmt: skip
    assert (done.video_id, fake.taken) == ("BIG", size)
    assert min(asked) > 0 and max(asked) == upload_module.PIECE


def test_a_video_written_over_while_it_goes_is_not_finished(
    sermon: Ready, web: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exporting the sermon again to the same place would otherwise send half of each."""
    monkeypatch.setattr("churchclips.youtube.upload.PIECE", 100)
    path, seen = source(sermon), [0]

    def trouble(request: httpx2.Request) -> None:
        if request.method == "PUT":
            seen[0] += 1
            if seen[0] == 1:
                path.write_bytes(VIDEO[::-1])

    sermon.fake.trouble = trouble
    page = finish(web, send(web, sermon, review(web, sermon)))
    assert "The video changed while it was being sent" in page
    assert sermon.fake.videos == [] and sermon.row(1).status == "failed"


# --- found by the final review ------------------------------------------------------------


def test_a_late_new_token_isnt_mistaken_for_a_thumbnail_that_went(tmp_path: Path) -> None:
    """After sleep: three lost connections, an old token, and a renewal that fails once."""
    path = tmp_path / "a.jpg"
    path.write_bytes(picture())
    fake, waits = FakeYouTube(), list[float]()
    seen = {"thumbnail": 0, "token": 0}

    def trouble(request: httpx2.Request) -> httpx2.Response | None:
        if "thumbnails" in request.url.path:
            seen["thumbnail"] += 1
            if seen["thumbnail"] < 3:
                raise httpx2.ConnectError("gone")
            return error(401, "authError") if seen["thumbnail"] == 3 else None
        if "token" in request.url.path:
            seen["token"] += 1
            if seen["token"] == 2:
                raise httpx2.ConnectError("gone")
        return None

    fake.trouble = trouble
    http = fake.client()
    set_thumbnail(http, Access(http, "client", full_vault()), "V", path, sleep=waits.append)
    assert len(fake.thumbnails) == 1 and len(waits) == 3


def test_a_thumbnail_that_never_goes_is_always_reported(tmp_path: Path) -> None:
    path = tmp_path / "a.jpg"
    path.write_bytes(picture())
    for lost in range(5):  # the old token turns up at each try in turn
        fake, seen = FakeYouTube(), [0]

        def trouble(
            request: httpx2.Request, seen: list[int] = seen, lost: int = lost
        ) -> httpx2.Response | None:
            if "thumbnails" not in request.url.path:
                return None
            seen[0] += 1
            if seen[0] == lost + 1:
                return error(401, "authError")
            raise httpx2.ConnectError("gone")

        fake.trouble = trouble
        http = fake.client()
        with pytest.raises(YouTubeError):
            set_thumbnail(http, Access(http, "c", full_vault()), "V", path, sleep=lambda s: None)
        assert fake.thumbnails == []


def test_a_refused_thumbnail_doesnt_hide_the_release_time(sermon: Ready, web: TestClient) -> None:
    sermon.fake.trouble = lambda r: (
        error(403, "forbidden", "No.") if "thumbnails" in r.url.path else None
    )
    form = {"visibility": "scheduled", "date": "2099-01-05", "time": "12:00"}
    page = unescape(finish(web, send(web, sermon, review(web, sermon, picture(), **form), **form)))
    assert "didn't take the thumbnail" in page and "Goes public Monday, January 5" in page
    assert "You can set it in YouTube Studio." in page  # not by sending the sermon again


def test_the_clean_up_leaves_a_picture_someone_just_chose(sermon: Ready, web: TestClient) -> None:
    """A second copy of the app cleans up when it first may send, which can be mid-review."""
    page = review(web, sermon, picture())
    with database(sermon.settings) as session:
        drop_thumbnails(session, sermon.settings)
    assert "Sent to Our Church" in finish(web, send(web, sermon, page))
    assert len(sermon.fake.thumbnails) == 1
