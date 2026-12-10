"""Окно поиска платежа: повторный резерв не должен отрезать уже сделанный платёж.

Сценарий, который ломался:
  1. Покупатель зарезервировал заявку и заплатил.
  2. Резерв истёк (30 минут), таймер закрыл сделку, заявка снова open.
  3. Покупатель вернулся и зарезервировал снова — новая сделка.
  4. Нажал «Я оплатил» — проверка искала переводы после времени НОВОЙ сделки,
     а платёж был раньше. «Не найден».

Итог был такой: деньги у продавца, ROOT в эскроу, покупатель доказать не
может, разбор только руками через БД.

Проверяем: not_before, который доходит до проверки платежа, не позже момента
первой оплаты.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("APP_ENV", "test")

BACKEND = Path(__file__).resolve().parent.parent
NANO = 100_000_000
NANO_TON = 1_000_000_000
SELLER_TON = "EQAmTxW2puinZ_TBqIF9NKc-G3ty7IQ7yejHNMJvcDQzQnAK"
SELLER = "player-window-seller"
BUYER = "player-window-buyer"


def _setup_db():
    directory = tempfile.mkdtemp(prefix="trade-window-")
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


def _as_utc(value: datetime | None) -> datetime | None:
    """SQLite отдаёт naive datetime — считаем его UTC, как и сервис."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


class PaymentWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.Session = _setup_db()

    def setUp(self) -> None:
        from app.models import (
            GamePlayer,
            SystemSetting,
            TonWallet,
            TradeDeal,
            TradeOffer,
            Wallet,
        )

        session = self.Session()
        try:
            for model in (TradeDeal, TradeOffer, Wallet, TonWallet):
                session.query(model).delete()
            for player_id in (SELLER, BUYER):
                existing = session.get(GamePlayer, player_id)
                if existing is not None:
                    session.delete(existing)
            session.commit()

            session.add(
                GamePlayer(
                    id=SELLER,
                    display_name="Продавец",
                    auth_provider="demo",
                    external_id="win-seller",
                    status="active",
                )
            )
            session.add(
                GamePlayer(
                    id=BUYER,
                    display_name="Покупатель",
                    auth_provider="demo",
                    external_id="win-buyer",
                    status="active",
                )
            )
            session.flush()
            session.add(
                TonWallet(
                    id="ton-window-seller",
                    player_id=SELLER,
                    address=SELLER_TON,
                    status="active",
                )
            )
            session.add(
                Wallet(
                    id="wallet-window-seller",
                    player_id=SELLER,
                    currency="ROOT",
                    available_balance=500,
                    locked_balance=0,
                    available_balance_nano=500 * NANO,
                    locked_balance_nano=0,
                )
            )
            for key, value in (
                ("trade.enabled", True),
                ("trade.gas_fee_percent", 0),
                ("trade.reserve_minutes", 30),
            ):
                setting = session.get(SystemSetting, key)
                if setting is not None:
                    setting.value_json = value
            session.commit()
        finally:
            session.close()

    def _make_offer_paid_and_expired(self) -> tuple[str, datetime]:
        """Заявка, резерв, «оплата час назад», затем истечение резерва."""
        from sqlalchemy import select

        import app.trade_service as trade_service
        from app.models import TradeDeal, TradeOffer

        offer = trade_service.create_offer(
            SELLER, 100 * NANO, int(2.5 * NANO_TON)
        )
        code = offer["code"]
        trade_service.reserve_offer(code, BUYER)

        # Время оплаты — час назад, до истечения резерва.
        paid_at = datetime.now(timezone.utc) - timedelta(hours=1)

        with self.Session.begin() as session:
            target = session.scalar(
                select(TradeOffer).where(TradeOffer.code == code)
            )
            target.reserved_until = datetime.now(timezone.utc) - timedelta(
                minutes=5
            )
            deal = session.scalar(
                select(TradeDeal).where(TradeDeal.buyer_id == BUYER)
            )
            deal.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
            deal.created_at = paid_at

        trade_service.expire_stale()
        return code, paid_at

    def _capture_not_before(self, code: str) -> datetime | None:
        """Перехватить not_before, который дойдёт до проверки платежа."""
        import app.trade_service as trade_service

        captured: dict[str, datetime] = {}
        original = trade_service.verify_payment_sync

        def fake_verify(
            *, seller_address, expected_nano, code, not_before, tx_hash
        ):
            captured["not_before"] = not_before
            return {
                "ok": False,
                "reason": "not_found",
                "txHash": None,
                "amountNano": None,
                "fromAddress": None,
            }

        trade_service.verify_payment_sync = fake_verify
        try:
            trade_service.submit_payment(code, BUYER, None)
        finally:
            trade_service.verify_payment_sync = original
        return captured.get("not_before")

    def test_rereverse_keeps_earlier_payment_visible(self) -> None:
        """Повторный резерв не отрезает платёж, сделанный до истечения."""
        import app.trade_service as trade_service

        code, paid_at = self._make_offer_paid_and_expired()
        # Покупатель вернулся и зарезервировал снова.
        trade_service.reserve_offer(code, BUYER)

        not_before = self._capture_not_before(code)
        self.assertIsNotNone(not_before)

        nb = _as_utc(not_before)
        paid = _as_utc(paid_at)
        # Главное: окно поиска не позже момента оплаты, иначе платёж
        # «не найден» и покупатель не получит ROOT.
        self.assertLessEqual(
            nb,
            paid,
            msg=(
                f"окно поиска ({nb}) позже оплаты ({paid}) — "
                "платёж покупателя не будет найден"
            ),
        )

    def test_window_starts_at_earliest_attempt(self) -> None:
        """not_before равен самой ранней сделке покупателя по заявке."""
        from sqlalchemy import func, select

        import app.trade_service as trade_service
        from app.models import TradeDeal

        code, _paid_at = self._make_offer_paid_and_expired()
        trade_service.reserve_offer(code, BUYER)

        not_before = self._capture_not_before(code)
        with self.Session() as session:
            earliest = session.scalar(select(func.min(TradeDeal.created_at)))

        self.assertEqual(_as_utc(not_before), _as_utc(earliest))

    def test_window_does_not_leak_across_offers(self) -> None:
        """Окно привязано к заявке: платёж по другому лоту не подставится.

        Иначе покупатель мог бы предъявить старый перевод по другой заявке.
        Проверка платежа дополнительно требует совпадения кода в комментарии,
        но и окно не должно уезжать в прошлое.
        """
        from sqlalchemy import select

        import app.trade_service as trade_service
        from app.models import TradeDeal, TradeOffer

        # Первая заявка: покупатель платил, резерв истёк.
        self._make_offer_paid_and_expired()

        # Вторая заявка: другой лот, покупатель резервирует впервые.
        offer_two = trade_service.create_offer(
            SELLER, 10 * NANO, int(0.5 * NANO_TON)
        )
        trade_service.reserve_offer(offer_two["code"], BUYER)

        not_before = self._capture_not_before(offer_two["code"])

        with self.Session() as session:
            offer_row = session.scalar(
                select(TradeOffer).where(TradeOffer.code == offer_two["code"])
            )
            deal = session.scalar(
                select(TradeDeal).where(TradeDeal.offer_id == offer_row.id)
            )
            second_created = _as_utc(deal.created_at)

        self.assertGreaterEqual(
            _as_utc(not_before),
            second_created - timedelta(seconds=1),
            msg="окно второй заявки не должно уходить к платежу по первой",
        )


if __name__ == "__main__":
    unittest.main()