"""add support tickets

Обращения игроков в поддержку через Telegram-бота: тикеты, переписка и
право доступа для админов.

Зачем тикеты, а не «пишите админу в личку»: у обращения есть история,
привязка к игроку (виден баланс и прогресс), статус и счётчики
непрочитанного. Игрок пишет боту, админ отвечает из админки.

Право support_manage выдаётся отдельно от super-admin: тикеты — не деньги,
но и не всем админам нужны.

Append-only: downgrade не реализован, как и в остальных миграциях.

Revision ID: f6b9d4e2c8a3
Revises: e5a8c3f1b6d2
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "f6b9d4e2c8a3"
down_revision: Union[str, Sequence[str], None] = "e5a8c3f1b6d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "support_tickets",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("player_id", sa.String(length=64), nullable=False),
        sa.Column(
            "category", sa.String(length=32), nullable=False, server_default="other"
        ),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default="open"
        ),
        sa.Column(
            "last_message_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "unread_for_admin", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column(
            "unread_for_player", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("assigned_admin_id", sa.String(length=64), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["player_id"],
            ["game_players.id"],
            name="fk_support_tickets_player_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_admin_id"],
            ["admin_users.id"],
            name="fk_support_tickets_assigned_admin_id",
            ondelete="SET NULL",
        ),
    )
    op.create_index(
        "ix_support_tickets_player_id", "support_tickets", ["player_id"]
    )
    op.create_index("ix_support_tickets_status", "support_tickets", ["status"])
    op.create_index(
        "ix_support_tickets_last_message_at",
        "support_tickets",
        ["last_message_at"],
    )

    op.create_table(
        "support_messages",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("ticket_id", sa.String(length=64), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("author_type", sa.String(length=16), nullable=False),
        sa.Column("author_id", sa.String(length=64), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["support_tickets.id"],
            name="fk_support_messages_ticket_id",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        "ix_support_messages_ticket_id", "support_messages", ["ticket_id"]
    )

    # Состояние диалога поддержки в чате бота. Без него бот не отличит
    # «игрок пишет обращение» от любого другого текста.
    op.add_column(
        "telegram_bot_chats",
        sa.Column("support_state", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "telegram_bot_chats",
        sa.Column("support_ticket_id", sa.String(length=64), nullable=True),
    )

    # Право на работу с обращениями. Идемпотентно: повторный запуск не
    # создаёт дубль.
    connection = op.get_bind()
    exists = connection.scalar(
        sa.text(
            "SELECT COUNT(*) FROM admin_permissions "
            "WHERE code = 'support.manage'"
        )
    )
    if not exists:
        permission_table = sa.table(
            "admin_permissions",
            sa.column("code", sa.String()),
            sa.column("title", sa.String()),
            sa.column("description", sa.Text()),
            sa.column("category", sa.String()),
            sa.column("is_active", sa.Boolean()),
        )
        op.bulk_insert(
            permission_table,
            [
                {
                    "code": "support.manage",
                    "title": "Поддержка игроков",
                    "description": (
                        "Просмотр обращений игроков и ответы в тикетах."
                    ),
                    "category": "players",
                    "is_active": True,
                }
            ],
        )


def downgrade() -> None:
    """Downgrade schema."""
    raise NotImplementedError("Schema extension; downgrade not supported.")
