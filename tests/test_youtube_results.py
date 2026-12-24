"""Reading views and likes from YouTube, against a stand-in."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx2
import pytest

from churchclips.core.models import UploadRow
from churchclips.core.settings import Settings
from churchclips.youtube.api import YouTubeError
from churchclips.youtube.auth import Access
from churchclips.youtube.results import (
    AnalyticsOff,
    Numbers,
    Results,
    first_weeks,
    numbers,
    ready_on,
    released_at,
    week_of,
)
from tests.fakes.youtube import FakeYouTube, error
from tests.youtube_fixture import connected, full_vault

NOW = datetime(2027, 1, 10, 18, 0, tzinfo=UTC)


def video(**changes: object) -> dict[str, object]:
    return {
        "snippet": {"publishedAt": "2026-12-22T13:00:00Z"},
        "statistics": {"viewCount": "148", "likeCount": "11", "commentCount": "2"},
        "status": {"privacyStatus": "public"},
        "contentDetails": {"duration": "PT1M5S"},
    } | changes


def row(video_id: str, **changes: object) -> UploadRow:
    values = {
        "kind": "clip", "sermon_id": 1, "channel_id": "UC1", "channel_title": "Our Church",
        "title": "T", "description": "", "visibility": "public", "made_for_kids": False,
        "file_name": "a.mp4", "file_size": 1, "file_mtime_ns": 1, "status": "sent",
        "video_id": video_id, "finished_at": datetime(2026, 12, 22, 13, 0),
    }  # fmt: skip
    return UploadRow(**(values | changes))


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def fake() -> FakeYouTube:
    fake = FakeYouTube()
    fake.stats = {"A": video(), "B": video()}
    fake.weeks = {"A": 262}
    return fake


@pytest.fixture
def access(fake: FakeYouTube) -> Access:
    return Access(fake.client(), "client", full_vault())


@pytest.fixture
def box(settings: Settings) -> dict[str, Settings]:
    return {"settings": connected(settings)}


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def results(fake: FakeYouTube, box: dict[str, Settings], clock: Clock) -> Results:
    return Results(lambda: box["settings"], full_vault(), fake.client, clock, lambda: NOW)


def asked(fake: FakeYouTube, path: str) -> list[httpx2.Request]:
    return [r for r in fake.requests if path in r.url.path]


# --- one request at a time ----------------------------------------------------------------


def test_numbers_are_asked_for_fifty_at_a_time(fake: FakeYouTube, access: Access) -> None:
    ids = [f"V{i}" for i in range(120)]
    fake.stats = {i: video() for i in ids}
    assert set(numbers(fake.client(), access, ids)) == set(ids)
    sizes = [len(r.url.params["id"].split(",")) for r in asked(fake, "/v3/videos")]
    assert sizes == [50, 50, 20]
    part = asked(fake, "/v3/videos")[0].url.params["part"]
    assert part == "snippet,statistics,status,contentDetails,liveStreamingDetails"


def test_what_is_read_about_a_video(fake: FakeYouTube, access: Access) -> None:
    fake.stats = {
        "A": video(statistics={"viewCount": "148"}),
        "B": video(
            liveStreamingDetails={},
            contentDetails={"duration": "PT1H2M"},
            status={"privacyStatus": "private", "publishAt": "2027-02-01T12:00:00Z"},
        ),
        "C": {"statistics": {}},
    }
    found = numbers(fake.client(), access, ["A", "B", "C", "GONE"])
    a, b, c = found["A"], found["B"], found["C"]
    assert (a.views, a.likes, a.comments, a.seconds) == (148, None, None, 65)
    assert (a.privacy, a.live) == ("public", False)
    assert a.published_at == datetime(2026, 12, 22, 13, 0, tzinfo=UTC)
    assert (b.live, b.seconds, b.privacy) == (True, 3720, "private")
    assert b.publish_at == datetime(2027, 2, 1, 12, 0, tzinfo=UTC)
    assert (c.views, c.seconds, c.published_at, c.publish_at) == (None, None, None, None)
    assert "GONE" not in found


def test_the_first_week_is_in_youtubes_days() -> None:
    released = datetime(2026, 12, 22, 13, 0, tzinfo=UTC)
    assert week_of(released) == (date(2026, 12, 22), date(2026, 12, 28))
    assert ready_on(released) == date(2027, 1, 1)
    just_after_midnight = datetime(2026, 12, 22, 0, 30, tzinfo=ZoneInfo("America/Chicago"))
    assert week_of(just_after_midnight)[0] == date(2026, 12, 21)


def test_first_weeks_are_asked_for_by_release_date(fake: FakeYouTube, access: Access) -> None:
    fake.weeks = {"A": 262, "B": 117}
    day = datetime(2026, 12, 8, 13, 0, tzinfo=UTC)
    released = {
        "A": day,
        "B": day.replace(hour=20),
        "NONE": day.replace(day=11),
        "NEW": datetime(2027, 1, 1, 13, 0, tzinfo=UTC),
    }
    found = first_weeks(fake.client(), access, "UC1", released, date(2027, 1, 10))
    assert found == ({"A": 262, "B": 117}, None)
    first, second = sorted(asked(fake, "/v2/reports"), key=lambda r: r.url.params["startDate"])
    assert first.url.host == "youtubeanalytics.googleapis.com"
    params = dict(first.url.params)
    assert params["ids"] == "channel==UC1" and params["metrics"] == "views"
    assert params["dimensions"] == "video" and params["filters"] == "video==A,B"
    assert (params["startDate"], params["endDate"]) == ("2026-12-08", "2026-12-14")
    assert second.url.params["filters"] == "video==NONE"


@pytest.mark.parametrize(
    "answer",
    [
        error(403, "accessNotConfigured"),
        httpx2.Response(
            403,
            json={"error": {"message": "Off", "details": [{"reason": "SERVICE_DISABLED"}]}},
        ),
    ],
)
def test_analytics_that_is_off(fake: FakeYouTube, access: Access, answer: httpx2.Response) -> None:
    fake.trouble = lambda r: answer if "/v2/reports" in r.url.path else None
    released = {"A": datetime(2026, 12, 8, 13, 0, tzinfo=UTC)}
    found, why = first_weeks(fake.client(), access, "UC1", released, date(2027, 1, 10))
    assert found == {} and isinstance(why, AnalyticsOff)


def test_a_daily_limit_on_reading_isnt_the_upload_limit(fake: FakeYouTube, access: Access) -> None:
    fake.trouble = lambda r: error(403, "quotaExceeded") if "/v3/videos" in r.url.path else None
    with pytest.raises(YouTubeError, match="won't give any more numbers today"):
        numbers(fake.client(), access, ["A"])


# --- when a video came out ----------------------------------------------------------------


def test_the_release_time_of_a_sent_video() -> None:
    when = datetime(2026, 12, 29, 13, 0)
    assert released_at(row("A"), None, NOW) == datetime(2026, 12, 22, 13, 0, tzinfo=UTC)
    scheduled = row("A", visibility="scheduled", publish_at=when)
    assert released_at(scheduled, None, NOW) == when.replace(tzinfo=UTC)
    assert released_at(row("A", visibility="private"), None, NOW) is None
    assert released_at(row("A", visibility="unlisted"), None, NOW) is None


def known(minutes: int | None) -> Numbers:
    """A public video, published so many minutes after its upload."""
    out = None if minutes is None else UPLOADED + timedelta(minutes=minutes)
    return Numbers("A", 1, 1, 1, "public", out, None, 60, False)


UPLOADED = datetime(2026, 12, 22, 13, 0, tzinfo=UTC)


@pytest.mark.parametrize("visibility", ["private", "unlisted", "public"])
def test_opened_in_studio_soon_after_the_upload(visibility: str) -> None:
    video = known(20)
    assert released_at(row("A", visibility=visibility), video, NOW) == video.published_at


def test_a_scheduled_video_published_early() -> None:
    """Before the planned time the plan is surely wrong. After it, a published time right
    at the upload could be either one's, so nobody can tell."""
    planned = NOW + timedelta(days=1)
    early = row("A", visibility="scheduled", publish_at=planned)
    assert released_at(early, known(20), NOW) == UPLOADED + timedelta(minutes=20)
    assert released_at(early, known(None), NOW) == UPLOADED
    assert released_at(early, known(20), planned + timedelta(days=1)) is None
    soon = row("A", visibility="scheduled", publish_at=UPLOADED + timedelta(minutes=20))
    assert released_at(soon, known(20), NOW) == UPLOADED + timedelta(minutes=20)


# --- keeping them -------------------------------------------------------------------------


def test_numbers_are_kept_for_six_hours(fake: FakeYouTube, results: Results, clock: Clock) -> None:
    rows = [row("A"), row("B")]
    first = results.sent(rows)
    assert first.numbers["A"].views == 148 and first.weeks == {"A": 262}
    assert (first.trouble, first.analytics_off) == (None, False)
    count = len(fake.requests)
    clock.now += 6 * 3600 - 1
    assert results.sent(rows) == first and len(fake.requests) == count
    clock.now += 2
    results.sent(rows)
    assert len(fake.requests) > count


def test_when_they_are_asked_for_again(
    fake: FakeYouTube, results: Results, clock: Clock, box: dict[str, Settings]
) -> None:
    def asks(rows: list[UploadRow], **how: bool) -> bool:
        before = len(asked(fake, "/v3/videos"))
        results.sent(rows, **how)
        return len(asked(fake, "/v3/videos")) > before

    assert asks([row("A")])
    assert not asks([row("A")], fresh=True)  # within a minute
    clock.now += 61
    assert asks([row("A")], fresh=True)
    assert asks([row("A"), row("B")])  # one was sent since
    settings = box["settings"]
    youtube = settings.youtube.model_copy(update={"channel_id": "UC2"})
    box["settings"] = settings.model_copy(update={"youtube": youtube})
    assert asks([row("A", channel_id="UC2")])


def test_another_channels_videos_are_never_asked_for(fake: FakeYouTube, results: Results) -> None:
    found = results.sent([row("A", channel_id="OLD")])
    assert found.numbers == {} and fake.requests == []


def test_analytics_off_still_gives_the_rest(fake: FakeYouTube, results: Results) -> None:
    fake.analytics_on = False
    found = results.sent([row("A")])
    assert found.analytics_off and found.numbers["A"].likes == 11 and found.weeks == {}
    assert found.trouble is None


def test_trouble_with_first_weeks_still_gives_the_rest(fake: FakeYouTube, results: Results) -> None:
    fake.trouble = lambda r: error(500) if "/v2/reports" in r.url.path else None
    found = results.sent([row("A")])
    assert found.numbers["A"].views == 148 and found.trouble and not found.analytics_off


def test_a_passing_failure_isnt_kept(fake: FakeYouTube, results: Results, clock: Clock) -> None:
    assert results.sent([row("A")]).weeks == {"A": 262}
    clock.now += 7 * 3600
    fake.trouble = lambda r: error(500) if "/v2/reports" in r.url.path else None
    during = results.sent([row("A")])
    assert during.trouble and during.weeks == {"A": 262}  # known before
    fake.trouble = lambda r: None
    clock.now += 61
    assert results.sent([row("A")]).trouble is None


def test_one_failing_date_among_many(fake: FakeYouTube, access: Access) -> None:
    ids = [f"V{i}" for i in range(20)]
    fake.weeks = dict.fromkeys(ids, 5)
    start = datetime(2026, 11, 1, 18, 0, tzinfo=UTC)
    released = {v: start + timedelta(days=i) for i, v in enumerate(ids)}
    fake.trouble = lambda r: error(500) if r.url.params.get("filters") == "video==V7" else None
    found, why = first_weeks(fake.client(), access, "UC1", released, date(2027, 1, 10))
    assert len(found) == 19 and why is not None


def test_turning_analytics_on_shows_soon(fake: FakeYouTube, results: Results, clock: Clock) -> None:
    fake.analytics_on = False
    assert results.sent([row("A")]).analytics_off
    fake.analytics_on = True
    clock.now += 61
    found = results.sent([row("A")])
    assert not found.analytics_off and found.weeks == {"A": 262}


def test_a_release_since_the_last_asking_is_asked_about(
    fake: FakeYouTube, box: dict[str, Settings], clock: Clock
) -> None:
    now = [NOW]
    results = Results(lambda: box["settings"], full_vault(), fake.client, clock, lambda: now[0])
    out = NOW + timedelta(minutes=10)
    fake.stats["A"] = video(status={"privacyStatus": "private", "publishAt": out.isoformat()})
    assert results.sent([row("A")]).numbers["A"].privacy == "private"
    fake.stats["A"] = video()
    now[0], clock.now = NOW + timedelta(hours=2), clock.now + 7200
    assert results.sent([row("A")]).numbers["A"].privacy == "public"


def test_a_new_day_at_youtube_is_asked_about(
    fake: FakeYouTube, box: dict[str, Settings], clock: Clock
) -> None:
    """A first week may have become ready."""
    now = [datetime(2027, 1, 11, 7, 0, tzinfo=UTC)]  # 11 PM there
    results = Results(lambda: box["settings"], full_vault(), fake.client, clock, lambda: now[0])
    results.sent([row("A")])
    count = len(fake.requests)
    now[0], clock.now = now[0] + timedelta(hours=2), clock.now + 7200
    results.sent([row("A")])
    assert len(fake.requests) > count


def test_a_short_limit_isnt_a_daily_one(fake: FakeYouTube, access: Access) -> None:
    fake.trouble = lambda r: error(403, "rateLimitExceeded") if "/v3/videos" in r.url.path else None
    with pytest.raises(YouTubeError, match="Try again in a few minutes"):
        numbers(fake.client(), access, ["A"])


def test_no_connection(fake: FakeYouTube, results: Results, clock: Clock) -> None:
    def gone(request: httpx2.Request) -> None:
        raise httpx2.ConnectError("gone")

    fake.trouble = gone
    found = results.sent([row("A")])
    assert (found.numbers, found.weeks) == ({}, {})
    assert found.trouble == "Couldn't reach YouTube. Check the internet connection."
    fake.trouble = lambda r: None  # trouble isn't kept for six hours
    assert results.sent([row("A")]).numbers["A"].views == 148
    clock.now += 7 * 3600
    fake.trouble = gone  # what was known is better than nothing
    later = results.sent([row("A")])
    assert later.numbers["A"].views == 148 and later.trouble


def test_an_old_token_is_renewed_once(fake: FakeYouTube, results: Results) -> None:
    left = [1]

    def trouble(request: httpx2.Request) -> httpx2.Response | None:
        if "/v3/videos" in request.url.path and left[0]:
            left[0] -= 1
            return error(401, "authError")
        return None

    fake.trouble = trouble
    assert results.sent([row("A")]).numbers["A"].views == 148
    assert fake.tokens_given == 2


def test_a_video_nobody_watched_has_zero_in_its_first_week(
    fake: FakeYouTube, results: Results
) -> None:
    """Analytics leaves such a video out, so its zero comes from its views so far."""
    fake.stats["B"] = video(statistics={"viewCount": "0"})
    fake.weeks = {}
    assert results.sent([row("A"), row("B")]).weeks == {"B": 0}


def test_an_answer_that_makes_no_sense(fake: FakeYouTube, results: Results) -> None:
    fake.trouble = lambda r: (
        httpx2.Response(200, text="<html>") if "/v3/videos" in r.url.path else None
    )
    assert results.sent([row("A")]).trouble


def test_nothing_secret_is_logged(
    fake: FakeYouTube, results: Results, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    results.sent([row("A")])
    assert "ACCESS-" not in caplog.text and "REFRESH" not in caplog.text
