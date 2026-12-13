"""Alembic environment. The database URL comes from ChurchClips settings."""

from __future__ import annotations

from alembic import context
from sqlalchemy import engine_from_config, pool

from churchclips.core import models  # noqa: F401  (registers tables for autogenerate)
from churchclips.core.database import Base, database_url
from churchclips.core.paths import ensure_data_dirs
from churchclips.core.settings import load_settings

config = context.config
target_metadata = Base.metadata

if not config.get_main_option("sqlalchemy.url"):
    # Run from the alembic CLI: use the same settings as the app.
    settings = load_settings()
    ensure_data_dirs(settings)
    config.set_main_option("sqlalchemy.url", database_url(settings).replace("%", "%%"))


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata, render_as_batch=True
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
