"""Who made a clip, and a place for the cold read of a clip a person made.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("candidates") as batch:
        batch.add_column(
            sa.Column("made_by", sa.String(length=10), nullable=False, server_default="finder")
        )
        batch.add_column(sa.Column("reread", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("candidates") as batch:
        batch.drop_column("reread")
        batch.drop_column("made_by")
