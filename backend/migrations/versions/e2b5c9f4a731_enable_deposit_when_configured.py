"""seed: включить депозит ROOT, когда адрес приёма уже настроен

Revision ID: e2b5c9f4a731
Revises: d1a7f3c8b204
Create Date: 2026-12-06

Зачем. `ton.deposit_enabled` по умолчанию false, а выставлять его руками через
админку после каждого деплоя — ровно та ручная настройка, из-за которой
депозит ROOT «готов в коде, но не работает на проде».

Миграция идемпотентна и безопасна:
  * включает депозит ТОЛЬКО если уже задан адрес приёма
    (`ton.deposit_wallet` или `ton.payout_wallet`) — иначе игроки увидели бы
    адрес, на который не зачисляют;
  * меняет только явный `false`: если админ выставил `true` сам, значение
    не перетирается;
  * не трогает адреса и прочие ton.*-настройки;
  * append-only, только SQLAlchemy Core — работает на SQLite и PostgreSQL.

Значение читается через `sa.JSON`-колонку, поэтому приходит Python-объектом
(`False`/`True`), а не строкой: сравнение с `"false"` здесь дало бы ложный
результат.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "e2b5c9f4a731"
down_revision: Union[str, Sequence[str], None] = "d1a7f3c8b204"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


SETTINGS = sa.table(
    "system_settings",
    sa.column("key", sa.String),
    sa.column("value_json", sa.JSON),
    sa.column("status", sa.String),
)


def _read(connection, key: str):
    """Активное значение настройки (None, если строки нет)."""
    return connection.execute(
        sa.select(SETTINGS.c.value_json).where(
            SETTINGS.c.key == key,
            SETTINGS.c.status == "active",
        )
    ).scalar()


def _has_owner_address(connection) -> bool:
    """Задан ли адрес приёма: ton.deposit_wallet или ton.payout_wallet."""
    for key in ("ton.deposit_wallet", "ton.payout_wallet"):
        value = _read(connection, key)
        if isinstance(value, str) and value.strip():
            return True
    return False


def upgrade() -> None:
    """Включить депозит, если адрес приёма настроен (иначе — ничего)."""
    connection = op.get_bind()
    if not _has_owner_address(connection):
        return

    # Только явный False -> True. True или нестандартное значение не трогаем.
    if _read(connection, "ton.deposit_enabled") is False:
        connection.execute(
            SETTINGS.update()
            .where(
                SETTINGS.c.key == "ton.deposit_enabled",
                SETTINGS.c.status == "active",
            )
            .values(value_json=True)
        )


def downgrade() -> None:
    """Downgrade не поддерживается (immutable policy проекта).

    Откат — только через проверенный backup базы данных.
    """
    raise NotImplementedError(
        "Downgrade не поддерживается. Откат только через backup базы данных."
    )
