"""add telegram_bot_chats

Таблица для Telegram-бота: какой чат привязан к какому игроку и хочет ли
игрок уведомления.

Зачем отдельная таблица, а не поле в game_players: /start приходит до
первого входа в игру, когда игрока ещё нет. Чат записывается сразу
(player_id = NULL), привязка появляется при следующем /start, когда игрок
уже существует.

ON DELETE SET NULL для player_id: физическое удаление игроков запрещено,
но если запись игрока когда-нибудь исчезнет, чат не должен тянуть за собой
ошибку целостности.

Append-only, как остальные миграции: downgrade не реализован.

Revision ID: e5a8c3f1b6d2
Revises: d4f7b2e8a1c9
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "e5a8c3f1b6d2"
down_revision: Union[str, Sequence[str], None] = "d4f7b2e8a1c9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "telegram_bot_chats",
        sa.Column("chat_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("player_id", sa.String(length=64), nullable=True),
        sa.Column(
            "notifications_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("language", sa.String(length=8), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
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
            name="fk_telegram_bot_chats_player_id",
            ondelete="SET NULL",
        ),
    )
    op.create_index(
        "ix_telegram_bot_chats_player_id",
        "telegram_bot_chats",
        ["player_id"],
    )


def downgrade() -> None:
    """Downgrade schema."""
    raise NotImplementedError("Schema extension; downgrade not supported.")
