"""Регрессия: продавец не должен отменить заявку, пока покупатель платит.

Сценарий дыры (найден 10.12.2026 при подготовке интерфейса):

  1. Продавец выставил 100 ROOT -> locked=100, available=400.
  2. Покупатель занял заявку и УЖЕ отправил TON на адрес продавца.
  3. Продавец отменяет заявку -> ROOT возвращается: locked=0, available=500.
     Деньги покупателя при этом остаются у продавца: он получил и TON,
     и ROOT обратно.
  4. Покупатель сообщает об оплате -> submit_payment находит платёж в сети,
     видит status=cancelled (не completed) и продолжает:
       locked = 0 - 100 = -100  (заморозка уходит в минус)
       покупателю начисляется 100 ROOT из воздуха.

Итог: продавец с TON и полным балансом, покупатель с ROOT, которого не было.
Повторение даёт неограниченную эмиссию.

Правильное поведение:
  * cancel_offer запрещён, пока status=reserved (идёт оплата);
  * submit_payment начисляет ROOT только если заявка всё ещё reserved
    за этим покупателем.
"""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from sqlalchemy import select

from app.models import TradeOffer
from tests.test_trade_service import NANO, NANO_TON, TradeTestCase


class TradeEscrowRaceTests(TradeTestCase):
    """Отмена во время оплаты и завершение по отменённой заявке."""

    def _setup_offer_and_buyer(self):
        """Продавец с 500 ROOT, покупатель, заявка на 100 ROOT за 2 TON."""
        with self.SessionLocal() as session:
            seller = self._make_player(session)
            buyer = self._make_player(session, with_ton=False)
            self._give_root(session, seller, 500 * NANO)
            self._enable_trade(session)
            session.commit()

        offer = self.trade_service.create_offer(
            seller, 100 * NANO, 2 * NANO_TON
        )
        return seller, buyer, offer

    def _force_reserve_expired(self, code: str) -> None:
        """Сдвинуть срок резерва в прошлое (имитация истечения)."""
        with self.SessionLocal() as session:
            row = session.scalar(
                select(TradeOffer).where(TradeOffer.code == code)
            )
            row.reserved_until = datetime.now(timezone.utc) - timedelta(hours=1)
            session.commit()

    def test_cancel_forbidden_while_reserved(self) -> None:
        """Пока покупатель платит, продавец не может отменить заявку."""
        seller, buyer, offer = self._setup_offer_and_buyer()
        self.trade_service.reserve_offer(offer["code"], buyer)

        with self.assertRaises(Exception) as ctx:
            self.trade_service.cancel_offer(offer["code"], seller)
        # MissionEngineError с 409: заявка в резерве.
        self.assertEqual(getattr(ctx.exception, "status_code", None), 409)

        # ROOT остаётся в эскроу — покупатель ещё может оплатить.
        with self.SessionLocal() as session:
            wallet = self._wallet(session, seller)
            self.assertEqual(wallet.locked_balance_nano, 100 * NANO)
            self.assertEqual(wallet.available_balance_nano, 400 * NANO)

    def test_payment_after_cancel_does_not_mint(self) -> None:
        """Оплата по отменённой заявке не создаёт ROOT из воздуха.

        Резерв истекает, продавец отменяет заявку, ROOT возвращается. После
        этого покупатель предъявляет платёж: начисления быть не должно, иначе
        заморозка уйдёт в минус, а покупатель получит ROOT из ничего.
        """
        seller, buyer, offer = self._setup_offer_and_buyer()
        self.trade_service.reserve_offer(offer["code"], buyer)

        self._force_reserve_expired(offer["code"])
        self.trade_service.expire_stale()
        self.trade_service.cancel_offer(offer["code"], seller)

        with self.SessionLocal() as session:
            wallet = self._wallet(session, seller)
            self.assertEqual(wallet.locked_balance_nano, 0)
            self.assertEqual(wallet.available_balance_nano, 500 * NANO)

        # Покупатель предъявляет платёж по уже отменённой заявке.
        fake = {
            "ok": True,
            "reason": None,
            "txHash": "f" * 64,
            "amountNano": 2 * NANO_TON,
            "fromAddress": "0:" + "a" * 64,
            "comment": offer["code"],
        }
        with patch.object(
            self.trade_service, "verify_payment_sync", return_value=fake
        ):
            result = self.trade_service.submit_payment(
                offer["code"], buyer, "f" * 64
            )

        # Заявка закрыта — начисления быть не должно.
        self.assertIn(result["status"], ("rejected", "pending"))

        with self.SessionLocal() as session:
            seller_wallet = self._wallet(session, seller)
            buyer_wallet = self._wallet(session, buyer)
            # Главное: заморозка не ушла в минус, покупатель ничего не получил.
            self.assertEqual(seller_wallet.locked_balance_nano, 0)
            self.assertEqual(seller_wallet.available_balance_nano, 500 * NANO)
            self.assertEqual(
                buyer_wallet.available_balance_nano if buyer_wallet else 0, 0
            )

    def test_payment_requires_active_reservation(self) -> None:
        """Платёж принимается только от покупателя, держащего резерв."""
        seller, buyer, offer = self._setup_offer_and_buyer()
        self.trade_service.reserve_offer(offer["code"], buyer)

        # Резерв истёк, но заявка снова open и никем не занята.
        self._force_reserve_expired(offer["code"])
        self.trade_service.expire_stale()

        fake = {
            "ok": True,
            "reason": None,
            "txHash": "e" * 64,
            "amountNano": 2 * NANO_TON,
            "fromAddress": "0:" + "b" * 64,
            "comment": offer["code"],
        }
        with patch.object(
            self.trade_service, "verify_payment_sync", return_value=fake
        ):
            result = self.trade_service.submit_payment(
                offer["code"], buyer, "e" * 64
            )

        self.assertIn(result["status"], ("rejected", "pending"))
        with self.SessionLocal() as session:
            wallet = self._wallet(session, seller)
            self.assertEqual(wallet.locked_balance_nano, 100 * NANO)


if __name__ == "__main__":
    unittest.main()