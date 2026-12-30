"""A clip's own choice to leave out its captions or its title.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:  # in place: rebuilding the table would lose its lasting ids
    op.add_column("candidates", sa.Column("show_captions", sa.Boolean(), nullable=True))
    op.add_column("candidates", sa.Column("show_title", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("candidates", "show_title")
    op.drop_column("candidates", "show_captions")
