"""The thumbnail that goes with a full sermon sent to YouTube.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("uploads", sa.Column("thumbnail", sa.String(length=70), nullable=True))


def downgrade() -> None:
    op.drop_column("uploads", "thumbnail")
