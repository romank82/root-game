"""Seed: настройки P2P-торговли ROOT (trade.*).

Зачем отдельная миграция, а не только каталог: validate_catalog_values требует,
чтобы КАЖДЫЙ ключ каталога существовал в system_settings. Иначе PUT
/api/v1/admin/system-settings/{key} отвечает 422 «Отсутствует системная
настройка: trade.enabled.», и админка перестаёт сохранять любые настройки.

Торговля выключена по умолчанию (trade.enabled=false): включение — осознанное
действие после юридической проверки (см. docs/roadmap.md, «Открытые вопросы»).

Append-only, как остальные seed-миграции: downgrade не реализован.

Revision ID: b2d5f8a3c7e1
Revises: a1c4e7f9b2d6
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b2d5f8a3c7e1"
down_revision: Union[str, Sequence[str], None] = "a1c4e7f9b2d6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# (key, value, value_type, category, title, description, is_sensitive)
TRADE_SETTINGS = [
    (
        "trade.enabled",
        False,
        "boolean",
        "trade",
        "Торговля ROOT включена",
        "Разрешает создавать заявки на продажу ROOT игрокам.",
        False,
    ),
    (
        "trade.min_amount_root",
        1,
        "integer",
        "trade",
        "Минимум ROOT в заявке",
        "Меньшие суммы не принимаются: комиссия сети съест смысл.",
        False,
    ),
    (
        "trade.max_amount_root",
        100000,
        "integer",
        "trade",
        "Максимум ROOT в одной заявке",
        "Ограничивает размер одной сделки при ручном разборе споров.",
        False,
    ),
    (
        "trade.max_open_offers",
        10,
        "integer",
        "trade",
        "Открытых заявок на игрока",
        "Чтобы один продавец не занимал всю доску заявок.",
        False,
    ),
    (
        "trade.reserve_minutes",
        30,
        "integer",
        "trade",
        "Резерв заявки под покупателя (мин)",
        "Сколько заявка держится за одним покупателем на время оплаты.",
        False,
    ),
    (
        "trade.offer_ttl_hours",
        24,
        "integer",
        "trade",
        "Срок жизни заявки (ч)",
        "По истечении ROOT возвращается продавцу.",
        False,
    ),
]


def upgrade() -> None:
    connection = op.get_bind()
    existing = {
        row[0]
        for row in connection.execute(
            sa.text(
                "SELECT key FROM system_settings WHERE key LIKE 'trade.%'"
            )
        )
    }

    settings_table = sa.table(
        "system_settings",
        sa.column("key", sa.String()),
        sa.column("value_json", sa.JSON()),
        sa.column("value_type", sa.String()),
        sa.column("category", sa.String()),
        sa.column("title", sa.String()),
        sa.column("description", sa.Text()),
        sa.column("is_sensitive", sa.Boolean()),
        sa.column("status", sa.String()),
    )

    rows = [
        {
            "key": key,
            "value_json": value,
            "value_type": value_type,
            "category": category,
            "title": title,
            "description": description,
            "is_sensitive": sensitive,
            "status": "active",
        }
        for (
            key,
            value,
            value_type,
            category,
            title,
            description,
            sensitive,
        ) in TRADE_SETTINGS
        if key not in existing
    ]
    if rows:
        op.bulk_insert(settings_table, rows)


def downgrade() -> None:
    """Deliberately not implemented: system_settings data is append-only."""
    raise NotImplementedError(
        "SystemSettings seed data migrations cannot be downgraded (append-only)."
    )