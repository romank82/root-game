"""add random minigame profile pool to missions

Revision ID: b3e7d1a9c4f2
Revises: a7c4e1f8b2d5
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b3e7d1a9c4f2"
down_revision: Union[str, Sequence[str], None] = "a7c4e1f8b2d5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "missions",
        sa.Column(
            "random_minigame_profile_ids",
            sa.JSON(),
            nullable=False,
            server_default="[]",
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("missions", "random_minigame_profile_ids")
