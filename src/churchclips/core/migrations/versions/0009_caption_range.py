"""Which sentences a clip's caption corrections were made for.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("candidates") as batch:
        batch.add_column(sa.Column("caption_range", sa.JSON(), nullable=True))
    clips = sa.table(
        "candidates",
        sa.column("id", sa.Integer),
        sa.column("start_index", sa.Integer),
        sa.column("end_index", sa.Integer),
        sa.column("edited_start_index", sa.Integer),
        sa.column("edited_end_index", sa.Integer),
        sa.column("caption_words", sa.JSON),
        sa.column("caption_range", sa.JSON),
    )
    connection = op.get_bind()
    for c in connection.execute(sa.select(clips).where(clips.c.caption_words.is_not(None))).all():
        if not c.caption_words:
            continue  # corrections that were taken back are stored as a JSON null
        first = c.edited_start_index if c.edited_start_index is not None else c.start_index
        last = c.edited_end_index if c.edited_end_index is not None else c.end_index
        connection.execute(
            clips.update().where(clips.c.id == c.id).values(caption_range=[first, last])
        )


def downgrade() -> None:
    with op.batch_alter_table("candidates") as batch:
        batch.drop_column("caption_range")
