"""Add administrator controls for contextual entry and mission ad placements."""
from alembic import op
import sqlalchemy as sa

revision = 'c4f1a2b3d5e6'
down_revision = 'e249a31d8b70'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('ad_reward_pool', sa.Column('entry_enabled', sa.Boolean(), nullable=True))
    op.add_column('ad_reward_pool', sa.Column('mission_enabled', sa.Boolean(), nullable=True))


def downgrade():
    raise NotImplementedError('Context placement switch history must not be discarded.')