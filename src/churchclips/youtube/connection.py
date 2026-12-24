"""What the app owes the person whose channel it is, by YouTube's developer policies: they
agree to the privacy policy first, disconnecting ends the access at Google, and what
YouTube told the app is deleted with it."""

from __future__ import annotations

from datetime import timedelta

import httpx2
from sqlalchemy import update
from sqlalchemy.orm import Session

from churchclips.core.models import UploadRow
from churchclips.core.settings import Settings
from churchclips.youtube.api import YouTubeError, call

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


def forget_uploads(session: Session) -> None:
    """Drop what YouTube said about the videos that were sent: their IDs and channel. What
    the person typed stays, so the app still knows that a clip was sent."""
    session.execute(update(UploadRow).values(video_id=None, channel_id="", channel_title=""))
    session.commit()
