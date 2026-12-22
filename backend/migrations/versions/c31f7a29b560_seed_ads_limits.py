"""Seed contextual advertising limits without changing feature switches."""
from alembic import op
import sqlalchemy as sa

revision = 'c31f7a29b560'
down_revision = 'b20e691f754a'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    table = sa.table('system_settings', sa.column('key', sa.String()),
                     sa.column('value_json', sa.JSON()), sa.column('value_type', sa.String()),
                     sa.column('category', sa.String()), sa.column('title', sa.String()),
                     sa.column('description', sa.Text()), sa.column('is_sensitive', sa.Boolean()),
                     sa.column('status', sa.String()))
    for placement, title in [('entry', 'Обязательные показы при входе'),
                             ('mission', 'Обязательные показы перед миссией')]:
        key = f'ads.{placement}_mandatory_limit'
        if bind.scalar(sa.select(table.c.key).where(table.c.key == key)) is not None:
            continue
        bind.execute(table.insert().values(key=key, value_json=1, value_type='integer',
                     category='ads', title=title, description='Максимум на одно действие (0–20).',
                     is_sensitive=False, status='active'))


def downgrade():
    raise NotImplementedError('System settings migrations are append-only.')
