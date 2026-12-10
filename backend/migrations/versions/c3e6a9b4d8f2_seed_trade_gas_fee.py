"""Seed: газ за продажу ROOT (trade.gas_fee_percent).

Зачем миграция, а не только каталог: validate_catalog_values требует, чтобы
КАЖДЫЙ ключ каталога существовал в system_settings. Без строки в БД админка
ответит 422 «Отсутствует системная настройка: trade.gas_fee_percent.» и
перестанет сохранять любые настройки.

Почему отдельный ключ, а не economy.gas_fee_percent: перевод внутри игры и
продажа за TON — разные операции, владелец может менять их независимо, и
значение 0 должно означать «без газа при продаже», не трогая переводы.

Значение по умолчанию — 1%: совпадает с газом за перевод, чтобы админ видел
привычную цифру. Владелец меняет её из админки без деплоя.

Append-only, как остальные seed-миграции: downgrade не реализован.

Revision ID: c3e6a9b4d8f2
Revises: b2d5f8a3c7e1
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c3e6a9b4d8f2"
down_revision: Union[str, Sequence[str], None] = "b2d5f8a3c7e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

GAS_SETTING = {
    "key": "trade.gas_fee_percent",
    # 0, а не 1: у обычного игрока нет GasWallet (он создаётся при покупке
    # газа), и ненулевой дефолт заблокировал бы создание заявок. Владелец
    # включает процент из админки осознанно.
    "value_json": 0,
    "value_type": "integer",
    "category": "trade",
    "title": "Процент газа за продажу ROOT",
    "description": (
        "Сколько газа списывается с продавца при создании заявки "
        "(% от количества ROOT). 0 — без газа. При отмене заявки газ "
        "возвращается."
    ),
    "is_sensitive": True,
    "status": "active",
}


def upgrade() -> None:
    connection = op.get_bind()
    exists = connection.scalar(
        sa.text(
            "SELECT COUNT(*) FROM system_settings "
            "WHERE key = 'trade.gas_fee_percent'"
        )
    )
    if exists:
        return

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
    op.bulk_insert(settings_table, [GAS_SETTING])


def downgrade() -> None:
    # Append-only: удалять настройку из живой БД опаснее, чем оставить.
    # Если процент нужно отключить — поставить 0 в админке.
    raise NotImplementedError("Seed-миграции append-only")
