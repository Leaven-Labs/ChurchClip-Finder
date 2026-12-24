"""How the videos on the channel are doing: views, likes, comments and first-week views.

This only reads, and only when a page asks. What YouTube says is kept in memory for a few
hours and never written down.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx2

from churchclips.core.models import UploadRow
from churchclips.core.settings import Settings
from churchclips.youtube.api import YouTubeError, call
from churchclips.youtube.auth import Access
from churchclips.youtube.service import in_utc
from churchclips.youtube.vault import Vault

log = logging.getLogger(__name__)

VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"
REPORTS_URL = "https://youtubeanalytics.googleapis.com/v2/reports"
PARTS = "snippet,statistics,status,contentDetails,liveStreamingDetails"
AT_ONCE = 50
SIDE_BY_SIDE = 6
"""Requests at the same time, since every release date needs its own."""
KEEP_FOR = 6 * 3600.0
NOT_BEFORE = 60.0
"""Refresh asks again only after this long, so pressing it over and over changes nothing."""
YOUTUBES_DAYS = "America/Los_Angeles"
"""YouTube Analytics counts days in this zone."""

NO_MORE = "YouTube won't give any more numbers today. Try again tomorrow."
NO_SENSE = "YouTube's answer made no sense. Try again later."
_LIMITS = {"quotaExceeded", "rateLimitExceeded", "userRateLimitExceeded", "RATE_LIMIT_EXCEEDED"}
_OFF = {"accessNotConfigured", "SERVICE_DISABLED"}


class AnalyticsOff(YouTubeError):
    """YouTube Analytics isn't turned on in the church's Google project."""


@dataclass(frozen=True)
class Numbers:
    """What YouTube says about a video. None is not known, which isn't 0."""

    video_id: str
    views: int | None
    likes: int | None
    comments: int | None
    privacy: str
    published_at: datetime | None
    publish_at: datetime | None
    """When it is set to go public, while it waits."""
    seconds: float | None
    live: bool
    """A livestream or a premiere, now or once."""


@dataclass(frozen=True)
class Sent:
    numbers: dict[str, Numbers] = field(default_factory=dict)
    weeks: dict[str, int] = field(default_factory=dict)
    trouble: str | None = None
    """Why some or all of it is missing or old, for the page."""
    analytics_off: bool = False
    as_of: datetime | None = None
    """When YouTube was asked."""


def _ask(http: httpx2.Client, access: Access, url: str, params: Mapping[str, str]) -> Any:
    for fresh in (False, True):
        try:
            answer = call(http, "GET", url, token=access.token(fresh=fresh), params=params).json()
            if not isinstance(answer, dict):
                raise ValueError
            return answer
        except YouTubeError as exc:
            if exc.status == 401 and not fresh:
                continue
            if exc.reason in _LIMITS:
                raise YouTubeError(NO_MORE, exc.status, exc.reason) from None
            raise
        except ValueError:
            raise YouTubeError(NO_SENSE) from None
    raise AssertionError("the second try returns or raises")


def _count(value: object) -> int | None:
    return int(value) if isinstance(value, str | int) and str(value).isdigit() else None


def _time(value: object) -> datetime | None:
    try:
        return in_utc(datetime.fromisoformat(str(value))) if value else None
    except ValueError:
        return None


def _seconds(value: object) -> float | None:
    """YouTube's lengths: PT1M5S, or P1DT2H for a very long one."""
    found = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", str(value or ""))
    if not found:
        return None
    days, hours, minutes, seconds = (int(n or 0) for n in found.groups())
    return float(((days * 24 + hours) * 60 + minutes) * 60 + seconds)


def _part(item: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    part = item.get(name)
    return part if isinstance(part, dict) else {}


def _numbers(item: Mapping[str, Any]) -> Numbers:
    counts, status = _part(item, "statistics"), _part(item, "status")
    return Numbers(
        video_id=str(item.get("id")),
        views=_count(counts.get("viewCount")),
        likes=_count(counts.get("likeCount")),
        comments=_count(counts.get("commentCount")),
        privacy=str(status.get("privacyStatus") or ""),
        published_at=_time(_part(item, "snippet").get("publishedAt")),
        publish_at=_time(status.get("publishAt")),
        seconds=_seconds(_part(item, "contentDetails").get("duration")),
        live="liveStreamingDetails" in item,
    )


def numbers(http: httpx2.Client, access: Access, ids: Sequence[str]) -> dict[str, Numbers]:
    """What YouTube says about these videos. One that was removed isn't in the answer."""
    found = {}
    for at in range(0, len(ids), AT_ONCE):
        some = ",".join(ids[at : at + AT_ONCE])
        answer = _ask(http, access, VIDEOS_URL, {"part": PARTS, "id": some, "maxResults": "50"})
        for item in answer.get("items") or []:
            found[str(item.get("id"))] = _numbers(item)
    return found


def week_of(released: datetime) -> tuple[date, date]:
    """The first and last of a video's first 7 days, as YouTube counts days."""
    first = released.astimezone(ZoneInfo(YOUTUBES_DAYS)).date()
    return first, first + timedelta(days=6)


def ready_on(released: datetime) -> date:
    """When its first week is known: YouTube's counts run two to three days behind."""
    return week_of(released)[0] + timedelta(days=10)


def first_weeks(
    http: httpx2.Client,
    access: Access,
    channel_id: str,
    released: Mapping[str, datetime],
    today: date,
) -> dict[str, int]:
    """Views in the first 7 days, for each video whose first week is known by ``today``."""
    by_week = defaultdict(list)
    for video_id, when in released.items():
        if ready_on(when) <= today:
            by_week[week_of(when)].append(video_id)
    asks = [
        (week, ids[at : at + AT_ONCE])
        for week, ids in by_week.items()
        for at in range(0, len(ids), AT_ONCE)
    ]

    def ask(one: tuple[tuple[date, date], list[str]]) -> dict[str, int]:
        (first, last), ids = one
        query = {
            "ids": f"channel=={channel_id}",
            "startDate": first.isoformat(),
            "endDate": last.isoformat(),
            "metrics": "views",
            "dimensions": "video",
            "filters": f"video=={','.join(ids)}",
            "sort": "-views",
            "maxResults": str(AT_ONCE),
        }
        try:
            rows = _ask(http, access, REPORTS_URL, query).get("rows") or []
        except YouTubeError as exc:
            if exc.reason in _OFF:
                raise AnalyticsOff(str(exc), exc.status, exc.reason) from None
            raise
        return {str(video_id): int(views) for video_id, views in rows}

    found: dict[str, int] = {}
    if asks:
        found = ask(asks[0])  # alone first: if it's refused, the rest would be too
        with ThreadPoolExecutor(SIDE_BY_SIDE) as pool:
            for some in pool.map(ask, asks[1:]):
                found |= some
    return found


def released_at(row: UploadRow, known: Numbers | None = None) -> datetime | None:
    """When a sent video came out, or will. None when nobody can tell.

    The app sends people to YouTube Studio to change a release, so what YouTube says counts
    for more than what was asked for here. Its published time is only believed when it is
    clearly later than the upload, in case it is the upload's time."""
    sent, planned = in_utc(row.finished_at), in_utc(row.publish_at)
    if known is not None:
        if known.publish_at is not None:
            return known.publish_at
        published = known.published_at
        if known.privacy != "public":
            return None
        if published and sent and published > sent + timedelta(hours=1):
            return published
    if row.visibility == "scheduled":
        return planned
    return sent if row.visibility == "public" else None


def _now() -> datetime:
    return datetime.now(UTC)


class Results:
    """The numbers of the videos sent from this app, asked for only when a page wants them."""

    def __init__(
        self,
        settings: Callable[[], Settings],
        vault: Vault,
        http: Callable[[], httpx2.Client],
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = _now,
    ) -> None:
        self._settings, self._vault, self._http = settings, vault, http
        self._clock, self._now = clock, now
        self._lock = threading.Lock()
        self._channel = ""
        self._ids: frozenset[str] = frozenset()
        self._asked = 0.0
        self._kept: Sent | None = None

    def sent(self, rows: Sequence[UploadRow], *, fresh: bool = False) -> Sent:
        """The numbers of these uploads. Two pages at once ask YouTube once."""
        youtube = self._settings().youtube
        ours = {
            row.video_id: row
            for row in rows
            if row.video_id and row.channel_id == youtube.channel_id
        }
        if not ours:
            return Sent()
        with self._lock:
            if self._channel != youtube.channel_id:
                self._channel, self._kept = youtube.channel_id, None
            age = self._clock() - self._asked
            known = self._kept is not None and self._ids >= ours.keys()
            if known and self._kept and age < (NOT_BEFORE if fresh else KEEP_FOR):
                return self._kept
            found = self._ask_all(youtube.client_id, youtube.channel_id, ours)
            found = replace(found, as_of=self._now())
            if found.numbers:
                self._kept, self._ids, self._asked = found, frozenset(ours), self._clock()
            elif self._kept is not None and found.trouble:
                return replace(self._kept, trouble=found.trouble)
            return found

    def _ask_all(self, client_id: str, channel_id: str, ours: Mapping[str, UploadRow]) -> Sent:
        found: dict[str, Numbers] = {}
        weeks: dict[str, int] = {}
        try:
            with self._http() as http:
                access = Access(http, client_id, self._vault)
                found = numbers(http, access, list(ours))
                released = {
                    i: when
                    for i, n in found.items()
                    if n.privacy == "public" and i in ours and (when := released_at(ours[i], n))
                }
                today = self._now().astimezone(ZoneInfo(YOUTUBES_DAYS)).date()
                weeks = first_weeks(http, access, channel_id, released, today)
                for i, when in released.items():
                    if i not in weeks and ready_on(when) <= today and found[i].views == 0:
                        weeks[i] = 0  # YouTube leaves out a video nobody watched
        except AnalyticsOff:
            return Sent(found, weeks, analytics_off=True)
        except YouTubeError as exc:
            return Sent(found, weeks, str(exc))
        except Exception as exc:  # an answer in a shape nobody expected
            log.error("Reading YouTube's numbers failed: %s", type(exc).__name__)
            return Sent(found, weeks, NO_SENSE)
        return Sent(found, weeks)
