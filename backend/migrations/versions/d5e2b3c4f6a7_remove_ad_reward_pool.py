"""Remove the obsolete shared rewarded-ads reward pool."""
from alembic import op

revision = 'd5e2b3c4f6a7'
down_revision = 'c4f1a2b3d5e6'
branch_labels = None
depends_on = None


def upgrade():
    op.drop_table('ad_reward_pool')


def downgrade():
    raise NotImplementedError('The removed rewarded-ads pool must not be recreated.')