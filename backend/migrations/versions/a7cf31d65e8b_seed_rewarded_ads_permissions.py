"""Add scoped rewarded-ad admin permissions (append-only)."""
from alembic import op
import sqlalchemy as sa

revision = 'a7cf31d65e8b'
down_revision = 'f19c5a83d275'
branch_labels = None
depends_on = None


def upgrade() -> None:
    table = sa.table('admin_permissions', sa.column('code'), sa.column('title'),
                     sa.column('description'), sa.column('category'), sa.column('is_active'))
    conn = op.get_bind()
    for code, label in (
        ('ads.read', 'Просмотр рекламных кампаний и статистики'),
        ('ads.manage', 'Редактирование, загрузка материалов и публикация рекламы'),
        ('ads.budget', 'Управление бюджетом наград и финансовыми условиями кампании'),
        ('ads.reports', 'Подготовка и доставка рекламных отчётов'),
    ):
        if conn.execute(sa.select(table.c.code).where(table.c.code == code)).first() is None:
            conn.execute(table.insert().values(code=code, title=label, description=label,
                                               category='ads', is_active=True))


def downgrade() -> None:
    raise NotImplementedError('Permissions history is append-only')
