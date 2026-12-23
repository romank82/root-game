"""Add disabled-by-default shared advertising funding cap."""
import sqlalchemy as sa
from alembic import op

revision = 'd1481a0c9e62'
down_revision = 'c31f7a29b560'
branch_labels = None
depends_on = None


def upgrade():
    pool = op.create_table(
        'ad_reward_pool',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('budget_nano', sa.BigInteger(), nullable=False),
        sa.CheckConstraint('id = 1 AND budget_nano >= 0', name='ck_ad_reward_pool_singleton'),
    )
    op.bulk_insert(pool, [{'id': 1, 'budget_nano': 0}])


def downgrade():
    raise NotImplementedError('The advertising funding cap is append-only.')
