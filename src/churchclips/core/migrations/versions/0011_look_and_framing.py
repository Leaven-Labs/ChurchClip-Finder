"""Lasting ids for sermons and runs, and a place for each clip's look and framing.

Sermons and runs get SQLite's AUTOINCREMENT, as clips did in 0010, so a page left open on a
removed sermon can't act on a newer one that got its id. That needs the tables rebuilt. The
new columns hold a clip's framing (shape, zoom, position), its look, and what its last file
was made from; the looks table holds the church's saved looks.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _rebuild(table: str, lasting: bool) -> None:
    # Left behind if an earlier try was cut off; the rows are still in the table itself.
    op.execute(f"DROP TABLE IF EXISTS _alembic_tmp_{table}")
    with op.batch_alter_table(
        table, recreate="always", table_kwargs={"sqlite_autoincrement": lasting}
    ):
        pass


def upgrade() -> None:
    _rebuild("sermons", True)
    _rebuild("runs", True)
    with op.batch_alter_table("sermons") as batch:
        batch.add_column(sa.Column("last_framing", sa.JSON(), nullable=True))
    with op.batch_alter_table("candidates") as batch:
        batch.add_column(sa.Column("framing", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("look", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("made_from", sa.JSON(), nullable=True))
    op.create_table(
        "looks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column("style", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_looks")),
        sa.UniqueConstraint("name", name=op.f("uq_looks_name")),
        sqlite_autoincrement=True,
    )


def downgrade() -> None:
    op.drop_table("looks")
    with op.batch_alter_table("candidates") as batch:
        batch.drop_column("made_from")
        batch.drop_column("look")
        batch.drop_column("framing")
    with op.batch_alter_table("sermons") as batch:
        batch.drop_column("last_framing")
    _rebuild("runs", False)
    _rebuild("sermons", False)
