"""The YouTube results page, against a stand-in YouTube."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from html import unescape
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient

from churchclips.core.models import UploadRow
from churchclips.core.settings import Settings, YouTubeSettings
from tests.youtube_fixture import Ready, database, ready

NOW = datetime.now(UTC)
LONG_AGO = NOW - timedelta(days=30)


def stats(privacy: str = "public", **counts: str) -> dict[str, object]:
    counts = counts or {"viewCount": "318", "likeCount": "24", "commentCount": "5"}
    return {"statistics": counts, "status": {"privacyStatus": privacy}, "contentDetails": {}}


@pytest.fixture
def clip(settings: Settings, tmp_path: Path) -> Ready:
    return ready(settings, tmp_path)


def add(clip: Ready, video_id: str | None, title: str, **changes: object) -> None:
    values = {
        "kind": "clip", "sermon_id": clip.sermon_id, "candidate_id": clip.clip_id,
        "channel_id": "UC1", "channel_title": "Our Church", "title": title, "description": "",
        "visibility": "public", "made_for_kids": False, "file_name": "a.mp4", "file_size": 1,
        "file_mtime_ns": 1, "status": "sent", "video_id": video_id, "finished_at": LONG_AGO,
    }  # fmt: skip
    with database(clip.settings) as session:
        session.add(UploadRow(**(values | changes)))
        session.commit()


def numbers(web: TestClient, query: str = "") -> str:
    answer = web.get(f"/youtube/results/numbers{query}")
    assert answer.status_code == 200
    return answer.text


def line(page: str, title: str) -> str:
    """What one video's row says."""
    for found in re.findall(r"<tr>.*?</tr>", page, re.S):
        words = " ".join(unescape(re.sub(r"<[^>]+>", " ", found)).split()).replace("\u2013", "-")
        if words.startswith(title):
            return words
    raise AssertionError(f"{title} isn't on the page: {page}")


def test_the_page_draws_without_asking_youtube(clip: Ready) -> None:
    add(clip, "A", "Grace")
    add(clip, "B", "Newer", finished_at=NOW - timedelta(days=20))
    add(clip, None, "Never went", status="failed")
    page = clip.web().get("/youtube/results").text
    assert clip.fake.requests == []
    assert 'hx-get="/youtube/results/numbers"' in page and 'hx-trigger="load"' in page
    assert page.index("Newer") < page.index("Grace") and "Never went" not in page
    assert 'href="/youtube/results"' in page


def test_what_each_video_did(clip: Ready) -> None:
    clip.fake.stats = {"A": stats(), "S": stats(viewCount="121")}
    clip.fake.weeks = {"A": 262}
    add(clip, "A", "Grace")
    add(clip, "S", "Whole", kind="sermon")
    page = numbers(clip.web())
    assert "262 318 24 5" in line(page, "Grace") and "Clip ·" in line(page, "Grace")
    assert "- 121 - -" in line(page, "Whole") and "Full sermon ·" in line(page, "Whole")
    assert 'href="https://youtu.be/A"' in page


def test_a_video_in_its_first_week(clip: Ready) -> None:
    clip.fake.stats = {"A": stats()}
    add(clip, "A", "Grace", finished_at=NOW - timedelta(days=2))
    assert re.search(r"- ready [A-Z][a-z]{2} \d+ 318", line(numbers(clip.web()), "Grace"))


def test_a_scheduled_video(clip: Ready) -> None:
    when = NOW + timedelta(days=3)
    waiting = stats("private")
    waiting["status"] = {"privacyStatus": "private", "publishAt": when.isoformat()}
    clip.fake.stats = {"A": waiting, "B": stats()}
    clip.fake.weeks = {"B": 200}
    add(clip, "A", "Waiting", visibility="scheduled", publish_at=when)
    out = NOW - timedelta(days=15)
    add(clip, "B", "Out now", visibility="scheduled", publish_at=out)
    page = numbers(clip.web())
    waits = line(page, "Waiting")
    assert "Goes public" in waits and "Scheduled" in waits and "318" not in waits
    assert "200 318" in line(page, "Out now")


def test_a_release_changed_in_youtube_studio(clip: Ready) -> None:
    """The app tells people to change a release there, so YouTube's word counts."""
    planned, actual = NOW - timedelta(days=25), NOW - timedelta(days=2)
    moved = stats() | {"snippet": {"publishedAt": actual.isoformat()}}
    clip.fake.stats = {"A": moved, "P": moved}
    clip.fake.weeks = {"A": 1, "P": 1}
    add(clip, "A", "Moved", visibility="scheduled", publish_at=planned)
    add(clip, "P", "Opened", visibility="private")
    page = numbers(clip.web())
    assert "ready" in line(page, "Moved") and "ready" in line(page, "Opened")


def test_videos_that_arent_public(clip: Ready) -> None:
    clip.fake.stats = {"P": stats("private"), "U": stats("unlisted")}
    add(clip, "P", "Hidden", visibility="private")
    add(clip, "U", "Linked", visibility="unlisted")
    page = numbers(clip.web())
    assert "Private" in line(page, "Hidden") and "Unlisted" in line(page, "Linked")


def test_a_video_that_is_gone_and_one_on_another_channel(clip: Ready) -> None:
    clip.fake.stats = {"A": stats(), "OLD": stats()}
    add(clip, "A", "Grace")
    add(clip, "GONE", "Removed")
    add(clip, "OLD", "Elsewhere", channel_id="UC9", channel_title="Youth & Co")
    page = numbers(clip.web())
    assert "Not on YouTube any more" in line(page, "Removed")
    other = line(page, "Elsewhere")
    assert "Sent to Youth & Co" in other and "318" not in other


def test_scheduled_videos_deleted_or_on_another_channel(clip: Ready) -> None:
    when = NOW + timedelta(days=3)
    add(clip, "GONE", "Removed", visibility="scheduled", publish_at=when)
    add(clip, "X", "Elsewhere", visibility="scheduled", publish_at=when, channel_id="UC9")
    web = clip.web()
    assert "Goes public" in line(web.get("/youtube/results").text, "Removed")
    page = numbers(web)
    assert "Not on YouTube any more" in line(page, "Removed")
    assert "Goes public" not in line(page, "Removed")
    assert "Sent to Our Church" in line(page, "Elsewhere")


def test_a_release_that_passed_while_youtube_cant_be_reached(clip: Ready) -> None:
    from churchclips.web.routes.youtube_results import _line
    from churchclips.youtube.results import Numbers, Sent

    out = NOW - timedelta(hours=1)
    row = UploadRow(
        video_id="A", visibility="scheduled", publish_at=out, finished_at=LONG_AGO,
        channel_id="UC1", channel_title="Our Church",
    )  # fmt: skip
    old = Numbers("A", 0, 0, 0, "private", None, out, 60, False)
    found = _line(row, Sent({"A": old}, trouble="No connection"), "UC1", NOW)
    assert (found.badge, found.known) == ("", None)


def test_a_sign_in_that_ended(clip: Ready) -> None:
    clip.fake.trouble = lambda r: (
        httpx2.Response(400, json={"error": "invalid_grant"}) if "token" in str(r.url) else None
    )
    add(clip, "A", "Grace")
    page = numbers(clip.web())
    assert "sign-in has ended" in page and "Grace" in page


def test_analytics_that_is_off(clip: Ready) -> None:
    clip.fake.stats, clip.fake.analytics_on = {"A": stats()}, False
    add(clip, "A", "Grace")
    page = numbers(clip.web())
    assert "- 318 24 5" in line(page, "Grace")
    assert "Turn on YouTube Analytics to see first-week views" in page
    assert 'href="/settings/youtube"' in page


def test_no_connection(clip: Ready) -> None:
    def gone(request: httpx2.Request) -> None:
        raise httpx2.ConnectError("gone")

    clip.fake.trouble = gone
    add(clip, "A", "Grace")
    page = numbers(clip.web())
    assert "Couldn&#39;t reach YouTube" in page
    assert "any more" not in line(page, "Grace")


def test_nothing_sent_and_no_channel(clip: Ready) -> None:
    web = clip.web()
    assert "Nothing to show yet" in web.get("/youtube/results").text
    clip.settings = clip.settings.model_copy(update={"youtube": YouTubeSettings()})
    add(clip, "A", "Grace")
    web = clip.web()
    page = web.get("/youtube/results").text
    assert "Connect your channel" in page and "Grace" in page
    assert "/youtube/results/numbers" not in page
    assert "Grace" in numbers(web) and clip.fake.requests == []
    assert 'href="/youtube/results"' not in web.get("/sermons").text


def test_refresh_asks_again_but_not_over_and_over(clip: Ready) -> None:
    clip.fake.stats = {"A": stats()}
    add(clip, "A", "Grace")
    web = clip.web()
    assert "?fresh=1" in web.get("/youtube/results").text
    numbers(web)
    count = len(clip.fake.requests)
    numbers(web, "?fresh=1")
    assert len(clip.fake.requests) == count


def test_an_odd_title_is_shown_safely(clip: Ready) -> None:
    clip.fake.stats = {"A": stats()}
    add(clip, "A", 'Grace & "truth" 🙏 <b>')
    page = numbers(clip.web())
    assert "<b>" + "</" not in page and "&lt;b&gt;" in page
    assert line(page, 'Grace & "truth" 🙏')


def test_youtubes_logo_is_beside_its_numbers(clip: Ready) -> None:
    add(clip, "A", "Grace")
    clip.fake.stats = {"A": stats()}
    assert numbers(clip.web()).count('class="ytlogo" href="https://www.youtube.com"') == 1
