"""A sermon with an approved clip whose share-ready file is made, and a stand-in YouTube."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from churchclips.core.database import make_engine, make_session_factory
from churchclips.core.models import CandidateRow, UploadRow
from churchclips.core.settings import Settings, YouTubeSettings
from churchclips.export.render import export_dir
from churchclips.review import service as review
from churchclips.vertical.render import fingerprint
from churchclips.vertical.service import vertical_clip
from churchclips.web.app import create_app
from churchclips.web.routes.common import sentences_of_run
from churchclips.youtube.connection import TERMS
from churchclips.youtube.vault import CLIENT_SECRET, REFRESH_TOKEN, MemoryVault
from tests.fakes.youtube import FakeYouTube
from tests.test_web import candidate_id, seed

CLIP = b"a finished clip" * 100


def connected(settings: Settings) -> Settings:
    youtube = YouTubeSettings(
        client_id="1.apps.googleusercontent.com",
        channel_id="UC1",
        channel_title="Our Church",
        agreed=TERMS,
    )
    return settings.model_copy(update={"youtube": youtube})


def full_vault() -> MemoryVault:
    vault = MemoryVault()
    vault.set(CLIENT_SECRET, "GOCSPX-SECRET")
    vault.set(REFRESH_TOKEN, "REFRESH-SECRET")
    return vault


@contextmanager
def database(settings: Settings) -> Iterator[Session]:
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            yield session
    finally:
        engine.dispose()


def make_file(
    session: Session, c: CandidateRow, settings: Settings, name: str, data: bytes = CLIP
) -> Path:
    """What pressing Make it leaves behind."""
    path = export_dir(settings.paths.data_dir, c.run.sermon) / "vertical" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    stat = path.stat()
    c.made_from = {
        "file": name,
        "fingerprint": fingerprint(vertical_clip(session, c, settings), settings.vertical),
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
    }
    session.commit()
    return path


@dataclass
class Ready:
    settings: Settings
    sermon_id: int
    clip_id: int
    path: Path
    fake: FakeYouTube
    vault: MemoryVault

    def web(self, **kwargs) -> TestClient:  # type: ignore[no-untyped-def]
        app = create_app(self.settings, vault=self.vault, youtube_http=self.fake.client)
        kwargs.setdefault("client", ("127.0.0.1", 50000))
        return TestClient(app, base_url="http://127.0.0.1", **kwargs)

    def row(self, upload_id: int) -> UploadRow:
        with database(self.settings) as session:
            found = session.get(UploadRow, upload_id)
            assert found is not None
            session.expunge(found)
            return found


def ready(settings: Settings, tmp_path: Path) -> Ready:
    from tests.test_vertical import words_for_seeded

    settings = connected(settings)
    sermon_id, _ = seed(settings, tmp_path)
    words_for_seeded(settings)
    clip_id = candidate_id(settings, 4, 9)
    with database(settings) as session:
        c = session.get(CandidateRow, clip_id)
        assert c is not None
        sentences = sentences_of_run(session, c.run)
        review.decide(session, clip_id, "approve", sentences=sentences, clips=settings.clips)
        c = session.get(CandidateRow, clip_id)
        assert c is not None
        path = make_file(session, c, settings, "01-the-lighthouse-keeper.mp4")
    return Ready(settings, sermon_id, clip_id, path, FakeYouTube(), full_vault())
