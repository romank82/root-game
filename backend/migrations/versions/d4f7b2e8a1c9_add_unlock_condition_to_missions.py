"""add unlock_condition to missions

Зачем: разблокировка цепочки смотрела только на status == "completed".
Провал одноразовой миссии переводит её в expired, поэтому все следующие
миссии оставались locked навсегда — игрок не мог продолжить сюжет, и
исправить это можно было только вручную из админки.

Теперь у миссии есть unlock_condition:

  * after_any_outcome (по умолчанию) — цепочка открывается любым
    окончательным исходом: успех, провал без повтора, отмена админом.
    Награды за проваленную миссию теряются, но путь продолжается;
  * after_completed — только успешное прохождение (жёсткая проверка),
    для сюжетных поворотов, где нужен именно успех.

Существующие миссии получают after_any_outcome через server_default —
это заодно разблокирует игроков, которые уже застряли на проде.

Append-only, как остальные миграции: downgrade не реализован.

Revision ID: d4f7b2e8a1c9
Revises: c3e6a9b4d8f2
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "d4f7b2e8a1c9"
down_revision: Union[str, Sequence[str], None] = "c3e6a9b4d8f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_CONDITION = "after_any_outcome"


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "missions",
        sa.Column(
            "unlock_condition",
            sa.String(length=32),
            nullable=False,
            server_default=DEFAULT_CONDITION,
        ),
    )
    # Существующие строки уже получили значение из server_default.
    # Явный UPDATE — страховка для СУБД, которые не заполняют старые
    # строки при добавлении колонки с server_default (и для случая, когда
    # кто-то успел записать NULL до применения NOT NULL).
    op.execute(
        sa.text(
            "UPDATE missions SET unlock_condition = :cond "
            "WHERE unlock_condition IS NULL"
        ).bindparams(cond=DEFAULT_CONDITION)
    )

    with op.batch_alter_table("missions") as batch_op:
        batch_op.create_check_constraint(
            "ck_missions_unlock_condition",
            "unlock_condition IN ('after_any_outcome', 'after_completed')",
        )


def downgrade() -> None:
    """Downgrade schema."""
    raise NotImplementedError("Schema extension; downgrade not supported.")
