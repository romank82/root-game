"""Доска заявок: только открытые, честная цена за ROOT, поиск.

Доска публичная — ошибки видны всем, поэтому проверяем то, что легко
сломать незаметно:

  * зарезервированная заявка не попадает на доску (иначе второй покупатель
    получит 409 и решит, что сайт сломан);
  * истёкшая по сроку не попадает, даже если таймер ещё не прошёл;
  * цена за ROOT считается правильно (тут была ошибка в 10^8 раз);
  * поиск работает без учёта регистра, включая кириллицу;
  * при выключенной торговле доска пуста;
  * пагинация не повторяет заявки.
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


def _setup_db():
    directory = tempfile.mkdtemp(prefix="trade-board-")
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

    # `app.trade_board` делает `from app.db import SessionLocal` на уровне
    # модуля, поэтому переприсваивание `app.db.SessionLocal` его НЕ
    # затрагивает: модуль уже был импортирован (PricePerRootTests выше по
    # файлу импортирует app.trade_board раньше, чем отработал этот setup).
    # Без этой строки доска читала настоящую dev-БД (backend/chimera.db),
    # где нет ни trade_offers, ни настроек trade.*, и возвращала пустую
    # доску — 9 тестов падали, а проверки доски (сортировка, поиск,
    # пагинация, утечка внутренних id) фактически не работали.
    import app.trade_board as trade_board

    trade_board.SessionLocal = Session
    return Session


class PricePerRootTests(unittest.TestCase):
    """Арифметика цены за ROOT — без базы."""

    def test_hundred_root_for_two_and_half_ton(self) -> None:
        from app.trade_board import _price_per_root

        # 100 ROOT за 2.5 TON = 0.025 TON за ROOT.
        self.assertAlmostEqual(
            _price_per_root(2_500_000_000, 100 * NANO), 0.025, places=8
        )

    def test_five_hundred_root_for_five_ton(self) -> None:
        from app.trade_board import _price_per_root

        # 500 ROOT за 5 TON = 0.01 TON за ROOT (дешевле при большем лоте).
        self.assertAlmostEqual(
            _price_per_root(5_000_000_000, 500 * NANO), 0.01, places=8
        )

    def test_one_root_for_ten_ton(self) -> None:
        from app.trade_board import _price_per_root

        self.assertAlmostEqual(
            _price_per_root(10 * NANO_TON, 1 * NANO), 10.0, places=8
        )

    def test_zero_amount_is_none(self) -> None:
        from app.trade_board import _price_per_root

        # Делить на ноль нельзя: пусть будет None, а не исключение на доске.
        self.assertIsNone(_price_per_root(100, 0))


class BoardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.Session = _setup_db()

    def setUp(self) -> None:
        from app.models import (
            GamePlayer,
            SystemSetting,
            TonWallet,
            TradeOffer,
            Wallet,
        )

        session = self.Session()
        try:
            for model in (TradeOffer, Wallet, TonWallet):
                session.query(model).delete()
            for player_id in (
                "board-alice",
                "board-bob",
                "board-buyer",
            ):
                existing = session.get(GamePlayer, player_id)
                if existing is not None:
                    session.delete(existing)
            session.commit()

            session.add(
                GamePlayer(
                    id="board-alice",
                    display_name="Алиса",
                    telegram_username="alice_tg",
                    auth_provider="demo",
                    external_id="board-alice",
                    status="active",
                )
            )
            session.add(
                GamePlayer(
                    id="board-bob",
                    display_name="Bob",
                    telegram_username="bob_tg",
                    auth_provider="demo",
                    external_id="board-bob",
                    status="active",
                )
            )
            # Покупатель: нельзя зарезервировать собственную заявку, поэтому
            # для проверки «reserved не на доске» нужен отдельный игрок.
            session.add(
                GamePlayer(
                    id="board-buyer",
                    display_name="Карина",
                    auth_provider="demo",
                    external_id="board-buyer",
                    status="active",
                )
            )
            session.flush()

            for index, player_id in enumerate(("board-alice", "board-bob")):
                session.add(
                    TonWallet(
                        id=f"ton-board-{index}",
                        player_id=player_id,
                        address=SELLER_TON,
                        status="active",
                    )
                )
                session.add(
                    Wallet(
                        id=f"wallet-board-{index}",
                        player_id=player_id,
                        currency="ROOT",
                        available_balance=2000,
                        locked_balance=0,
                        available_balance_nano=2000 * NANO,
                        locked_balance_nano=0,
                    )
                )
            for key, value in (
                ("trade.enabled", True),
                ("trade.gas_fee_percent", 0),
                ("trade.max_open_offers", 20),
            ):
                setting = session.get(SystemSetting, key)
                if setting is not None:
                    setting.value_json = value
            session.commit()
        finally:
            session.close()

    def _create(self, seller: str, amount: int, price: float) -> str:
        import app.trade_service as trade_service

        offer = trade_service.create_offer(
            seller, amount * NANO, int(price * NANO_TON)
        )
        return offer["code"]

    def test_only_open_offers(self) -> None:
        """Зарезервированная заявка не попадает на доску."""
        from app.trade_board import list_board

        cheap = self._create("board-alice", 100, 2.5)
        reserved = self._create("board-bob", 10, 0.5)

        import app.trade_service as trade_service

        trade_service.reserve_offer(reserved, "board-buyer")

        codes = {offer["code"] for offer in list_board()["offers"]}
        self.assertIn(cheap, codes)
        self.assertNotIn(reserved, codes)

    def test_expired_by_schedule_is_hidden(self) -> None:
        """Истёкшая по сроку не показывается, даже если таймер не прошёл."""
        from datetime import datetime, timedelta, timezone

        from sqlalchemy import select

        from app.models import TradeOffer
        from app.trade_board import list_board

        code = self._create("board-alice", 50, 1.0)
        # Сдвигаем срок в прошлое, таймер не запускаем.
        with self.Session.begin() as session:
            offer = session.scalar(
                select(TradeOffer).where(TradeOffer.code == code)
            )
            offer.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)

        codes = {item["code"] for item in list_board()["offers"]}
        self.assertNotIn(code, codes)

    def test_price_per_root_correct(self) -> None:
        """Цена за ROOT на доске совпадает с арифметикой."""
        from app.trade_board import list_board

        self._create("board-alice", 100, 2.5)
        offers = list_board()["offers"]
        self.assertTrue(offers)
        self.assertAlmostEqual(offers[0]["pricePerRoot"], 0.025, places=8)

    def test_sort_price_asc(self) -> None:
        """Дешёвые сверху: 500 за 5 TON (0.01) раньше, чем 100 за 2.5 (0.025)."""
        from app.trade_board import list_board

        expensive = self._create("board-alice", 100, 2.5)
        cheap = self._create("board-bob", 500, 5.0)

        codes = [offer["code"] for offer in list_board(sort="price_asc")["offers"]]
        self.assertLess(codes.index(cheap), codes.index(expensive))

    def test_sort_amount_desc(self) -> None:
        """Крупные лоты сверху."""
        from app.trade_board import list_board

        small = self._create("board-alice", 10, 0.5)
        big = self._create("board-bob", 500, 5.0)

        codes = [
            offer["code"] for offer in list_board(sort="amount_desc")["offers"]
        ]
        self.assertLess(codes.index(big), codes.index(small))

    def test_search_cyrillic_case_insensitive(self) -> None:
        """Поиск по кириллице без учёта регистра: «алиса» находит «Алиса»."""
        from app.trade_board import list_board

        alice = self._create("board-alice", 100, 2.5)
        bob = self._create("board-bob", 100, 2.5)

        result = list_board(query="алиса")
        codes = {offer["code"] for offer in result["offers"]}
        self.assertIn(alice, codes)
        self.assertNotIn(bob, codes)
        self.assertEqual(result["total"], 1)

    def test_search_by_telegram_username(self) -> None:
        """Поиск по телеграм-нику."""
        from app.trade_board import list_board

        bob = self._create("board-bob", 100, 2.5)
        codes = {offer["code"] for offer in list_board(query="bob")["offers"]}
        self.assertIn(bob, codes)

    def test_pagination_no_repeats(self) -> None:
        """Страницы не повторяют одну и ту же заявку."""
        from app.trade_board import list_board

        self._create("board-alice", 100, 2.5)
        self._create("board-bob", 200, 4.0)

        first = list_board(limit=1, offset=0)["offers"]
        second = list_board(limit=1, offset=1)["offers"]
        self.assertTrue(first)
        self.assertTrue(second)
        self.assertNotEqual(first[0]["code"], second[0]["code"])

    def test_disabled_board_is_empty(self) -> None:
        """При выключенной торговле доска пуста и говорит об этом."""
        from app.models import SystemSetting
        from app.trade_board import list_board

        self._create("board-alice", 100, 2.5)

        with self.Session.begin() as session:
            setting = session.get(SystemSetting, "trade.enabled")
            setting.value_json = False
        try:
            result = list_board()
            self.assertFalse(result["enabled"])
            self.assertEqual(result["offers"], [])
            self.assertEqual(result["total"], 0)
        finally:
            with self.Session.begin() as session:
                setting = session.get(SystemSetting, "trade.enabled")
                setting.value_json = True

    def test_no_internal_ids_leaked(self) -> None:
        """Наружу не уходят player_id и адрес кошелька продавца."""
        from app.trade_board import list_board

        self._create("board-alice", 100, 2.5)
        offers = list_board()["offers"]
        self.assertTrue(offers)
        serialized = str(offers[0])
        self.assertNotIn("board-alice", serialized)
        self.assertNotIn(SELLER_TON, serialized)

    def test_invalid_sort_falls_back(self) -> None:
        """Кривое имя сортировки не роняет доску."""
        from app.trade_board import SORT_NEWEST, list_board

        self._create("board-alice", 100, 2.5)
        result = list_board(sort="'; DROP TABLE trade_offers; --")
        self.assertEqual(result["sort"], SORT_NEWEST)
        self.assertTrue(result["offers"])

    def test_limit_is_capped(self) -> None:
        """limit больше MAX_LIMIT урезается, а не грузит всё подряд."""
        from app.trade_board import MAX_LIMIT, list_board

        result = list_board(limit=10_000)
        self.assertEqual(result["limit"], MAX_LIMIT)


if __name__ == "__main__":
    unittest.main()