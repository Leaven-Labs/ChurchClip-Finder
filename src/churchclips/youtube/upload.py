"""Sending one video to YouTube in pieces, carrying on from what arrived after trouble.

A video is started once. After a piece has gone, the only way on is to ask YouTube about
that same upload, so trouble never makes a second copy. The address the pieces go to works
like a key: it stays in this module, and no error carries it.
"""

from __future__ import annotations

import contextlib
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import urlsplit

import httpx2

from churchclips.youtube.api import YouTubeError, call, refusal
from churchclips.youtube.auth import Access

UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
THUMBNAIL_URL = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
THUMBNAIL_WAIT = 5.0
THUMBNAIL_TRIES = 4
PIECE = 8 * 1024 * 1024
"""YouTube wants a multiple of 256 KiB."""
GIVE_UP = 600.0
"""Seconds without progress before giving up."""
LONGEST_WAIT = 60.0
LONGEST_TRY = 60.0
VISIBILITIES = ("private", "unlisted", "public", "scheduled")


@dataclass(frozen=True)
class Details:
    title: str
    description: str
    visibility: str
    """private, unlisted, public or scheduled."""
    publish_at: datetime | None
    """When a scheduled video goes public."""
    made_for_kids: bool


@dataclass(frozen=True)
class Uploaded:
    video_id: str
    privacy: str
    publish_at: datetime | None


class Cancelled(Exception):
    """The person stopped it before YouTube had the whole video."""


class Unfinished(Exception):
    """The whole video was sent, but YouTube never said whether it has it."""


def metadata(d: Details) -> dict[str, Any]:
    """What YouTube is told. Left out, the visibility would be public, so it is always said."""
    if d.visibility not in VISIBILITIES or (d.visibility == "scheduled") != bool(d.publish_at):
        raise ValueError("A video needs a visibility, and only a scheduled one a release time.")
    status: dict[str, Any] = {
        "privacyStatus": "private" if d.publish_at else d.visibility,
        "selfDeclaredMadeForKids": d.made_for_kids,
    }
    if d.publish_at:
        status["publishAt"] = d.publish_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"snippet": {"title": d.title, "description": d.description}, "status": status}


def _passing(exc: YouTubeError) -> bool:
    """Trouble that may pass by waiting: no connection, or Google's own servers."""
    return exc.status == 0 or exc.status >= 500


class _Patience:
    """How long to wait between tries, and when to stop trying. One try and its wait count
    as a minute at most: a much longer gap is the computer sleeping, not YouTube failing."""

    def __init__(
        self,
        sleep: Callable[[float], None],
        clock: Callable[[], float],
        stop: Callable[[], bool],
    ) -> None:
        self._sleep, self._clock, self._stop = sleep, clock, stop
        self.progressed()

    def progressed(self) -> None:
        self._tried, self._last, self._next = 0.0, self._clock(), 1.0

    def wait(self) -> bool:
        """Wait before the next try. False when it has gone on too long, or was stopped."""
        now = self._clock()
        self._tried += min(now - self._last, LONGEST_TRY)
        self._last = now
        if self._tried >= GIVE_UP:
            return False
        left, self._next = self._next, min(self._next * 2, LONGEST_WAIT)
        while left > 0:
            if self._stop():
                return False
            self._sleep(min(left, 1.0))
            left -= 1.0
        return True


def _begin(
    http: httpx2.Client,
    size: int,
    d: Details,
    access: Access,
    patience: _Patience,
    cancelled: Callable[[], bool],
) -> str:
    """The address to send the pieces to. Safe to try again: no video exists yet."""
    renewed = False
    while True:
        if cancelled():
            raise Cancelled
        try:
            response = call(
                http,
                "POST",
                UPLOAD_URL,
                token=access.token(),
                params={"uploadType": "resumable", "part": "snippet,status"},
                json=metadata(d),
                headers={
                    "X-Upload-Content-Length": str(size),
                    "X-Upload-Content-Type": "video/*",
                },
            )
            break
        except YouTubeError as exc:
            if exc.status == 401 and not renewed:
                with contextlib.suppress(YouTubeError):  # said by the next try, if it lasts
                    access.token(fresh=True)
                renewed = True
            elif not _passing(exc) or not (patience.wait() or cancelled()):
                raise
    address = response.headers.get("Location", "")
    parts = urlsplit(address)
    host = parts.hostname or ""
    if parts.scheme != "https" or not (
        host == "googleapis.com" or host.endswith(".googleapis.com")
    ):
        raise YouTubeError("YouTube's answer made no sense. Try again later.")
    return address


def _arrived(response: httpx2.Response) -> int:
    """How many bytes YouTube says it has."""
    found = re.fullmatch(r"bytes=0-(\d+)", response.headers.get("Range", ""))
    return int(found.group(1)) + 1 if found else 0


def _finished(response: httpx2.Response, d: Details) -> Uploaded:
    try:
        video = response.json()
        status = video.get("status") or {}
        when = status.get("publishAt")
        return Uploaded(
            video["id"],
            str(status.get("privacyStatus") or metadata(d)["status"]["privacyStatus"]),
            datetime.fromisoformat(when) if when else None,
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Unfinished from None


def set_thumbnail(
    http: httpx2.Client,
    access: Access,
    video_id: str,
    path: Path,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Give a video its picture. Safe to try again: the same picture is set twice at worst."""
    data = path.read_bytes()
    kind = "image/png" if path.suffix == ".png" else "image/jpeg"
    left, renewed, renew = THUMBNAIL_TRIES, False, False
    while True:
        try:
            token = access.token(fresh=renew)
            renew = False
            call(
                http,
                "POST",
                THUMBNAIL_URL,
                token=token,
                params={"videoId": video_id, "uploadType": "media"},
                content=data,
                headers={"Content-Type": kind},
            )
            return
        except YouTubeError as exc:
            if exc.status == 401 and not renewed:
                renewed = renew = True  # not one of the tries: nothing was wrong with it
                continue
            left -= 1
            if not left or not _passing(exc):
                raise
            sleep(THUMBNAIL_WAIT)


def upload(
    http: httpx2.Client,
    file: BinaryIO,
    size: int,
    d: Details,
    access: Access,
    *,
    progress: Callable[[int], None],
    cancelled: Callable[[], bool],
    committed: Callable[[], bool] = lambda: True,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Uploaded:
    """Send the video. ``progress`` is told how many bytes YouTube has; ``committed`` is
    called when the last piece is about to go, after which it can't be cancelled, and says
    whether to go on. Raises ``Cancelled``,
    ``Unfinished``, or ``YouTubeError`` when no video was made."""
    all_sent = False  # from then on YouTube may have the video, so cancelling is too late
    unsure = False  # whether YouTube may have the whole video now, without our knowing

    def stop() -> bool:
        return not all_sent and cancelled()

    patience = _Patience(sleep, clock, stop)
    address = _begin(http, size, d, access, patience, cancelled)
    patience.progressed()
    sent = best = 0
    asking = renewed = False
    trouble: YouTubeError

    while True:
        if stop():
            with contextlib.suppress(YouTubeError):  # a kindness; unused uploads expire anyway
                call(http, "DELETE", address, token=access.token())
            raise Cancelled
        try:
            token = access.token()
            if asking:
                headers, piece = {"Content-Range": f"bytes */{size}"}, b""
            else:
                file.seek(sent)
                piece = file.read(min(PIECE, size - sent))
                if len(piece) < min(PIECE, size - sent):
                    raise YouTubeError("The video file changed while it was being sent.", 400)
                end = sent + len(piece)
                headers = {"Content-Range": f"bytes {sent}-{end - 1}/{size}"}
                if end == size and not all_sent:
                    if not committed():
                        continue  # cancelled just in time
                    all_sent = True
                unsure = end == size
            headers["Authorization"] = f"Bearer {token}"
            try:
                response = http.request("PUT", address, headers=headers, content=piece)
            except httpx2.HTTPError:
                raise YouTubeError(
                    "Couldn't reach YouTube. Check the internet connection."
                ) from None
            if response.status_code in (200, 201):
                progress(size)
                return _finished(response, d)
            if response.status_code != 308:
                if piece and response.status_code < 500:
                    unsure = False  # it said no to the last piece itself
                raise refusal(response)
            sent = min(_arrived(response), size)
            unsure = sent == size
            asked = asking
            asking = sent == size  # it has everything, but hasn't said it is done
            if sent > best:
                best, renewed = sent, False
                patience.progressed()
                progress(sent)
            elif not asked:  # it took nothing from that piece
                asking = True
            if not asking:
                continue
            trouble = YouTubeError("YouTube stopped taking the video. Try again later.")
        except YouTubeError as exc:
            asking = True
            if exc.status == 401 and not renewed:
                renewed = True
                try:
                    access.token(fresh=True)
                    continue
                except YouTubeError as other:
                    exc, renewed = other, not _passing(other)
            if exc.status in (404, 410):  # YouTube has forgotten this upload
                exc = YouTubeError("YouTube stopped the upload. Try again.", exc.status)
            if not _passing(exc):
                signed_out = exc.status == 401 or exc.reason == "invalid_grant"
                if unsure or (all_sent and (signed_out or exc.status in (404, 410))):
                    raise Unfinished from None
                raise exc from None
            trouble = exc
        if not patience.wait() and not stop():
            if all_sent:
                raise Unfinished
            raise trouble
