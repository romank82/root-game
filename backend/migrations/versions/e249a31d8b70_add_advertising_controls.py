"""Add administrator overrides; NULL inherits the previous server configuration."""
from alembic import op
import sqlalchemy as sa

revision = 'e249a31d8b70'
down_revision = 'd1481a0c9e62'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('ad_reward_pool', sa.Column('earn_enabled', sa.Boolean(), nullable=True))
    op.add_column('ad_reward_pool', sa.Column('credits_enabled', sa.Boolean(), nullable=True))


def downgrade():
    raise NotImplementedError('Advertising switch history must not be discarded.')
