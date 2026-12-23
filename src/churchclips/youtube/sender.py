"""The queue of confirmed videos: one worker sends them one at a time."""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

import httpx2
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from churchclips.core.models import UploadRow
from churchclips.core.settings import Settings
from churchclips.youtube.api import YouTubeError
from churchclips.youtube.auth import Access
from churchclips.youtube.service import DIDNT_FINISH, SendError, details_of, recheck
from churchclips.youtube.upload import Cancelled, Details, Unfinished, Uploaded, upload
from churchclips.youtube.vault import Vault

log = logging.getLogger(__name__)
CANT_READ = "The file can't be read."
CANCELLED = "Cancelled. Nothing was put on YouTube."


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
    ) -> None:
        self._sessions, self._settings, self._vault, self._http = sessions, settings, vault, http
        self._queue: queue.Queue[int] = queue.Queue()
        self._lock = threading.Lock()
        """Held while an upload changes from waiting to sending or cancelled."""
        self._pending: set[int] = set()
        self._current: int | None = None
        self._share = 0.0
        self._stop = self._too_late = False
        self._worker: threading.Thread | None = None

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
            self._pending.discard(upload_id)
            self._finish(upload_id, "cancelled", CANCELLED)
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
        """Record how a sent video ended, even when the database is busy for a while."""
        for left in range(9, -1, -1):
            try:
                return self._finish(upload_id, status, message, video_id)
            except OperationalError:
                if not left:
                    raise
                time.sleep(0.5)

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

    def _send(self, upload_id: int) -> None:
        settings = self._settings()
        with self._sessions() as session:
            row = session.get(UploadRow, upload_id)
            if row is None or row.status != "waiting":
                return
            try:
                path = recheck(session, row, settings, datetime.now(UTC))
            except (SendError, OSError) as exc:
                said = str(exc) if isinstance(exc, SendError) else CANT_READ
                self._finish_in(session, row, said)
                return
            d, size = details_of(row), row.file_size
            row.status = "sending"
            session.commit()  # before the first request, so a restart knows it had begun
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

    def _commit(self) -> None:
        with self._lock:
            self._too_late = True
