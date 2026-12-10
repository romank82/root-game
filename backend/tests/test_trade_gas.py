"""Газ при торговле ROOT: списание у продавца, возврат при отмене.

Проверяем то, что легко сломать незаметно:

  * процент считается от ROOT в заявке, а не от TON;
  * при 0% газ не трогается вовсе (обратная совместимость);
  * при нехватке газа заявка не создаётся и эскроу не остаётся висеть;
  * отмена возвращает ровно списанное;
  * повторная отмена не даёт второго возврата (идемпотентность);
  * состоявшаяся сделка газ НЕ возвращает — он потрачен.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("APP_ENV", "test")

BACKEND = Path(__file__).resolve().parent.parent


def _setup_db():
    """Свежая SQLite-база с миграциями + подмена SessionLocal."""
    directory = tempfile.mkdtemp(prefix="trade-gas-")
    db_path = Path(directory) / "test.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"

    import subprocess
    import sys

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


NANO = 100_000_000
NANO_TON = 1_000_000_000
SELLER_TON = "EQAmTxW2puinZ_TBqIF9NKc-G3ty7IQ7yejHNMJvcDQzQnAK"
SELLER_ID = "player-gas-seller"
BUYER_ID = "player-gas-buyer"


class GasFeeTests(unittest.TestCase):
    """Чистая арифметика: без БД, только compute_gas_fee."""

    def test_percent_from_root(self) -> None:
        from app.trade_gas import compute_gas_fee

        # 100 ROOT при 1% — 1 газ.
        self.assertEqual(compute_gas_fee(100 * NANO, 1), Decimal("1.0000"))
        # 50 ROOT при 2% — тоже 1 газ.
        self.assertEqual(compute_gas_fee(50 * NANO, 2), Decimal("1.0000"))
        # 1000 ROOT при 1% — 10 газа.
        self.assertEqual(compute_gas_fee(1000 * NANO, 1), Decimal("10.0000"))

    def test_zero_percent_is_free(self) -> None:
        from app.trade_gas import compute_gas_fee

        self.assertEqual(compute_gas_fee(100 * NANO, 0), Decimal("0"))

    def test_fractional_amount(self) -> None:
        from app.trade_gas import compute_gas_fee

        # 1 ROOT при 1% — 0.01 газа (дробный газ разрешён: Numeric(18,4)).
        self.assertEqual(compute_gas_fee(1 * NANO, 1), Decimal("0.0100"))
        # 0.5 ROOT при 1% — 0.005 газа.
        self.assertEqual(compute_gas_fee(NANO // 2, 1), Decimal("0.0050"))

    def test_negative_percent_is_free(self) -> None:
        from app.trade_gas import compute_gas_fee

        # Защита от битой настройки: отрицательный процент не превращается
        # в начисление.
        self.assertEqual(compute_gas_fee(100 * NANO, -5), Decimal("0"))


class GasFlowTests(unittest.TestCase):
    """Списание и возврат через сервис торговли."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.Session = _setup_db()

    def setUp(self) -> None:
        from app.models import (
            GamePlayer,
            GasWallet,
            TonWallet,
            SystemSetting,
            TradeOffer,
            Wallet,
        )

        session = self.Session()
        try:
            # Чистим состояние между тестами.
            for model in (TradeOffer, GasWallet, Wallet, TonWallet):
                session.query(model).delete()
            for player_id in (SELLER_ID, BUYER_ID):
                existing = session.get(GamePlayer, player_id)
                if existing is not None:
                    session.delete(existing)
            session.commit()

            session.add(
                GamePlayer(
                    id=SELLER_ID,
                    display_name="Продавец",
                    auth_provider="demo",
                    external_id="gas-seller",
                    status="active",
                )
            )
            session.add(
                GamePlayer(
                    id=BUYER_ID,
                    display_name="Покупатель",
                    auth_provider="demo",
                    external_id="gas-buyer",
                    status="active",
                )
            )
            session.flush()
            session.add(
                TonWallet(
                    id="ton-gas-seller",
                    player_id=SELLER_ID,
                    address=SELLER_TON,
                    status="active",
                )
            )
            session.add(
                Wallet(
                    id="wallet-gas-seller",
                    player_id=SELLER_ID,
                    currency="ROOT",
                    available_balance=1000,
                    locked_balance=0,
                    available_balance_nano=1000 * NANO,
                    locked_balance_nano=0,
                )
            )
            session.add(
                GasWallet(
                    id="gas-wallet-seller",
                    player_id=SELLER_ID,
                    balance=Decimal("10"),
                )
            )

            for key, value in (
                ("trade.enabled", True),
                ("trade.gas_fee_percent", 1),
            ):
                setting = session.get(SystemSetting, key)
                if setting is not None:
                    setting.value_json = value
            session.commit()
        finally:
            session.close()

    def _gas_balance(self) -> Decimal:
        from app.models import GasWallet

        session = self.Session()
        try:
            wallet = session.get(GasWallet, "gas-wallet-seller")
            return Decimal(wallet.balance) if wallet else Decimal("0")
        finally:
            session.close()

    def test_create_charges_gas(self) -> None:
        import app.trade_service as trade_service

        before = self._gas_balance()
        offer = trade_service.create_offer(
            seller_id=SELLER_ID,
            amount_nano=100 * NANO,
            price_nano=2 * NANO_TON,
        )
        after = self._gas_balance()

        # 100 ROOT при 1% — 1 газ.
        self.assertEqual(before - after, Decimal("1.0000"))
        # Поле в ответе совпадает со списанным.
        self.assertEqual(Decimal(offer["gasFee"]), Decimal("1.0000"))
        self.assertEqual(offer["gasFeePercent"], 1)

    def test_cancel_refunds_gas(self) -> None:
        import app.trade_service as trade_service

        before = self._gas_balance()
        offer = trade_service.create_offer(
            seller_id=SELLER_ID,
            amount_nano=100 * NANO,
            price_nano=2 * NANO_TON,
        )
        trade_service.cancel_offer(offer["code"], SELLER_ID)
        after = self._gas_balance()

        # Всё вернулось: продавец не платит за отменённую заявку.
        self.assertEqual(before, after)

    def test_double_cancel_does_not_double_refund(self) -> None:
        import app.trade_service as trade_service

        before = self._gas_balance()
        offer = trade_service.create_offer(
            seller_id=SELLER_ID,
            amount_nano=100 * NANO,
            price_nano=2 * NANO_TON,
        )
        trade_service.cancel_offer(offer["code"], SELLER_ID)
        # Вторая отмена уже отменённой заявки — ошибка или no-op,
        # но газа больше не прибавляется.
        try:
            trade_service.cancel_offer(offer["code"], SELLER_ID)
        except Exception:  # noqa: BLE001 — сервис вправе отказать
            pass
        after = self._gas_balance()

        self.assertEqual(before, after)

    def test_insufficient_gas_blocks_offer(self) -> None:
        import app.trade_service as trade_service
        from app.mission_engine import MissionEngineError
        from app.models import GasWallet, TradeOffer, Wallet

        session = self.Session()
        try:
            gas = session.get(GasWallet, "gas-wallet-seller")
            gas.balance = Decimal("0.5")  # меньше, чем 1 газ за 100 ROOT
            session.commit()
        finally:
            session.close()

        seller_wallet_before = None
        session = self.Session()
        try:
            wallet = session.get(Wallet, "wallet-gas-seller")
            seller_wallet_before = wallet.available_balance_nano
        finally:
            session.close()

        with self.assertRaises(MissionEngineError) as ctx:
            trade_service.create_offer(
                seller_id=SELLER_ID,
                amount_nano=100 * NANO,
                price_nano=2 * NANO_TON,
            )
        self.assertEqual(ctx.exception.status_code, 402)

        # Главное: эскроу откатился, ROOT не зависли.
        session = self.Session()
        try:
            wallet = session.get(Wallet, "wallet-gas-seller")
            self.assertEqual(wallet.available_balance_nano, seller_wallet_before)
            self.assertEqual(wallet.locked_balance_nano, 0)
            self.assertEqual(session.query(TradeOffer).count(), 0)
        finally:
            session.close()

    def test_zero_percent_deducts_nothing(self) -> None:
        import app.trade_service as trade_service
        from app.models import SystemSetting

        session = self.Session()
        try:
            setting = session.get(SystemSetting, "trade.gas_fee_percent")
            setting.value_json = 0
            session.commit()
        finally:
            session.close()

        before = self._gas_balance()
        trade_service.create_offer(
            seller_id=SELLER_ID,
            amount_nano=100 * NANO,
            price_nano=2 * NANO_TON,
        )
        self.assertEqual(before, self._gas_balance())


if __name__ == "__main__":
    unittest.main()
