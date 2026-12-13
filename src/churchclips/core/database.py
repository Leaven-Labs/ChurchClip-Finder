"""SQLite through SQLAlchemy; schema changes through Alembic.

Media stays on disk: tables store paths and hashes, never video or audio.
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, MetaData, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from churchclips.core.paths import ensure_data_dirs
from churchclips.core.settings import Settings

MIGRATIONS_DIR = Path(__file__).parent / "migrations"

# Stable constraint names so Alembic batch migrations work on SQLite.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def database_url(settings: Settings) -> str:
    return f"sqlite:///{settings.paths.database_path.as_posix()}"


def make_engine(settings: Settings) -> Engine:
    ensure_data_dirs(settings)
    engine = create_engine(database_url(settings))

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _record):  # type: ignore[no-untyped-def]
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)


def alembic_config(settings: Settings) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    # ConfigParser treats % as interpolation; escape it in paths.
    config.set_main_option("sqlalchemy.url", database_url(settings).replace("%", "%%"))
    return config


def upgrade_database(settings: Settings, revision: str = "head") -> None:
    """Create or migrate the database to the given revision."""
    ensure_data_dirs(settings)
    command.upgrade(alembic_config(settings), revision)
