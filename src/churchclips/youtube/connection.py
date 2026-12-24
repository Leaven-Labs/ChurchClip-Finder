"""What the app owes the person whose channel it is, by YouTube's developer policies: they
agree to the privacy policy first, disconnecting ends the access at Google, and what
YouTube told the app is deleted with it."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import httpx2
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from churchclips.core.models import UploadRow
from churchclips.core.settings import Settings
from churchclips.youtube.api import YouTubeError, call
from churchclips.youtube.auth import Access
from churchclips.youtube.results import numbers

TERMS = "2026-12-24"
"""The date of the privacy policy and terms (privacy.html). A new date asks everyone again."""
NOT_AGREED = "Read and agree to the privacy policy in Settings → YouTube first."
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
CHECK_AFTER = timedelta(days=7)
KEEP_WITHOUT_ACCESS = timedelta(days=30)
"""How long after the sign-in last worked YouTube's data may stay."""


def has_agreed(settings: Settings) -> bool:
    return settings.youtube.agreed == TERMS


def end_access(http: httpx2.Client, refresh_token: str) -> None:
    """Tell Google the app may no longer use the channel. One that had already ended is fine."""
    try:
        call(http, "POST", REVOKE_URL, data={"token": refresh_token})
    except YouTubeError as exc:
        if exc.reason != "invalid_token":
            raise


def refresh_uploads(
    session: Session, http: httpx2.Client, access: Access, channel_id: str, today: date
) -> None:
    """Ask YouTube again about the videos that were sent, and drop the IDs of those it no
    longer has. An earlier channel's can't be asked about, so they go after 30 days. A video
    sent in the last week is left alone: YouTube may not list it yet."""

    def older(than: timedelta) -> datetime:
        return datetime.combine(today - than, time(), UTC)

    sent = select(UploadRow.id, UploadRow.video_id).where(UploadRow.video_id.is_not(None))
    ours = session.execute(
        sent.where(UploadRow.channel_id == channel_id, UploadRow.finished_at < older(CHECK_AFTER))
    ).all()
    earlier = session.execute(
        sent.where(
            UploadRow.channel_id != channel_id,
            UploadRow.finished_at < older(KEEP_WITHOUT_ACCESS),
        )
    ).all()
    there = numbers(http, access, [str(row.video_id) for row in ours])
    gone = [row.id for row in ours if row.video_id not in there]
    session.execute(update(UploadRow).where(UploadRow.id.in_(gone)).values(video_id=None))
    session.execute(
        update(UploadRow)
        .where(UploadRow.id.in_([row.id for row in earlier]))
        .values(video_id=None, channel_id="", channel_title="")
    )
    session.commit()


def forget_uploads(session: Session) -> None:
    """Drop what YouTube said about the videos that were sent: their IDs and channel. What
    the person typed stays, so the app still knows that a clip was sent."""
    session.execute(update(UploadRow).values(video_id=None, channel_id="", channel_title=""))
    session.commit()
