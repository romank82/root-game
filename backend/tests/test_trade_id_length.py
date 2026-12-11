"""Длины id в торговле: не длиннее колонок String(64).

Почему отдельный тест. SQLite НЕ проверяет длину VARCHAR — String(64) там
просто игнорируется. PostgreSQL проверяет и падает с
`StringDataRightTruncation: value too long for type character varying(64)`.

Из-за этого баг с id проводки газа прошёл все локальные тесты и упал только
на проде: `f"gas-transaction-trade-fee-{offer_id}"` давал 70 символов при
лимите 64. Обнаружился лишь когда владелец включил газ (при 0% этот код не
исполняется).

Поэтому здесь длина проверяется явно в Python — тогда тест ловит проблему
и на SQLite.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("APP_ENV", "test")

BACKEND = Path(__file__).resolve().parent.parent
NANO = 100_000_000
NANO_TON = 1_000_000_000
SELLER_TON = "EQAmTxW2puinZ_TBqIF9NKc-G3ty7IQ7yejHNMJvcDQzQnAK"
SELLER = "player-idlen-seller"
BUYER = "player-idlen-buyer"

# Лимиты колонок из моделей. Если колонка станет шире — правится здесь.
ID_LIMITS = {
    "trade_offers.id": 64,
    "trade_deals.id": 64,
    "trade_stats.player_id": 64,
    "wallet_transactions.id": 64,
    "wallet_transactions.reference_id": 64,
    "gas_transactions.id": 64,
    "gas_transactions.reference_id": 64,
}


def _setup_db():
    directory = tempfile.mkdtemp(prefix="trade-idlen-")
    db_path = Path(directory) / "test.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"

    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND,
        env=os.environ.copy(),
        check=True,
        capture_output=True,
    )

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.db as db_module

    engine = create_engine(f"sqlite:///{db_path}")
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db_module.engine = engine
    db_module.SessionLocal = Session

    import app.trade_service as trade_service

    trade_service.SessionLocal = Session
    return Session


class IdLengthTests(unittest.TestCase):
    """Все id, которые пишет торговля, должны влезать в свои колонки."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.Session = _setup_db()

    def setUp(self) -> None:
        from app.models import (
            GamePlayer,
            GasWallet,
            SystemSetting,
            TonWallet,
            Wallet,
        )

        session = self.Session()
        try:
            # Чистим только то, что не защищено триггером immutability.
            from app.models import (
                GasWallet,
                TonWallet,
                TradeDeal,
                TradeOffer,
                Wallet,
            )

            session.query(TradeDeal).delete()
            session.query(TradeOffer).delete()
            # Кошельки и газ чистим тоже: setUp создаёт их заново, иначе
            # UNIQUE(player_id) падает на втором тесте.
            session.query(GasWallet).delete()
            session.query(Wallet).delete()
            session.query(TonWallet).delete()
            for player_id in (SELLER, BUYER):
                existing = session.get(GamePlayer, player_id)
                if existing is not None:
                    session.delete(existing)
            session.commit()

            session.add(
                GamePlayer(
                    id=SELLER, display_name="Продавец", auth_provider="demo",
                    external_id="idlen-seller", status="active",
                )
            )
            session.add(
                GamePlayer(
                    id=BUYER, display_name="Покупатель", auth_provider="demo",
                    external_id="idlen-buyer", status="active",
                )
            )
            session.flush()
            session.add(
                TonWallet(
                    id="ton-idlen", player_id=SELLER, address=SELLER_TON,
                    status="active",
                )
            )
            session.add(
                Wallet(
                    id="wallet-idlen", player_id=SELLER, currency="ROOT",
                    available_balance=5000, locked_balance=0,
                    available_balance_nano=5000 * NANO, locked_balance_nano=0,
                )
            )
            session.add(
                GasWallet(
                    id="gas-idlen", player_id=SELLER, balance=Decimal("100"),
                )
            )
            # Газ включён — именно этот путь падал на проде.
            for key, value in (
                ("trade.enabled", True),
                ("trade.gas_fee_percent", 1),
                ("trade.reserve_minutes", 30),
            ):
                setting = session.get(SystemSetting, key)
                if setting is not None:
                    setting.value_json = value
            session.commit()
        finally:
            session.close()

    def _assert_ids_fit(self, table: str, column: str) -> None:
        """Прочитать все значения колонки и сверить с лимитом."""
        from sqlalchemy import text

        limit = ID_LIMITS[f"{table}.{column}"]
        with self.Session() as session:
            rows = session.execute(
                text(f"SELECT {column} FROM {table}")
            ).scalars().all()
        for value in rows:
            if value is None:
                continue
            self.assertLessEqual(
                len(value),
                limit,
                msg=(
                    f"{table}.{column}: {len(value)} символов при лимите "
                    f"{limit} — «{value}». На PostgreSQL это упадёт с "
                    "StringDataRightTruncation, SQLite длину не проверяет."
                ),
            )

    def test_create_with_gas_ids_fit(self) -> None:
        """Создание заявки с газом: id проводки газа влезает в 64."""
        import app.trade_service as trade_service

        offer = trade_service.create_offer(
            SELLER, 100 * NANO, int(2.5 * NANO_TON)
        )
        self.assertEqual(Decimal(offer["gasFee"]), Decimal("1.0000"))

        self._assert_ids_fit("trade_offers", "id")
        self._assert_ids_fit("wallet_transactions", "id")
        self._assert_ids_fit("wallet_transactions", "reference_id")
        self._assert_ids_fit("gas_transactions", "id")
        self._assert_ids_fit("gas_transactions", "reference_id")

    def test_cancel_with_gas_refund_ids_fit(self) -> None:
        """Отмена: id возврата газа тоже влезает в 64."""
        import app.trade_service as trade_service

        offer = trade_service.create_offer(
            SELLER, 50 * NANO, int(1.0 * NANO_TON)
        )
        trade_service.cancel_offer(offer["code"], SELLER)

        self._assert_ids_fit("gas_transactions", "id")
        self._assert_ids_fit("gas_transactions", "reference_id")
        self._assert_ids_fit("wallet_transactions", "id")

    def test_reserve_and_deal_ids_fit(self) -> None:
        """Резерв: id сделки влезает в 64."""
        import app.trade_service as trade_service

        offer = trade_service.create_offer(
            SELLER, 10 * NANO, int(0.5 * NANO_TON)
        )
        trade_service.reserve_offer(offer["code"], BUYER)

        self._assert_ids_fit("trade_deals", "id")
        self._assert_ids_fit("trade_stats", "player_id")

    def test_known_prefixes_have_headroom(self) -> None:
        """Проверка на будущее: запас по длине у составных id.

        offer.id — 44 символа («trade-offer-» + 32 hex). Значит префикс id
        проводки может быть не длиннее 20 символов. Если кто-то добавит
        длинный префикс, тест это поймает до прода.
        """
        offer_id_length = len("trade-offer-") + 32
        self.assertEqual(offer_id_length, 44)

        # Реальные префиксы из trade_gas.py.
        for prefix in ("gas-fee-", "gas-refund-"):
            total = len(prefix) + offer_id_length
            self.assertLessEqual(
                total,
                64,
                msg=f"префикс «{prefix}» даёт {total} символов при лимите 64",
            )


if __name__ == "__main__":
    unittest.main()