"""P2P-торговля ROOT: эскроу, резерв, проверка платежа, отмена.

Инфраструктура — по образцу test_withdrawal_service: на каждый тест свежая
disposable SQLite с alembic upgrade head, SessionLocal патчится на неё.

Покрывает:
  1. test_create_offer_escrows — ROOT уходит в locked, проводка записана;
  2. test_create_offer_errors — нет TON-кошелька, мало ROOT, торговля выкл.;
  3. test_reserve_offer — open→reserved, второй покупатель получает 409,
     свою покупку купить нельзя;
  4. test_cancel_refunds — отмена возвращает ROOT из эскроу;
  5. test_expire_refunds — истёкшая заявка возвращает ROOT;
  6. test_payment_success — проверка платежа прошла, ROOT у покупателя,
     заявка completed, статистика выросла;
  7. test_payment_rejected — неверная сумма -> rejected, ROOT не двигается;
  8. test_payment_duplicate_hash — один перевод нельзя предъявить дважды;
  9. test_comment_parsing — комментарий из raw_body, адреса в raw-форме;
 10. test_trade_codes — генерация, нормализация, валидация кодов.
"""

from __future__ import annotations

import base64
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from pytoniq_core import begin_cell

from app.mission_engine import MissionEngineError
from app.models import (
    GamePlayer,
    SystemSetting,
    TonWallet,
    TradeDeal,
    TradeOffer,
    TradeStats,
    Wallet,
    WalletTransaction,
)
import app.trade_service as trade_service
from app.trade_codes import (
    generate_trade_code,
    is_valid_trade_code,
    normalize_trade_code,
)
from app.trade_payment import (
    REASON_AMOUNT_MISMATCH,
    _comment_from_body,
    _evaluate,
    to_raw_address,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPOSITORY_ROOT / "backend"

NANO = 100_000_000
NANO_TON = 1_000_000_000

# Адрес продавца для тестов (валидный mainnet-адрес в raw-форме).
SELLER_RAW = (
    "0:264f15b6a6e8a767f4c1a8817d34a73e1b7b72ec843bc9e8c734c26f70343342"
)
SELLER_FRIENDLY = (
    "EQAmTxW2puinZ_TBqIF9NKc-G3ty7IQ7yejHNMJvcDQzQnAK"
)


def _text_comment_body(text: str) -> str:
    """BOC с текстовым комментарием (op=0 + UTF-8), как в реальном переводе.

    Важно: store_string, а НЕ store_snake_string. Комментарий в TON — это
    просто 32 нулевых бита и следом сырые байты UTF-8, без префикса длины.
    """
    cell = begin_cell().store_uint(0, 32).store_string(text).end_cell()
    return base64.b64encode(cell.to_boc()).decode()


class TradeTestCase(unittest.TestCase):
    """База: свежая БД на тест, хелперы для игроков и настроек."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.trade_service = trade_service

    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory(
            prefix="chimera-trade-tests-"
        )
        self.database_path = (
            Path(self._temporary_directory.name) / "trade.sqlite3"
        )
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
            patch.object(
                self.trade_service, "SessionLocal", self.SessionLocal
            ),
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
        player_id = f"trade-player-{uuid.uuid4().hex[:12]}"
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

    def _give_root(self, session, player_id: str, amount_nano: int) -> None:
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
        session.flush()

    def _set_setting(self, session, key: str, value, value_type: str) -> None:
        """Записать настройку: обновить существующую (seed) или создать.

        Ключи trade.* приходят из seed-миграции b2d5f8a3c7e1, поэтому
        вставка дубликата дала бы конфликт первичного ключа.
        """
        setting = session.get(SystemSetting, key)
        if setting is not None:
            setting.value_json = value
        else:
            session.add(
                SystemSetting(
                    key=key,
                    value_json=value,
                    value_type=value_type,
                    category="trade",
                    title=key,
                    status="active",
                )
            )
        session.flush()

    def _enable_trade(self, session) -> None:
        self._set_setting(session, "trade.enabled", True, "boolean")
        self._set_setting(session, "trade.reserve_minutes", 30, "integer")
        self._set_setting(session, "trade.offer_ttl_hours", 24, "integer")

    def _wallet(self, session, player_id: str) -> Wallet:
        return session.scalar(
            select(Wallet).where(
                Wallet.player_id == player_id, Wallet.currency == "ROOT"
            )
        )

    # --- тесты -----------------------------------------------------------

    def test_create_offer_escrows(self) -> None:
        """ROOT уходит в locked, доступное уменьшается, проводка записана."""
        with self.SessionLocal() as session:
            seller = self._make_player(session)
            self._give_root(session, seller, 500 * NANO)
            self._enable_trade(session)
            session.commit()

        result = self.trade_service.create_offer(seller, 100 * NANO, 2 * NANO_TON)
        self.assertEqual(result["status"], "open")
        self.assertEqual(result["amountNano"], 100 * NANO)
        self.assertTrue(is_valid_trade_code(result["code"]))
        self.assertIn(result["code"], result["link"])

        with self.SessionLocal() as session:
            wallet = self._wallet(session, seller)
            self.assertEqual(wallet.available_balance_nano, 400 * NANO)
            self.assertEqual(wallet.locked_balance_nano, 100 * NANO)
            entries = session.scalars(
                select(WalletTransaction).where(
                    WalletTransaction.wallet_id == wallet.id,
                    WalletTransaction.reference_type == "trade_escrow_hold",
                )
            ).all()
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0].amount_nano, 100 * NANO)

    def test_create_offer_errors(self) -> None:
        """Нет TON-кошелька / мало ROOT / торговля выключена."""
        with self.SessionLocal() as session:
            no_ton = self._make_player(session, with_ton=False)
            self._give_root(session, no_ton, 500 * NANO)
            poor = self._make_player(session)
            self._give_root(session, poor, 10 * NANO)
            rich = self._make_player(session)
            self._give_root(session, rich, 500 * NANO)
            self._enable_trade(session)
            session.commit()

        with self.assertRaises(MissionEngineError) as ctx:
            self.trade_service.create_offer(no_ton, 100 * NANO, NANO_TON)
        self.assertEqual(ctx.exception.status_code, 409)

        with self.assertRaises(MissionEngineError) as ctx:
            self.trade_service.create_offer(poor, 100 * NANO, NANO_TON)
        self.assertEqual(ctx.exception.status_code, 409)

        # Выключаем торговлю и проверяем 403.
        with self.SessionLocal() as session:
            setting = session.get(SystemSetting, "trade.enabled")
            setting.value_json = False
            session.commit()
        with self.assertRaises(MissionEngineError) as ctx:
            self.trade_service.create_offer(rich, 100 * NANO, NANO_TON)
        self.assertEqual(ctx.exception.status_code, 403)

    def test_reserve_offer(self) -> None:
        """Первый покупатель занимает, второй получает 409."""
        with self.SessionLocal() as session:
            seller = self._make_player(session)
            buyer_one = self._make_player(session)
            buyer_two = self._make_player(session)
            self._give_root(session, seller, 500 * NANO)
            self._enable_trade(session)
            session.commit()

        offer = self.trade_service.create_offer(
            seller, 100 * NANO, 2 * NANO_TON
        )
        reserved = self.trade_service.reserve_offer(offer["code"], buyer_one)
        self.assertIn("dealId", reserved)
        self.assertEqual(reserved["comment"], offer["code"])

        with self.assertRaises(MissionEngineError) as ctx:
            self.trade_service.reserve_offer(offer["code"], buyer_two)
        self.assertEqual(ctx.exception.status_code, 409)

        # Продавец не может купить сам у себя.
        with self.assertRaises(MissionEngineError) as ctx:
            self.trade_service.reserve_offer(offer["code"], seller)
        self.assertEqual(ctx.exception.status_code, 409)

    def test_cancel_refunds(self) -> None:
        """Отмена возвращает ROOT из эскроу в доступное."""
        with self.SessionLocal() as session:
            seller = self._make_player(session)
            self._give_root(session, seller, 500 * NANO)
            self._enable_trade(session)
            session.commit()

        offer = self.trade_service.create_offer(
            seller, 100 * NANO, 2 * NANO_TON
        )
        self.trade_service.cancel_offer(offer["code"], seller)

        with self.SessionLocal() as session:
            wallet = self._wallet(session, seller)
            self.assertEqual(wallet.available_balance_nano, 500 * NANO)
            self.assertEqual(wallet.locked_balance_nano, 0)
            row = session.scalar(
                select(TradeOffer).where(TradeOffer.code == offer["code"])
            )
            self.assertEqual(row.status, "cancelled")

    def test_expire_refunds(self) -> None:
        """Истёкшая заявка возвращает ROOT и получает статус expired."""
        with self.SessionLocal() as session:
            seller = self._make_player(session)
            self._give_root(session, seller, 500 * NANO)
            self._enable_trade(session)
            session.commit()

        offer = self.trade_service.create_offer(
            seller, 100 * NANO, 2 * NANO_TON
        )
        # Сдвигаем срок в прошлое.
        with self.SessionLocal() as session:
            row = session.scalar(
                select(TradeOffer).where(TradeOffer.code == offer["code"])
            )
            row.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
            session.commit()

        result = self.trade_service.expire_stale()
        self.assertEqual(result["expiredOffers"], 1)

        with self.SessionLocal() as session:
            wallet = self._wallet(session, seller)
            self.assertEqual(wallet.available_balance_nano, 500 * NANO)
            self.assertEqual(wallet.locked_balance_nano, 0)

    def test_payment_success(self) -> None:
        """Проверка платежа прошла: ROOT у покупателя, заявка completed."""
        with self.SessionLocal() as session:
            seller = self._make_player(session)
            buyer = self._make_player(session, with_ton=False)
            self._give_root(session, seller, 500 * NANO)
            self._enable_trade(session)
            session.commit()

        offer = self.trade_service.create_offer(
            seller, 100 * NANO, 2 * NANO_TON
        )
        self.trade_service.reserve_offer(offer["code"], buyer)

        fake = {
            "ok": True,
            "reason": None,
            "txHash": "a" * 64,
            "amountNano": 2 * NANO_TON,
            "fromAddress": SELLER_RAW,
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
            seller_wallet = self._wallet(session, seller)
            buyer_wallet = self._wallet(session, buyer)
            self.assertEqual(seller_wallet.available_balance_nano, 400 * NANO)
            self.assertEqual(seller_wallet.locked_balance_nano, 0)
            self.assertEqual(buyer_wallet.available_balance_nano, 100 * NANO)

            row = session.scalar(
                select(TradeOffer).where(TradeOffer.code == offer["code"])
            )
            self.assertEqual(row.status, "completed")
            self.assertEqual(row.buyer_id, buyer)

            seller_stats = session.get(TradeStats, seller)
            self.assertEqual(seller_stats.sold_count, 1)
            buyer_stats = session.get(TradeStats, buyer)
            self.assertEqual(buyer_stats.bought_count, 1)

    def test_payment_rejected(self) -> None:
        """Неверная сумма: rejected, ROOT остаётся в эскроу."""
        with self.SessionLocal() as session:
            seller = self._make_player(session)
            buyer = self._make_player(session, with_ton=False)
            self._give_root(session, seller, 500 * NANO)
            self._enable_trade(session)
            session.commit()

        offer = self.trade_service.create_offer(
            seller, 100 * NANO, 2 * NANO_TON
        )
        self.trade_service.reserve_offer(offer["code"], buyer)

        fake = {
            "ok": False,
            "reason": REASON_AMOUNT_MISMATCH,
            "txHash": None,
            "amountNano": None,
            "fromAddress": None,
            "comment": None,
        }
        with patch.object(
            self.trade_service, "verify_payment_sync", return_value=fake
        ):
            result = self.trade_service.submit_payment(offer["code"], buyer, None)
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["reason"], REASON_AMOUNT_MISMATCH)

        with self.SessionLocal() as session:
            wallet = self._wallet(session, seller)
            self.assertEqual(wallet.locked_balance_nano, 100 * NANO)
            deal = session.scalar(
                select(TradeDeal).where(TradeDeal.buyer_id == buyer)
            )
            self.assertEqual(deal.status, "rejected")

    def test_payment_duplicate_hash(self) -> None:
        """Один и тот же перевод нельзя предъявить в двух заявках."""
        with self.SessionLocal() as session:
            seller = self._make_player(session)
            buyer = self._make_player(session, with_ton=False)
            self._give_root(session, seller, 500 * NANO)
            self._enable_trade(session)
            session.commit()

        shared_hash = "b" * 64
        fake = {
            "ok": True,
            "reason": None,
            "txHash": shared_hash,
            "amountNano": 2 * NANO_TON,
            "fromAddress": SELLER_RAW,
            "comment": "x",
        }

        first = self.trade_service.create_offer(
            seller, 100 * NANO, 2 * NANO_TON
        )
        self.trade_service.reserve_offer(first["code"], buyer)
        with patch.object(
            self.trade_service, "verify_payment_sync", return_value=fake
        ):
            result = self.trade_service.submit_payment(
                first["code"], buyer, shared_hash
            )
        self.assertEqual(result["status"], "completed")

        second = self.trade_service.create_offer(
            seller, 100 * NANO, 2 * NANO_TON
        )
        self.trade_service.reserve_offer(second["code"], buyer)
        with patch.object(
            self.trade_service, "verify_payment_sync", return_value=fake
        ):
            result = self.trade_service.submit_payment(
                second["code"], buyer, shared_hash
            )
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["reason"], "already_used")

        with self.SessionLocal() as session:
            buyer_wallet = self._wallet(session, buyer)
            # Второе зачисление не произошло.
            self.assertEqual(buyer_wallet.available_balance_nano, 100 * NANO)

    def test_comment_parsing(self) -> None:
        """Комментарий читается из raw_body, адреса сравниваются в raw-форме."""
        body = _text_comment_body("A7K3M9Q2XW4B")
        self.assertEqual(_comment_from_body(body), "A7K3M9Q2XW4B")

        # Не комментарий (op != 0) -> None.
        other = (
            begin_cell()
            .store_uint(0x178D4519, 32)
            .store_uint(1, 64)
            .end_cell()
        )
        self.assertIsNone(
            _comment_from_body(base64.b64encode(other.to_boc()).decode())
        )
        self.assertIsNone(_comment_from_body(None))
        self.assertIsNone(_comment_from_body("не-base64"))

        # Адрес: friendly и raw дают одну raw-форму.
        self.assertEqual(to_raw_address(SELLER_FRIENDLY), SELLER_RAW)
        self.assertIsNone(to_raw_address("мусор"))

    def test_evaluate_matches_payment(self) -> None:
        """_evaluate отбирает платёж по коду, сумме и времени."""
        now_ts = int(datetime.now(timezone.utc).timestamp())
        transactions = [
            {
                "hash": "c" * 64,
                "success": True,
                "utime": now_ts,
                "in_msg": {
                    "bounced": False,
                    "value": str(2 * NANO_TON),
                    "destination": {"address": SELLER_RAW},
                    "source": {"address": "0:" + "d" * 64},
                    "raw_body": _text_comment_body("A7K3M9Q2XW4B"),
                },
            }
        ]
        result = _evaluate(
            transactions,
            seller_raw=SELLER_RAW,
            expected_nano=2 * NANO_TON,
            code="A7K3M9Q2XW4B",
            not_before_ts=now_ts - 60,
            tx_hash=None,
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["txHash"], "c" * 64)

        # Меньше нужной суммы -> отказ.
        transactions[0]["in_msg"]["value"] = str(NANO_TON)
        result = _evaluate(
            transactions,
            seller_raw=SELLER_RAW,
            expected_nano=2 * NANO_TON,
            code="A7K3M9Q2XW4B",
            not_before_ts=now_ts - 60,
            tx_hash=None,
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], REASON_AMOUNT_MISMATCH)

        # Чужой код -> не находим.
        transactions[0]["in_msg"]["value"] = str(2 * NANO_TON)
        result = _evaluate(
            transactions,
            seller_raw=SELLER_RAW,
            expected_nano=2 * NANO_TON,
            code="ZZZZZZZZZZZZ",
            not_before_ts=now_ts - 60,
            tx_hash=None,
        )
        self.assertFalse(result["ok"])

    def test_trade_codes(self) -> None:
        """Коды: длина, алфавит, нормализация."""
        code = generate_trade_code()
        self.assertEqual(len(code), 12)
        self.assertTrue(is_valid_trade_code(code))
        self.assertTrue(is_valid_trade_code(code.lower()))
        self.assertTrue(is_valid_trade_code(f"{code[:4]}-{code[4:8]}-{code[8:]}"))
        self.assertFalse(is_valid_trade_code("короткий"))
        self.assertFalse(is_valid_trade_code(None))
        self.assertEqual(normalize_trade_code(" a7k3 m9q2-xw4b "), "A7K3M9Q2XW4B")


if __name__ == "__main__":
    unittest.main()