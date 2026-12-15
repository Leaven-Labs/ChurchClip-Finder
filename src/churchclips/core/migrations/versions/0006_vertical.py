"""Vertical clips: crop position, caption corrections, title (phase 2).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("sermons") as batch:
        batch.add_column(sa.Column("last_crop_x", sa.Float(), nullable=True))
    with op.batch_alter_table("candidates") as batch:
        batch.add_column(sa.Column("crop_x", sa.Float(), nullable=True))
        batch.add_column(sa.Column("caption_words", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("title_override", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("candidates") as batch:
        batch.drop_column("title_override")
        batch.drop_column("caption_words")
        batch.drop_column("crop_x")
    with op.batch_alter_table("sermons") as batch:
        batch.drop_column("last_crop_x")
