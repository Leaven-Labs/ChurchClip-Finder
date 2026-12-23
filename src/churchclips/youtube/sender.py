"""The queue of confirmed videos: one worker sends them one at a time."""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx2
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from churchclips.core.models import UploadRow
from churchclips.core.settings import Settings
from churchclips.youtube.api import YouTubeError
from churchclips.youtube.auth import Access
from churchclips.youtube.only_one import OnlyOne
from churchclips.youtube.service import (
    DIDNT_FINISH,
    SendError,
    details_of,
    mark_unfinished,
    recheck,
)
from churchclips.youtube.upload import Cancelled, Details, Unfinished, Uploaded, upload
from churchclips.youtube.vault import Vault

log = logging.getLogger(__name__)
CANT_READ = "The file can't be read."
NOT_STARTED = "It couldn't be started. Try again."
CANCELLED = "Cancelled. Nothing was put on YouTube."


def _patiently[T](do: Callable[[], T]) -> T:
    """Do it, trying again for a while when the database is busy."""
    for _ in range(9):
        try:
            return do()
        except OperationalError:
            time.sleep(0.5)
    return do()


def _note(d: Details, done: Uploaded) -> str | None:
    """What to say when YouTube did something else than it was asked."""
    if done.privacy != ("private" if d.publish_at else d.visibility):
        return f"Sent, but YouTube made it {done.privacy}. Check it in YouTube Studio."
    if d.publish_at and done.publish_at != d.publish_at:
        return "Sent, but YouTube didn't confirm the release time. Check it in YouTube Studio."
    return None


class Sender:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        settings: Callable[[], Settings],
        vault: Vault,
        http: Callable[[], httpx2.Client],
        only_one: OnlyOne | None = None,
    ) -> None:
        self._sessions, self._settings, self._vault, self._http = sessions, settings, vault, http
        self._only_one = only_one
        self._cleaned = only_one is None
        self._queue: queue.Queue[int] = queue.Queue()
        self._lock = threading.Lock()
        """Held while an upload changes from waiting to sending or cancelled."""
        self._pending: set[int] = set()
        self._current: int | None = None
        self._share = 0.0
        self._stop = self._too_late = False
        self._worker: threading.Thread | None = None

    def alone(self) -> bool:
        """Whether this is the copy of the app that may send. The first time it is, what an
        earlier run left behind is marked as such."""
        with self._lock:
            if self._only_one is not None and not self._only_one.take():
                return False
            if not self._cleaned:
                with self._sessions() as session:
                    mark_unfinished(session)
                self._cleaned = True
            return True

    def put(self, upload_id: int) -> None:
        """Send this one when its turn comes."""
        with self._lock:
            self._pending.add(upload_id)
            self._queue.put(upload_id)
            if self._worker is None:
                self._worker = threading.Thread(target=self._run, daemon=True, name="youtube")
                self._worker.start()

    def busy(self) -> bool:
        """Whether closing the app now would stop a video."""
        with self._lock:
            return bool(self._pending)

    def sent_share(self, upload_id: int) -> float:
        with self._lock:
            return self._share if self._current == upload_id else 0.0

    def can_cancel(self, upload_id: int) -> bool:
        """No longer, once the last of it is on its way: YouTube may then have it."""
        with self._lock:
            if upload_id not in self._pending:
                return False
            return not (self._current == upload_id and (self._too_late or self._stop))

    def cancel(self, upload_id: int) -> bool:
        """Stop it. False when it is too late."""
        with self._lock:
            if self._current == upload_id:
                self._stop = self._stop or not self._too_late
                return self._stop
            if upload_id not in self._pending:
                return False
            self._finish(upload_id, "cancelled", CANCELLED)  # first: it can fail
            self._pending.discard(upload_id)
            return True

    def _finish(
        self, upload_id: int, status: str, message: str | None, video_id: str | None = None
    ) -> None:
        with self._sessions() as session:
            row = session.get(UploadRow, upload_id)
            if row is not None:
                row.status, row.message, row.video_id = status, message, video_id
                row.finished_at = datetime.now(UTC)
                session.commit()

    def _keep(self, upload_id: int, status: str, message: str | None, video_id: str | None) -> None:
        """Record how it ended, even when the database is busy for a while."""
        _patiently(lambda: self._finish(upload_id, status, message, video_id))

    def _run(self) -> None:
        while True:
            upload_id = self._queue.get()
            with self._lock:
                if upload_id not in self._pending:
                    continue  # cancelled while it waited
                self._current, self._share = upload_id, 0.0
                self._stop = self._too_late = False
            try:
                self._send(upload_id)
            except Exception as exc:  # the type only: its text could hold an address
                log.error("Sending upload %s stopped: %s", upload_id, type(exc).__name__)
            finally:
                with self._lock:
                    self._pending.discard(upload_id)
                    self._current = None

    def _start(self, upload_id: int, settings: Settings) -> tuple[Path, Details, int] | None:
        """Check it once more and mark it as sending. None when it isn't to go."""
        with self._sessions() as session:
            row = session.get(UploadRow, upload_id)
            if row is None or row.status != "waiting":
                return None
            try:
                path = recheck(session, row, settings, datetime.now(UTC))
            except (SendError, OSError) as exc:
                said = str(exc) if isinstance(exc, SendError) else CANT_READ
                self._finish_in(session, row, said)
                return None
            d, size = details_of(row), row.file_size
            row.status = "sending"
            session.commit()  # before the first request, so a restart knows it had begun
            return path, d, size

    def _send(self, upload_id: int) -> None:
        settings = self._settings()
        try:
            ready = _patiently(lambda: self._start(upload_id, settings))
        except Exception as exc:  # nothing was sent; say so, or it would wait for ever
            log.error("Starting upload %s failed: %s", upload_id, type(exc).__name__)
            self._keep(upload_id, "failed", NOT_STARTED, None)
            return
        if ready is None:
            return
        path, d, size = ready
        status, message, video_id = "unfinished", DIDNT_FINISH, None
        try:
            with self._http() as http, path.open("rb") as file:
                done = upload(
                    http,
                    file,
                    size,
                    d,
                    Access(http, settings.youtube.client_id, self._vault),
                    progress=lambda sent: self._progress(sent / size),
                    cancelled=lambda: self._stop,
                    committed=self._commit,
                )
            status, message, video_id = "sent", _note(d, done), done.video_id
        except Cancelled:
            status, message = "cancelled", CANCELLED
        except Unfinished:
            pass
        except YouTubeError as exc:
            status, message = "failed", str(exc)
        except OSError:
            if not self._too_late:
                status, message = "failed", CANT_READ
        finally:
            self._keep(upload_id, status, message, video_id)

    @staticmethod
    def _finish_in(session: Session, row: UploadRow, message: str) -> None:
        row.status, row.message, row.finished_at = "failed", message, datetime.now(UTC)
        session.commit()

    def _progress(self, share: float) -> None:
        with self._lock:
            self._share = share

    def _commit(self) -> bool:
        with self._lock:
            self._too_late = not self._stop
            return self._too_late
