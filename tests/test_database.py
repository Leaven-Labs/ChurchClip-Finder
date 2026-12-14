from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from churchclips.core.database import make_engine, upgrade_database
from churchclips.core.settings import Settings


def test_upgrade_creates_database_at_head(settings: Settings) -> None:
    upgrade_database(settings)
    assert settings.paths.database_path.is_file()

    engine = make_engine(settings)
    try:
        assert "alembic_version" in inspect(engine).get_table_names()
        with engine.connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0004"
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
