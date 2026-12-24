"""Sending a video in pieces, and carrying on after trouble. YouTube is a stand-in."""

from __future__ import annotations

import io
import logging
import os
from datetime import UTC, datetime

import httpx2
import pytest

from churchclips.youtube import upload as module
from churchclips.youtube.api import YouTubeError
from churchclips.youtube.auth import Access
from churchclips.youtube.upload import (
    Cancelled,
    Details,
    Unfinished,
    Uploaded,
    metadata,
    upload,
)
from churchclips.youtube.vault import CLIENT_SECRET, REFRESH_TOKEN, MemoryVault, VaultError
from tests.fakes.youtube import SESSION, TOKEN_URL, FakeYouTube, error

PIECE = 256 * 1024
WHEN = datetime(2027, 1, 5, 18, 0, tzinfo=UTC)


def details(visibility: str = "private", when: datetime | None = None) -> Details:
    return Details("Grace", "Sundays at 9", visibility, when, False)


class Sending:
    """One upload with a clock that only moves when it waits."""

    def __init__(self, fake: FakeYouTube, video: bytes, d: Details | None = None) -> None:
        self.fake, self.video, self.d = fake, video, d or details()
        self.now, self.stop, self.shown = 0.0, False, list[int]()
        vault = MemoryVault()
        vault.set(CLIENT_SECRET, "SECRET")
        vault.set(REFRESH_TOKEN, "REFRESH")
        self.http = fake.client()
        self.access = Access(self.http, "client", vault)

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def run(self) -> Uploaded:
        return upload(
            self.http, io.BytesIO(self.video), len(self.video), self.d, self.access,
            progress=self.shown.append, cancelled=lambda: self.stop,
            sleep=self.sleep, clock=lambda: self.now,
        )  # fmt: skip


@pytest.fixture(autouse=True)
def small_pieces(monkeypatch: pytest.MonkeyPatch) -> None:
    assert module.PIECE == 8 * 1024 * 1024
    monkeypatch.setattr(module, "PIECE", PIECE)


def pieces(fake: FakeYouTube) -> list[str]:
    return [r.headers["Content-Range"] for r in fake.requests if r.method == "PUT"]


def is_piece(request: httpx2.Request) -> bool:
    return request.method == "PUT" and "*" not in request.headers["Content-Range"]


def test_every_upload_says_who_can_see_it() -> None:
    assert metadata(details("scheduled", WHEN)) == {
        "snippet": {"title": "Grace", "description": "Sundays at 9"},
        "status": {
            "privacyStatus": "private",
            "publishAt": "2027-01-05T18:00:00Z",
            "selfDeclaredMadeForKids": False,
        },
    }
    for visibility in ("private", "unlisted", "public"):
        assert metadata(details(visibility))["status"] == {
            "privacyStatus": visibility,
            "selfDeclaredMadeForKids": False,
        }


def test_a_visibility_it_doesnt_know_is_never_sent() -> None:
    for bad in (details("scheduled"), details("everyone"), details("public", WHEN)):
        with pytest.raises(ValueError):
            metadata(bad)


@pytest.mark.parametrize("size", [1, PIECE, PIECE * 5 // 2])
def test_the_video_arrives_whole(size: int) -> None:
    fake = FakeYouTube()
    sending = Sending(fake, os.urandom(size))
    done = sending.run()
    assert fake.videos == [sending.video]
    assert (done.video_id, done.privacy, done.publish_at) == ("VIDEO1", "private", None)
    assert sending.shown == sorted(sending.shown) and sending.shown[-1] == size
    start = fake.requests[1]
    assert start.url.params["part"] == "snippet,status"
    assert start.url.params["uploadType"] == "resumable"
    assert start.headers["X-Upload-Content-Type"] == "video/*"


def test_a_release_time_comes_back() -> None:
    done = Sending(FakeYouTube(), b"x", details("scheduled", WHEN)).run()
    assert (done.privacy, done.publish_at) == ("private", WHEN)


def test_it_carries_on_from_what_youtube_kept() -> None:
    fake = FakeYouTube()
    sending = Sending(fake, os.urandom(PIECE * 2))

    def keeps_part(request: httpx2.Request) -> httpx2.Response | None:
        if is_piece(request) and not fake.received:
            fake.received = request.content[:1000]
            return fake.state()
        return None

    fake.trouble = keeps_part
    sending.run()
    assert fake.videos == [sending.video]
    assert pieces(fake)[1].startswith("bytes 1000-")


@pytest.mark.parametrize("how", ["dropped", "503"])
def test_it_carries_on_after_trouble(how: str) -> None:
    fake = FakeYouTube()
    sending = Sending(fake, os.urandom(PIECE * 3))
    left = [3]

    def drops(request: httpx2.Request) -> httpx2.Response | None:
        if request.method == "PUT" and len(fake.received) == PIECE and left[0]:
            left[0] -= 1
            if how == "dropped":
                raise httpx2.ReadError("gone")
            return httpx2.Response(503)
        return None

    fake.trouble = drops
    sending.run()
    assert fake.videos == [sending.video]
    assert len(fake.sessions) == 1
    assert sending.now == 1 + 2 + 4
    assert f"bytes */{PIECE * 3}" in pieces(fake)


def test_a_lost_last_answer_is_asked_about_not_sent_again() -> None:
    fake = FakeYouTube()
    sending = Sending(fake, b"abc")

    def lost(request: httpx2.Request) -> httpx2.Response | None:
        if is_piece(request):
            fake.piece(request)
            raise httpx2.ReadTimeout("no answer")
        return None

    fake.trouble = lost
    assert sending.run().video_id == "VIDEO1"
    assert len(fake.sessions) == 1 and len([p for p in pieces(fake) if "*" not in p]) == 1


@pytest.mark.parametrize("after", ["silence", "gone", "signed out"])
def test_when_nobody_can_tell_it_says_so(after: str) -> None:
    fake = FakeYouTube()
    sending = Sending(fake, b"abc")
    asked = [0]

    def lost(request: httpx2.Request) -> httpx2.Response | None:
        if request.method == "PUT":
            asked[0] += 1
            if asked[0] == 1 or after == "silence":
                raise httpx2.ReadTimeout("no answer")
            return httpx2.Response(404 if after == "gone" else 401)
        return None

    fake.trouble = lost
    with pytest.raises(Unfinished):
        sending.run()
    assert len(fake.sessions) == 1
    assert sending.now <= 700


def test_it_gives_up_after_ten_minutes_without_progress() -> None:
    fake = FakeYouTube()
    sending = Sending(fake, os.urandom(PIECE * 2))

    def dead(request: httpx2.Request) -> httpx2.Response | None:
        if request.method == "PUT":
            raise httpx2.ConnectError("off")
        return None

    fake.trouble = dead
    with pytest.raises(YouTubeError, match="Couldn't reach YouTube"):
        sending.run()
    assert 600 <= sending.now <= 661


def test_starting_is_tried_again_because_no_video_exists_yet() -> None:
    fake = FakeYouTube()
    left = [2]

    def slow_start(request: httpx2.Request) -> httpx2.Response | None:
        if left[0] and request.method == "POST":  # the sign-in or the start
            left[0] -= 1
            raise httpx2.ConnectError("off")
        return None

    fake.trouble = slow_start
    assert Sending(fake, b"abc").run().video_id == "VIDEO1"


def test_a_sign_in_that_ends_part_way_is_renewed() -> None:
    fake = FakeYouTube()
    sending = Sending(fake, os.urandom(PIECE * 3))
    refused = [False]

    def expires(request: httpx2.Request) -> httpx2.Response | None:
        if is_piece(request) and len(fake.received) == PIECE and not refused[0]:
            refused[0] = True
            return httpx2.Response(401)
        return None

    fake.trouble = expires
    sending.run()
    assert fake.videos == [sending.video] and len(fake.sessions) == 1
    assert fake.tokens_given == 2
    assert fake.requests[-1].headers["Authorization"] == "Bearer ACCESS-2"


def test_the_internet_dropping_while_the_sign_in_is_renewed() -> None:
    fake = FakeYouTube()
    sending = Sending(fake, os.urandom(PIECE * 2))
    state = {"refused": False, "drops": 2}

    def both(request: httpx2.Request) -> httpx2.Response | None:
        if is_piece(request) and fake.received and not state["refused"]:
            state["refused"] = True
            return httpx2.Response(401)
        if state["refused"] and str(request.url) == TOKEN_URL and state["drops"]:
            state["drops"] -= 1
            raise httpx2.ConnectError("off")
        return None

    fake.trouble = both
    sending.run()
    assert fake.videos == [sending.video] and len(fake.sessions) == 1


def test_a_full_day_is_said_and_not_tried_again() -> None:
    fake = FakeYouTube()

    def full(request: httpx2.Request) -> httpx2.Response | None:
        return error(403, "quotaExceeded") if "/upload/" in request.url.path else None

    fake.trouble = full
    with pytest.raises(YouTubeError, match="limit for today"):
        Sending(fake, b"abc").run()
    assert len([r for r in fake.requests if "/upload/" in r.url.path]) == 1


def test_cancel_between_pieces() -> None:
    fake = FakeYouTube()
    sending = Sending(fake, os.urandom(PIECE * 3))

    def stop(request: httpx2.Request) -> None:
        sending.stop = is_piece(request) or sending.stop

    fake.trouble = stop
    with pytest.raises(Cancelled):
        sending.run()
    assert fake.videos == [] and len(pieces(fake)) == 1
    assert fake.requests[-1].method == "DELETE"


def test_cancel_while_waiting_for_the_internet() -> None:
    fake = FakeYouTube()
    sending = Sending(fake, os.urandom(PIECE * 3))

    def off(request: httpx2.Request) -> None:
        if request.method == "PUT":
            sending.stop = True
            raise httpx2.ConnectError("off")

    fake.trouble = off
    with pytest.raises(Cancelled):
        sending.run()


def test_too_late_to_cancel_once_the_last_piece_has_gone() -> None:
    fake = FakeYouTube()
    sending = Sending(fake, b"abc")

    def late(request: httpx2.Request) -> None:
        if is_piece(request):
            sending.stop = True
            fake.piece(request)
            raise httpx2.ReadTimeout("no answer")

    fake.trouble = late
    assert sending.run().video_id == "VIDEO1"


@pytest.mark.parametrize("where", ["https://example.com/up", "http://www.googleapis.com/up", ""])
def test_the_video_only_ever_goes_to_google(where: str) -> None:
    fake = FakeYouTube()

    def elsewhere(request: httpx2.Request) -> httpx2.Response | None:
        if request.method == "POST" and "/upload/" in request.url.path:
            return httpx2.Response(200, headers={"Location": where} if where else {})
        return None

    fake.trouble = elsewhere
    with pytest.raises(YouTubeError):
        Sending(fake, b"abc").run()
    assert pieces(fake) == []


def test_a_file_that_shrinks_part_way_is_an_error() -> None:
    fake = FakeYouTube()
    sending = Sending(fake, b"abc")
    with pytest.raises(YouTubeError, match="changed"):
        upload(
            sending.http, io.BytesIO(b"ab"), 3, sending.d, sending.access,
            progress=lambda n: None, cancelled=lambda: False,
            sleep=sending.sleep, clock=lambda: sending.now,
        )  # fmt: skip


@pytest.mark.parametrize("status", [400, 404, 0])
def test_the_upload_address_is_never_shown_or_logged(
    status: int, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="churchclips")
    fake = FakeYouTube()

    def refuse(request: httpx2.Request) -> httpx2.Response | None:
        if request.method != "PUT":
            return None
        if not status:
            raise httpx2.ConnectError(f"cannot reach {request.url}")
        return httpx2.Response(status)

    fake.trouble = refuse
    with pytest.raises((YouTubeError, Unfinished)) as caught:
        Sending(fake, os.urandom(PIECE * 2)).run()
    assert "UPLOAD-KEY" in SESSION
    assert "UPLOAD-KEY" not in str(caught.value) + repr(caught.value) + caplog.text
    assert caught.value.__cause__ is None and (
        caught.value.__context__ is None or caught.value.__suppress_context__
    )


# --- from the final review --------------------------------------------------------------------


def test_a_long_sleep_of_the_computer_is_not_ten_minutes_of_trying() -> None:
    """On Windows the clock goes on while the computer sleeps."""
    fake = FakeYouTube()
    s = Sending(fake, os.urandom(PIECE * 3))
    seen = [0]

    def trouble(request: httpx2.Request) -> None:
        if request.method == "PUT":
            seen[0] += 1
            if seen[0] == 2:
                s.now += 8 * 3600
                raise httpx2.ConnectError("gone")

    fake.trouble = trouble
    s.run()
    assert fake.videos == [s.video]


def test_a_missing_sign_in_is_said_at_once() -> None:
    s = Sending(FakeYouTube(), b"video")
    s.access = Access(s.http, "client", MemoryVault())
    with pytest.raises(YouTubeError, match="Connect your YouTube channel"):
        s.run()
    assert s.now == 0


def test_a_keychain_that_refuses_is_said_at_once() -> None:
    class Locked(MemoryVault):
        asked = 0

        def get(self, name: str) -> str | None:
            self.asked += 1
            raise VaultError("The keychain could not be read.")

    s, vault = Sending(FakeYouTube(), b"video"), Locked()
    s.access = Access(s.http, "client", vault)
    with pytest.raises(YouTubeError, match="could not be read"):
        s.run()
    assert (s.now, vault.asked) == (0, 1)


@pytest.mark.parametrize("status", [400, 403, 429])
def test_a_lost_last_answer_then_a_refusal_is_unfinished(status: int) -> None:
    fake = FakeYouTube()
    s = Sending(fake, b"video")

    def trouble(request: httpx2.Request) -> httpx2.Response | None:
        if is_piece(request):
            fake.piece(request)
            raise httpx2.ReadError("lost")
        return error(status, "rateLimitExceeded") if request.method == "PUT" else None

    fake.trouble = trouble
    with pytest.raises(Unfinished):
        s.run()
    assert len(fake.videos) == 1  # so it must not be called failed


def test_a_refused_last_piece_is_a_plain_failure() -> None:
    fake = FakeYouTube()
    fake.trouble = lambda r: error(403, "quotaExceeded") if r.method == "PUT" else None
    with pytest.raises(YouTubeError, match="limit"):
        Sending(fake, b"video").run()


def test_cancel_just_before_the_last_piece_is_kept() -> None:
    fake = FakeYouTube()
    s = Sending(fake, b"video")

    def too_late() -> bool:
        s.stop = True  # pressed at the last moment, before it was too late
        return False

    with pytest.raises(Cancelled):
        upload(
            s.http, io.BytesIO(s.video), len(s.video), s.d, s.access,
            progress=s.shown.append, cancelled=lambda: s.stop, committed=too_late,
            sleep=s.sleep, clock=lambda: s.now,
        )  # fmt: skip
    assert fake.videos == []
