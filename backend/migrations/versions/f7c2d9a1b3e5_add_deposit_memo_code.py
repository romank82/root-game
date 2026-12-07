"""Миграция: deposit_memo_code у игроков + backfill существующих.

Зачем. Memo-код позволяет опознать платёж с любого кошелька (по комментарию),
а не только с привязанного. Код нужен каждому игроку, включая тех, кто уже
зарегистрировался, — иначе у них не будет способа пополнить с чужого кошелька.

Идемпотентность и безопасность:
  * ADD COLUMN только если колонки ещё нет;
  * backfill заполняет ТОЛЬКО пустые значения, существующие коды не трогает;
  * индекс создаётся partial (WHERE ... IS NOT NULL) и только если его нет;
  * генератор — тот же, что в приложении (app.deposit_memo), чтобы формат
    кодов совпадал.

Revision ID: f7c2d9a1b3e5
Revises: e2b5c9f4a731
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.deposit_memo import generate_memo_code  # noqa: E402

revision: str = "f7c2d9a1b3e5"
down_revision: Union[str, Sequence[str], None] = "e2b5c9f4a731"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX_NAME = "uq_game_players_deposit_memo_code"


def _columns(connection, table: str) -> set[str]:
    inspector = sa.inspect(connection)
    return {column["name"] for column in inspector.get_columns(table)}


def _indexes(connection, table: str) -> set[str]:
    inspector = sa.inspect(connection)
    return {index["name"] for index in inspector.get_indexes(table)}


def upgrade() -> None:
    connection = op.get_bind()

    if "deposit_memo_code" not in _columns(connection, "game_players"):
        op.add_column(
            "game_players",
            sa.Column("deposit_memo_code", sa.String(length=16), nullable=True),
        )

    # Backfill: только игроки без кода. Уникальность обеспечивает индекс,
    # поэтому на всякий случай проверяем, что сгенерированный код не занят.
    rows = connection.execute(
        sa.text(
            "SELECT id FROM game_players WHERE deposit_memo_code IS NULL"
        )
    ).fetchall()
    if rows:
        taken = {
            row[0]
            for row in connection.execute(
                sa.text(
                    "SELECT deposit_memo_code FROM game_players"
                    " WHERE deposit_memo_code IS NOT NULL"
                )
            ).fetchall()
        }
        for (player_id,) in rows:
            for _attempt in range(10):
                code = generate_memo_code()
                if code not in taken:
                    taken.add(code)
                    break
            else:  # pragma: no cover — практически недостижимо
                raise RuntimeError(
                    f"не удалось сгенерировать уникальный memo-код для {player_id}"
                )
            connection.execute(
                sa.text(
                    "UPDATE game_players SET deposit_memo_code = :code"
                    " WHERE id = :player_id"
                ),
                {"code": code, "player_id": player_id},
            )

    if INDEX_NAME not in _indexes(connection, "game_players"):
        op.create_index(
            INDEX_NAME,
            "game_players",
            ["deposit_memo_code"],
            unique=True,
            postgresql_where=sa.text("deposit_memo_code IS NOT NULL"),
            sqlite_where=sa.text("deposit_memo_code IS NOT NULL"),
        )


def downgrade() -> None:
    """Откат: индекс и колонка. Коды игроков теряются — это осознанно.

    После отката игроки не смогут опознать платежи по комментарию до
    повторного выпуска кодов; при повторном upgrade backfill выдаст новые.
    """
    connection = op.get_bind()
    if INDEX_NAME in _indexes(connection, "game_players"):
        op.drop_index(INDEX_NAME, table_name="game_players")
    if "deposit_memo_code" in _columns(connection, "game_players"):
        op.drop_column("game_players", "deposit_memo_code")
