"""Регрессия: P2P-торговля и её проводки в ledger.

Два инцидента:

P1-1. Торговля (единственный путь вывести ROOT в TON) полностью
       игнорировала `PlayerRestriction`. Игрок с `transfer_restricted` /
       `withdrawal_restricted` выставлял ROOT на публичную доску и получал
       TON, а покупатель с `payment_restricted` оплачивал сделку.

P1-2. При продаже ROOT списывался у продавца ДВАЖДЫ: escrow hold при
       создании заявки (списание из доступного баланса) и ещё одна проводка
       при релизе. Доступный баланс при этом менялся только один раз, поэтому
       `SUM(credit) - SUM(debit)` в ledger расходился с балансом на всю
       сумму сделки — и сверка в админке показывала ложные расхождения.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

BACKEND_ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("APP_ENV", "test")

NANO = 100_000_000
NANO_TON = 1_000_000_000
SELLER_FRIENDLY = "EQAmTxW2puinZ_TBqIF9NKc-G3ty7IQ7yejHNMJvcDQzQnAK"


def _ledger_sum_nano(session, wallet_id: str) -> int:
    """Формула сверки из admin_economy: SUM(credit) - SUM(debit)."""
    from app.models import WalletTransaction

    rows = session.scalars(
        select(WalletTransaction).where(WalletTransaction.wallet_id == wallet_id)
    ).all()
    total = 0
    for row in rows:
        amount = row.amount_nano if row.amount_nano is not None else 0
        if row.transaction_type == "credit":
            total += amount
        elif row.transaction_type == "debit":
            total -= amount
    return total


class TradeRestrictionsAndLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        from app import trade_service

        self.trade_service = trade_service

        self._temporary_directory = tempfile.TemporaryDirectory()
        self.database_path = Path(self._temporary_directory.name) / "test.db"
        database_url = f"sqlite:///{self.database_path}"

        environment = os.environ.copy()
        environment["DATABASE_URL"] = database_url
        subprocess.run(
            [
                sys.executable,
                "-m",
                "alembic",
                "-c",
                str(BACKEND_ROOT / "alembic.ini"),
                "upgrade",
                "head",
            ],
            cwd=BACKEND_ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )

        self.engine = create_engine(
            database_url, connect_args={"check_same_thread": False}
        )

        @event.listens_for(self.engine, "connect")
        def _fk(dbapi_connection, _record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        self.SessionLocal = sessionmaker(
            bind=self.engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
        self._patches = [
            patch("app.db.SessionLocal", self.SessionLocal),
            patch.object(self.trade_service, "SessionLocal", self.SessionLocal),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()
        self.engine.dispose()
        self._temporary_directory.cleanup()

    # --- хелперы ---------------------------------------------------------

    def _make_player(self, session, *, with_ton: bool = True) -> str:
        from app.models import GamePlayer, TonWallet

        player_id = f"tr-{uuid.uuid4().hex[:12]}"
        session.add(
            GamePlayer(
                id=player_id,
                display_name="Trade test",
                auth_provider="demo",
                external_id=f"test-trade-{uuid.uuid4().hex}",
                status="active",
            )
        )
        session.flush()
        if with_ton:
            session.add(
                TonWallet(
                    id=f"ton-wallet-{uuid.uuid4().hex[:12]}",
                    player_id=player_id,
                    address=SELLER_FRIENDLY,
                    status="active",
                )
            )
            session.flush()
        return player_id

    def _give_root_with_ledger(self, session, player_id: str, amount_nano: int) -> str:
        """Выдать ROOT так, чтобы ledger и баланс совпадали."""
        from app.models import Wallet, WalletTransaction
        from app.mission_engine import _new_id

        wallet = session.scalar(
            select(Wallet).where(
                Wallet.player_id == player_id, Wallet.currency == "ROOT"
            )
        )
        if wallet is None:
            wallet = Wallet(
                id=f"wallet-{uuid.uuid4().hex[:12]}",
                player_id=player_id,
                currency="ROOT",
                available_balance=0,
                locked_balance=0,
                available_balance_nano=0,
                locked_balance_nano=0,
            )
            session.add(wallet)
        wallet.available_balance_nano = amount_nano
        wallet.available_balance = amount_nano // NANO
        if amount_nano:
            session.add(
                WalletTransaction(
                    id=_new_id("wallet-transaction"),
                    wallet_id=wallet.id,
                    amount=amount_nano // NANO,
                    amount_nano=amount_nano,
                    balance_after=wallet.available_balance,
                    balance_after_nano=wallet.available_balance_nano,
                    transaction_type="credit",
                    reason="Test seed",
                    reference_type="test_seed",
                    reference_id=player_id,
                    metadata_json={},
                )
            )
        session.flush()
        return wallet.id

    def _enable_trade(self, session) -> None:
        from app.models import SystemSetting

        for key, value in (
            ("trade.enabled", True),
            ("trade.gas_fee_percent", 0),
            ("trade.max_open_offers", 20),
            ("trade.min_amount_root", 1),
            ("trade.max_amount_root", 100000),
            ("trade.offer_ttl_hours", 24),
        ):
            setting = session.get(SystemSetting, key)
            if setting is not None:
                setting.value_json = value
            else:
                session.add(
                    SystemSetting(
                        key=key,
                        value_json=value,
                        value_type="boolean" if isinstance(value, bool) else "integer",
                        category="trade",
                        title=key,
                        status="active",
                    )
                )
        session.commit()

    def _restrict(self, session, player_id: str, restriction_type: str) -> None:
        from app.models import AdminUser, PlayerRestriction
        from app.mission_engine import _new_id

        admin = session.get(AdminUser, "admin-1")
        if admin is None:
            admin = AdminUser(
                id="admin-1",
                username="admin",
                password_hash="x" * 32,
                role="super_admin",
                is_super_admin=True,
                is_active=True,
            )
            session.add(admin)
            session.flush()
        session.add(
            PlayerRestriction(
                id=_new_id("player-restriction"),
                player_id=player_id,
                restriction_type=restriction_type,
                status="active",
                reason="regression test",
                admin_id=admin.id,
            )
        )
        session.commit()

    # --- P1-1: ограничения ----------------------------------------------

    def test_restricted_seller_cannot_create_offer(self) -> None:
        from app.mission_engine import MissionEngineError

        with self.SessionLocal() as session:
            seller = self._make_player(session)
            self._give_root_with_ledger(session, seller, 500 * NANO)
            self._enable_trade(session)
            self._restrict(session, seller, "transfer_restricted")

        with self.assertRaises(MissionEngineError):
            self.trade_service.create_offer(seller, 100 * NANO, 2 * NANO_TON)

        # С заявкой withdrawal_restricted — тоже блок.
        with self.SessionLocal() as session:
            self._restrict(session, seller, "withdrawal_restricted")
        with self.assertRaises(MissionEngineError):
            self.trade_service.create_offer(seller, 100 * NANO, 2 * NANO_TON)

    def test_restricted_buyer_cannot_reserve_offer(self) -> None:
        from app.mission_engine import MissionEngineError

        with self.SessionLocal() as session:
            seller = self._make_player(session)
            buyer = self._make_player(session, with_ton=False)
            self._give_root_with_ledger(session, seller, 500 * NANO)
            self._enable_trade(session)

        offer = self.trade_service.create_offer(seller, 100 * NANO, 2 * NANO_TON)

        with self.SessionLocal() as session:
            self._restrict(session, buyer, "payment_restricted")

        with self.assertRaises(MissionEngineError):
            self.trade_service.reserve_offer(offer["code"], buyer)

    # --- P1-2: ledger vs баланс ------------------------------------------

    def test_ledger_matches_balance_after_completed_sale(self) -> None:
        with self.SessionLocal() as session:
            seller = self._make_player(session)
            buyer = self._make_player(session, with_ton=False)
            seller_wallet_id = self._give_root_with_ledger(session, seller, 500 * NANO)
            buyer_wallet_id = self._give_root_with_ledger(session, buyer, 0)
            self._enable_trade(session)

        offer = self.trade_service.create_offer(seller, 100 * NANO, 2 * NANO_TON)
        self.trade_service.reserve_offer(offer["code"], buyer)

        fake = {
            "ok": True,
            "reason": None,
            "txHash": "a" * 64,
            "amountNano": 2 * NANO_TON,
            "fromAddress": SELLER_FRIENDLY,
            "comment": offer["code"],
        }
        with patch.object(
            self.trade_service, "verify_payment_sync", return_value=fake
        ):
            result = self.trade_service.submit_payment(
                offer["code"], buyer, "a" * 64
            )
        self.assertEqual(result["status"], "completed")

        with self.SessionLocal() as session:
            from app.models import Wallet

            seller_wallet = session.get(Wallet, seller_wallet_id)
            buyer_wallet = session.get(Wallet, buyer_wallet_id)

            self.assertEqual(seller_wallet.available_balance_nano, 400 * NANO)
            self.assertEqual(seller_wallet.locked_balance_nano, 0)
            self.assertEqual(buyer_wallet.available_balance_nano, 100 * NANO)

            # ledger == баланс
            self.assertEqual(
                _ledger_sum_nano(session, seller_wallet_id),
                seller_wallet.available_balance_nano,
                "ledger продавца разошёлся с балансом после продажи",
            )
            self.assertEqual(
                _ledger_sum_nano(session, buyer_wallet_id),
                buyer_wallet.available_balance_nano,
                "ledger покупателя разошёлся с балансом после покупки",
            )

    def test_ledger_matches_balance_after_cancelled_offer(self) -> None:
        with self.SessionLocal() as session:
            seller = self._make_player(session)
            seller_wallet_id = self._give_root_with_ledger(session, seller, 500 * NANO)
            self._enable_trade(session)

        offer = self.trade_service.create_offer(seller, 100 * NANO, 2 * NANO_TON)
        self.trade_service.cancel_offer(offer["code"], seller)

        with self.SessionLocal() as session:
            from app.models import Wallet

            wallet = session.get(Wallet, seller_wallet_id)
            self.assertEqual(wallet.available_balance_nano, 500 * NANO)
            self.assertEqual(wallet.locked_balance_nano, 0)
            self.assertEqual(
                _ledger_sum_nano(session, seller_wallet_id),
                wallet.available_balance_nano,
                "ledger продавца разошёлся с балансом после отмены",
            )


if __name__ == "__main__":
    unittest.main()
