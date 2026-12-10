"""Миграция: таблицы P2P-торговли ROOT (этап 1).

Создаёт три таблицы:
  trade_offers — заявки продавцов, ROOT в эскроу через locked_balance;
  trade_deals  — попытки покупки с хешем TON-платежа (хеш уникален);
  trade_stats  — счётчики репутации, считаются с первого дня.

Денег в этой схеме нет: покупатель платит в TON напрямую продавцу, сервер
держит только ROOT и проверяет платёж в блокчейне по хешу.

Идемпотентность: каждая таблица и каждый индекс создаются только если их
ещё нет, поэтому повторный прогон (например, после сбоя) безопасен.

Revision ID: a1c4e7f9b2d6
Revises: f7c2d9a1b3e5
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a1c4e7f9b2d6"
down_revision: Union[str, Sequence[str], None] = "f7c2d9a1b3e5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _tables(connection) -> set[str]:
    inspector = sa.inspect(connection)
    return set(inspector.get_table_names())


def _indexes(connection, table: str) -> set[str]:
    inspector = sa.inspect(connection)
    return {index["name"] for index in inspector.get_indexes(table)}


def upgrade() -> None:
    connection = op.get_bind()
    existing = _tables(connection)

    # --- trade_offers -----------------------------------------------------
    if "trade_offers" not in existing:
        op.create_table(
            "trade_offers",
            sa.Column("id", sa.String(length=64), primary_key=True),
            sa.Column("code", sa.String(length=32), nullable=False),
            sa.Column(
                "seller_id",
                sa.String(length=64),
                sa.ForeignKey("game_players.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("amount_nano", sa.BigInteger(), nullable=False),
            sa.Column("price_nano", sa.BigInteger(), nullable=False),
            sa.Column(
                "payout_address", sa.String(length=128), nullable=False
            ),
            sa.Column(
                "status",
                sa.String(length=32),
                nullable=False,
                server_default="open",
            ),
            sa.Column(
                "reserved_by",
                sa.String(length=64),
                sa.ForeignKey("game_players.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "reserved_until", sa.DateTime(timezone=True), nullable=True
            ),
            sa.Column(
                "expires_at", sa.DateTime(timezone=True), nullable=True
            ),
            sa.Column(
                "completed_at", sa.DateTime(timezone=True), nullable=True
            ),
            sa.Column(
                "buyer_id",
                sa.String(length=64),
                sa.ForeignKey("game_players.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            ),
            sa.UniqueConstraint("code", name="uq_trade_offers_code"),
            sa.CheckConstraint(
                "amount_nano > 0", name="ck_trade_offers_amount_positive"
            ),
            sa.CheckConstraint(
                "price_nano > 0", name="ck_trade_offers_price_positive"
            ),
            sa.CheckConstraint(
                "status IN ('open', 'reserved', 'completed', "
                "'cancelled', 'expired')",
                name="ck_trade_offers_status",
            ),
        )

    for name, columns in (
        ("ix_trade_offers_seller", ["seller_id"]),
        ("ix_trade_offers_status_created", ["status", "created_at"]),
        ("ix_trade_offers_reserved_until", ["reserved_until"]),
        ("ix_trade_offers_expires_at", ["expires_at"]),
    ):
        if name not in _indexes(connection, "trade_offers"):
            op.create_index(name, "trade_offers", columns)

    # --- trade_deals ------------------------------------------------------
    if "trade_deals" not in existing:
        op.create_table(
            "trade_deals",
            sa.Column("id", sa.String(length=64), primary_key=True),
            sa.Column(
                "offer_id",
                sa.String(length=64),
                sa.ForeignKey("trade_offers.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column(
                "buyer_id",
                sa.String(length=64),
                sa.ForeignKey("game_players.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column(
                "status",
                sa.String(length=32),
                nullable=False,
                server_default="pending",
            ),
            sa.Column("tx_hash", sa.String(length=128), nullable=True),
            sa.Column("verified_amount_nano", sa.BigInteger(), nullable=True),
            sa.Column(
                "verified_from", sa.String(length=128), nullable=True
            ),
            sa.Column("reject_reason", sa.String(length=64), nullable=True),
            sa.Column("verification_json", sa.JSON(), nullable=False),
            sa.Column(
                "expires_at", sa.DateTime(timezone=True), nullable=True
            ),
            sa.Column(
                "completed_at", sa.DateTime(timezone=True), nullable=True
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            ),
            # Глобальная уникальность хеша: один перевод нельзя предъявить
            # дважды ни в этой заявке, ни в любой другой.
            sa.UniqueConstraint("tx_hash", name="uq_trade_deals_tx_hash"),
            sa.CheckConstraint(
                "status IN ('pending', 'verified', 'rejected', 'expired')",
                name="ck_trade_deals_status",
            ),
        )

    for name, columns in (
        ("ix_trade_deals_offer_status", ["offer_id", "status"]),
        ("ix_trade_deals_buyer", ["buyer_id"]),
        ("ix_trade_deals_expires_at", ["expires_at"]),
    ):
        if name not in _indexes(connection, "trade_deals"):
            op.create_index(name, "trade_deals", columns)

    # --- trade_stats ------------------------------------------------------
    if "trade_stats" not in existing:
        op.create_table(
            "trade_stats",
            sa.Column(
                "player_id",
                sa.String(length=64),
                sa.ForeignKey("game_players.id", ondelete="RESTRICT"),
                primary_key=True,
            ),
            sa.Column(
                "sold_count", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column(
                "bought_count",
                sa.Integer(),
                nullable=False,
                server_default="0",
            ),
            sa.Column(
                "cancelled_count",
                sa.Integer(),
                nullable=False,
                server_default="0",
            ),
            sa.Column(
                "dispute_count",
                sa.Integer(),
                nullable=False,
                server_default="0",
            ),
            sa.Column(
                "volume_sold_nano",
                sa.BigInteger(),
                nullable=False,
                server_default="0",
            ),
            sa.Column(
                "response_seconds_total",
                sa.BigInteger(),
                nullable=False,
                server_default="0",
            ),
            sa.Column(
                "response_count",
                sa.Integer(),
                nullable=False,
                server_default="0",
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            ),
            sa.CheckConstraint(
                "sold_count >= 0 AND bought_count >= 0 "
                "AND cancelled_count >= 0 AND dispute_count >= 0 "
                "AND volume_sold_nano >= 0 AND response_seconds_total >= 0 "
                "AND response_count >= 0",
                name="ck_trade_stats_nonnegative",
            ),
        )


def downgrade() -> None:
    """Удаление таблиц в обратном порядке (сначала зависимая)."""
    connection = op.get_bind()
    existing = _tables(connection)

    for table in ("trade_stats", "trade_deals", "trade_offers"):
        if table in existing:
            op.drop_table(table)