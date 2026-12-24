"""How the videos sent from this app are doing on YouTube.

The page draws at once from what the app knows, then asks for YouTube's numbers.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select

from churchclips.core.models import UploadRow
from churchclips.web.app import templates
from churchclips.web.routes.common import session_for, settings_of
from churchclips.web.routes.youtube import ELSEWHERE, HERE, is_here
from churchclips.youtube.connection import has_agreed
from churchclips.youtube.results import YOUTUBES_DAYS, Numbers, Sent, ready_on, released_at
from churchclips.youtube.service import in_utc

router = APIRouter()
MOST = 200
"""The newest videos the page lists."""


def said_day(day: date) -> str:
    return f"{day:%b} {day.day}"


def said_short(when: datetime | None) -> str:
    """Tue, Dec 22, 7:00 AM, in this computer's zone, with the year if it isn't this one."""
    when = in_utc(when)
    if when is None:
        return ""
    t = when.astimezone()
    year = "" if t.year == datetime.now().year else f" {t.year},"
    clock = f"{t.hour % 12 or 12}:{t:%M} {'AM' if t.hour < 12 else 'PM'}"
    return f"{t:%a}, {said_day(t)},{year} {clock}"


@dataclass(frozen=True)
class Line:
    """One video as the page shows it."""

    row: UploadRow
    when: str
    badge: str = ""
    """Said in place of numbers, or beside them (Private, Unlisted)."""
    known: Numbers | None = None
    week: int | None = None
    ready: str = ""
    """When the first week will be known."""


def _line(row: UploadRow, sent: Sent | None, channel_id: str, now: datetime) -> Line:
    known = sent.numbers.get(row.video_id or "") if sent else None
    out = released_at(row, known, now)
    when = said_short(out or row.finished_at)
    if channel_id and row.channel_id != channel_id:
        return Line(row, when, f"Sent to {row.channel_title}")
    if known is None and sent is not None and channel_id and sent.trouble is None:
        return Line(row, said_short(row.finished_at), "Not on YouTube any more")
    waiting = known is None or known.privacy != "public"
    if waiting and out is not None and out > now:
        return Line(row, f"Goes public {when}", "Scheduled")
    if known is None or (waiting and out is not None):  # due out since YouTube was asked
        return Line(row, when)
    badge = {"private": "Private", "unlisted": "Unlisted"}.get(known.privacy, "")
    week = sent.weeks.get(known.video_id) if sent else None
    ready = ""
    if week is None and out is not None and known.privacy == "public":
        due = ready_on(out)
        ready = said_day(due) if due > now.astimezone(ZoneInfo(YOUTUBES_DAYS)).date() else ""
    return Line(row, when, badge, known, week, ready)


def _rows(request: Request) -> Sequence[UploadRow]:
    """The videos that were sent, the latest release first."""
    released = func.coalesce(UploadRow.publish_at, UploadRow.finished_at)
    query = select(UploadRow).where(UploadRow.status == "sent", UploadRow.video_id.is_not(None))
    with session_for(request) as session:
        rows = session.scalars(query.order_by(released.desc(), UploadRow.id.desc()).limit(MOST))
        found = list(rows)
        session.expunge_all()
        return found


def _show(
    request: Request, page: str, rows: Sequence[UploadRow], sent: Sent | None
) -> HTMLResponse:
    youtube = settings_of(request).youtube
    now = datetime.now(UTC)
    return templates.TemplateResponse(
        request,
        page,
        {
            "youtube": youtube,
            "agreed": has_agreed(settings_of(request)),
            "elsewhere": "" if is_here(request) else ELSEWHERE,
            "lines": [_line(row, sent, youtube.channel_id, now) for row in rows],
            "sent": sent,
            "as_of": said_short(sent.as_of) if sent else "",
            "most": MOST,
        },
    )


@router.get("/youtube/results", response_class=HTMLResponse)
def results_page(request: Request) -> HTMLResponse:
    """Only on the app's own computer: YouTube lets nobody but the channel's owner, and the
    people they choose, see a channel's own numbers, and the app has no sign-in."""
    rows = _rows(request) if is_here(request) else []
    return _show(request, "youtube_results.html", rows, None)


@router.get("/youtube/results/numbers", response_class=HTMLResponse, dependencies=HERE)
def results_numbers(request: Request, fresh: bool = False) -> HTMLResponse:
    rows = _rows(request)
    agreed = has_agreed(settings_of(request))
    sent = request.app.state.results.sent(rows, fresh=fresh) if agreed else None
    return _show(request, "partials/results_numbers.html", rows, sent)
