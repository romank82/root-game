"""add admin telegram notifications

Уведомления админу о новом обращении в поддержку.

Зачем: раздел «Поддержка» требует, чтобы админ сам зашёл в панель. Игрок
пишет и ждёт, а админ может не заглядывать сутками. Уведомление в Telegram
решает это без рассылок и без опроса панели.

Как привязывается чат: админ нажимает в панели «Подключить уведомления»,
получает deep-link `t.me/<bot>?start=admin_<код>`, открывает его — бот
запоминает chat_id. Команды вводить не нужно (требование владельца).

Код одноразовый и с истечением: иначе старая ссылка в переписке навсегда
осталась бы способом подписать чужой чат на админские уведомления.

Append-only: downgrade не реализован, как и в остальных миграциях.

Revision ID: a7c4e1f8b2d5
Revises: f6b9d4e2c8a3
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a7c4e1f8b2d5"
down_revision: Union[str, Sequence[str], None] = "f6b9d4e2c8a3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "admin_users",
        sa.Column("telegram_chat_id", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "admin_users",
        sa.Column("telegram_link_code", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "admin_users",
        sa.Column(
            "telegram_link_expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_admin_users_telegram_chat_id",
        "admin_users",
        ["telegram_chat_id"],
    )
    op.create_index(
        "ix_admin_users_telegram_link_code",
        "admin_users",
        ["telegram_link_code"],
    )


def downgrade() -> None:
    """Downgrade schema."""
    raise NotImplementedError("Schema extension; downgrade not supported.")
