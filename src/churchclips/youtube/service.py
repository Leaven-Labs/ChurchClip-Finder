"""What may be sent to YouTube, and the record of it.

The user is in control: a video goes only after a person confirms that one video, seeing its
channel, title, visibility and release time. ``confirm_mark`` stands for exactly what they
saw. It is worked out again when they confirm, and the video itself is checked once more just
before it goes, so nothing they didn't see is ever sent.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from churchclips.core.models import CandidateRow, UploadRow
from churchclips.core.settings import Settings
from churchclips.vertical.service import made_file, made_file_is_its_own
from churchclips.youtube.upload import VISIBILITIES, Details

MAX_TITLE = 100
MAX_DESCRIPTION = 5000
SOONEST = timedelta(minutes=15)
ACTIVE = ("waiting", "sending")
CONNECT_FIRST = "Connect your YouTube channel in Settings → YouTube first."
BUSY = "Wait for the YouTube upload to finish, or cancel it."
DIDNT_FINISH = "Didn't finish. Check YouTube Studio before sending it again."
NOT_REVIEWED = "Something changed since you reviewed this. Check it again."
ANOTHER_COPY = (
    "Another copy of ChurchClips Finder is open. Use that one, or close it and try again."
)
ALREADY = "This is already being sent."
SENT_BEFORE = "You sent this before."

_one_at_a_time = threading.Lock()
"""Held while a confirmed video is added, so a double click can't add it twice."""


class SendError(ValueError):
    """Why a video can't be sent, as a sentence for the page."""


@dataclass(frozen=True)
class Item:
    """A video as it is now: which file, and what tells it from a changed one."""

    kind: str
    sermon_id: int
    candidate_id: int | None
    path: Path
    size: int
    mtime_ns: int
    fingerprint: str | None


def clip_item(session: Session, candidate_id: int, settings: Settings) -> Item:
    """The clip's share-ready file, if it may be sent. LookupError when there is no clip."""
    c = session.get(CandidateRow, candidate_id, populate_existing=True)
    if c is None:
        raise LookupError(candidate_id)
    if c.status != "approved":
        raise SendError("Approve the clip first.")
    path, changed = made_file(session, c, settings)
    if path is None:
        raise SendError("Make the clip first.")
    if changed or not made_file_is_its_own(session, c, path):
        raise SendError("This clip changed since it was made. Make it again first.")
    stat = path.stat()
    mark = str((c.made_from or {}).get("fingerprint"))
    return Item("clip", c.run.sermon_id, c.id, path, stat.st_size, stat.st_mtime_ns, mark)


def _release(form: Mapping[str, str], now: datetime, zone: tzinfo | None) -> datetime:
    """The chosen date and time, in this computer's time zone (or ``zone``), as UTC."""
    try:
        day = date.fromisoformat(form.get("date", ""))
        clock = time.fromisoformat(form.get("time", ""))
    except ValueError:
        raise SendError("Choose a date and time for the release.") from None
    chosen = datetime.combine(day, clock.replace(tzinfo=None))
    try:
        when = (chosen.replace(tzinfo=zone) if zone else chosen.astimezone()).astimezone(UTC)
        back = when.astimezone(zone).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        raise SendError("Choose a date and time for the release.") from None
    if back != chosen:
        raise SendError("That time doesn't exist that day, because the clocks change.")
    if when < now + SOONEST:
        raise SendError("Choose a time at least 15 minutes from now.")
    return when


def read_details(form: Mapping[str, str], now: datetime, zone: tzinfo | None = None) -> Details:
    """What the person typed, checked against YouTube's rules."""
    title = " ".join(form.get("title", "").split())
    description = form.get("description", "").replace("\r\n", "\n").strip()
    if not title:
        raise SendError("Give it a title.")
    if len(title) > MAX_TITLE:
        raise SendError(f"The title can be at most {MAX_TITLE} characters. It has {len(title)}.")
    if len(description) > MAX_DESCRIPTION:
        raise SendError("The description can be at most 5,000 characters.")
    if set("<>") & set(title + description):
        raise SendError("The title and description can't contain < or >. YouTube refuses them.")
    kids = form.get("kids", "")
    if kids not in ("yes", "no"):
        raise SendError("Say whether it is made for kids. YouTube requires an answer.")
    visibility = form.get("visibility", "")
    if visibility not in VISIBILITIES:
        raise SendError("Choose who can see it.")
    when = _release(form, now, zone) if visibility == "scheduled" else None
    return Details(title, description, visibility, when, kids == "yes")


def confirm_mark(item: Item, d: Details, channel_id: str) -> str:
    """A mark of everything the person was shown. Any difference makes another mark."""
    shown = [asdict(item), asdict(d), channel_id]
    text = json.dumps(shown, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def active(
    session: Session, *, sermon_id: int | None = None, candidate_id: int | None = None
) -> UploadRow | None:
    """An upload of this clip, or of anything from this sermon, that is waiting or going."""
    found = select(UploadRow).where(UploadRow.status.in_(ACTIVE))
    if sermon_id is not None:
        found = found.where(UploadRow.sermon_id == sermon_id)
    if candidate_id is not None:
        found = found.where(UploadRow.candidate_id == candidate_id)
    return session.scalars(found.limit(1)).first()


def _same(item: Item):  # type: ignore[no-untyped-def]
    return (
        select(UploadRow)
        .where(
            UploadRow.kind == item.kind,
            UploadRow.sermon_id == item.sermon_id,
            UploadRow.candidate_id.is_(None)
            if item.candidate_id is None
            else UploadRow.candidate_id == item.candidate_id,
        )
        .order_by(UploadRow.id.desc())
    )


def earlier(session: Session, item: Item) -> list[UploadRow]:
    """The times it was sent, or may have been, newest first."""
    return list(session.scalars(_same(item).where(UploadRow.status.in_(("sent", "unfinished")))))


def add(
    session: Session, item: Item, d: Details, settings: Settings, mark: str, again: bool
) -> UploadRow:
    """Record a video the person confirmed, waiting its turn. ``mark`` is the one from the
    review they confirmed; ``again`` says they know it was sent before."""
    channel = settings.youtube
    if not channel.channel_id:
        raise SendError(CONNECT_FIRST)
    if mark != confirm_mark(item, d, channel.channel_id):
        raise SendError(NOT_REVIEWED)
    with _one_at_a_time:
        if session.scalars(_same(item).where(UploadRow.status.in_(ACTIVE))).first():
            raise SendError(ALREADY)
        if earlier(session, item) and not again:
            raise SendError(SENT_BEFORE)
        row = UploadRow(
            kind=item.kind,
            sermon_id=item.sermon_id,
            candidate_id=item.candidate_id,
            channel_id=channel.channel_id,
            channel_title=channel.channel_title,
            title=d.title,
            description=d.description,
            visibility=d.visibility,
            publish_at=d.publish_at,
            made_for_kids=d.made_for_kids,
            file_name=item.path.name,
            file_size=item.size,
            file_mtime_ns=item.mtime_ns,
            fingerprint=item.fingerprint,
            status="waiting",
        )
        session.add(row)
        session.commit()
        return row


def in_utc(when: datetime | None) -> datetime | None:
    """A stored time. The database hands times back without a zone; they are UTC."""
    return when.replace(tzinfo=UTC) if when is not None and when.tzinfo is None else when


def details_of(row: UploadRow) -> Details:
    return Details(
        row.title, row.description, row.visibility, in_utc(row.publish_at), row.made_for_kids
    )


def recheck(session: Session, row: UploadRow, settings: Settings, now: datetime) -> Path:
    """The file to send, if everything the person confirmed still holds."""
    if row.channel_id != settings.youtube.channel_id:
        raise SendError("The app is connected to another channel now. Send it again.")
    when = in_utc(row.publish_at)
    if when is not None and when <= now:
        raise SendError("Its release time passed while it waited. Choose a new one.")
    if row.candidate_id is None:
        raise SendError("This clip is gone.")
    try:
        item = clip_item(session, row.candidate_id, settings)
    except LookupError:
        raise SendError("This clip is gone.") from None
    now_is = (item.path.name, item.size, item.mtime_ns, item.fingerprint)
    if now_is != (row.file_name, row.file_size, row.file_mtime_ns, row.fingerprint):
        raise SendError("The clip changed after you confirmed it. Review it again.")
    return item.path


def mark_unfinished(session: Session) -> None:
    """For the only copy of the app that may send, before it sends anything: nothing is on
    its way, so say so on what the last run left."""
    now = datetime.now(UTC)
    for row in session.scalars(select(UploadRow).where(UploadRow.status.in_(ACTIVE))):
        if row.status == "sending":
            row.status, row.message = "unfinished", DIDNT_FINISH
        else:
            row.status, row.message = "cancelled", "The app closed before this was sent."
        row.finished_at = now
    session.commit()
