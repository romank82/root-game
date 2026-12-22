"""Bind contextual ads to one server-approved game action (append-only)."""
import sqlalchemy as sa
from alembic import op

revision = 'b20e691f754a'
down_revision = 'a7cf31d65e8b'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'ad_context_actions',
        sa.Column('id', sa.String(64), primary_key=True),
        sa.Column('player_id', sa.String(64), sa.ForeignKey('game_players.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('placement', sa.String(20), nullable=False),
        sa.Column('action_key', sa.String(128), nullable=False),
        sa.Column('break_id', sa.String(64), sa.ForeignKey('ad_breaks.id', ondelete='RESTRICT'), nullable=False, unique=True),
        sa.Column('queue', sa.JSON(), nullable=False),
        sa.Column('resolutions', sa.JSON(), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('admitted_at', sa.DateTime(timezone=True)),
        sa.Column('consumed_at', sa.DateTime(timezone=True)),
        sa.Column('waiver_reason', sa.String(48)),
        sa.UniqueConstraint('player_id', 'placement', 'action_key', name='uq_ad_context_action_scope'),
        sa.CheckConstraint("placement IN ('entry','mission')", name='ck_ad_context_action_placement'),
    )


def downgrade() -> None:
    raise NotImplementedError('Ad admission history is append-only; disable the placement instead')
