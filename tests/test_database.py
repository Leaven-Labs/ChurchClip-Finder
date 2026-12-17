from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from churchclips.core.database import (
    alembic_config,
    make_engine,
    make_session_factory,
    upgrade_database,
)
from churchclips.core.models import CandidateRow
from churchclips.core.settings import Settings
from tests.board_fixture import add_run, make_sermon


def test_upgrade_creates_database_at_head(settings: Settings) -> None:
    upgrade_database(settings)
    assert settings.paths.database_path.is_file()

    engine = make_engine(settings)
    try:
        assert "alembic_version" in inspect(engine).get_table_names()
        with engine.connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0009"
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
    finally:
        engine.dispose()


def test_upgrade_is_idempotent(settings: Settings) -> None:
    upgrade_database(settings)
    upgrade_database(settings)


def test_alembic_cli_config_uses_app_settings(tmp_path: Path) -> None:
    """`uv run alembic ...` from the repo root reads the same settings as the app."""
    repo_ini = Path(__file__).parents[1] / "alembic.ini"
    (tmp_path / "churchclips.toml").write_text('[paths]\ndata_dir = "fresh"\n', encoding="utf-8")
    command.upgrade(Config(repo_ini), "head")
    assert (tmp_path / "fresh" / "churchclips.db").is_file()


def test_caption_fixes_get_the_range_the_clip_has_when_upgrading(settings: Settings) -> None:
    upgrade_database(settings)
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    try:
        with sessions.begin() as session:
            clips = [(i, i + 3, None, "proposed") for i in range(5)]
            found, nudged, cleared, untouched, one_end = add_run(
                session, make_sermon(session), clips
            ).candidates
            for c in (found, nudged, one_end):
                c.caption_words = ["Grace", "abounds."]
            nudged.edited_start_index, nudged.edited_end_index = 2, 6
            one_end.edited_end_index = 9
            cleared.caption_words = ["Grace"]
            session.flush()
            cleared.caption_words = None  # stored as JSON null, not as an empty cell
            ids = [c.id for c in (found, nudged, cleared, untouched, one_end)]
        command.downgrade(alembic_config(settings), "0008")
        assert "caption_range" not in {c["name"] for c in inspect(engine).get_columns("candidates")}
        upgrade_database(settings)
        with sessions() as session:
            rows = [session.get(CandidateRow, i) for i in ids]
            assert [r.caption_range for r in rows if r] == [[0, 3], [2, 6], None, None, [4, 9]]
            assert rows[0] and rows[0].caption_words == ["Grace", "abounds."]
    finally:
        engine.dispose()
