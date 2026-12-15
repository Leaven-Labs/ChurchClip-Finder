"""Following the preacher in vertical clips.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("candidates") as batch:
        batch.add_column(sa.Column("follow_preacher", sa.Boolean(), nullable=True))
        batch.add_column(sa.Column("track", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("candidates") as batch:
        batch.drop_column("track")
        batch.drop_column("follow_preacher")
