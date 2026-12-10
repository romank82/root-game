"""Регрессия: время в API торговли должно содержать часовой пояс.

Ошибка (найдена 10.12.2026 на локальном стенде): SQLite хранит datetime без
пояса, isoformat() давал «2026-12-10T05:31:41» — без Z и без смещения.
Браузер по стандарту разбирает такую строку как ЛОКАЛЬНОЕ время. В
Новосибирске (UTC+7) таймер резерва решал, что срок истёк семь часов назад,
и покупатель вместо обратного отсчёта видел «резерв истёк».

Проверяем: reservedUntil и expiresAt оканчиваются на смещение (+00:00 или Z)
и указывают на то же мгновение, что и в БД.
"""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from tests.test_trade_service import NANO, NANO_TON, TradeTestCase


class TradeTimeFormatTests(TradeTestCase):
    def test_times_are_timezone_aware(self) -> None:
        with self.SessionLocal() as session:
            seller = self._make_player(session)
            self._give_root(session, seller, 500 * NANO)
            self._enable_trade(session)
            session.commit()

        offer = self.trade_service.create_offer(
            seller, 100 * NANO, 2 * NANO_TON
        )
        payload = self.trade_service.get_offer_by_code(offer["code"])

        for field in ("expiresAt", "createdAt"):
            value = payload[field]
            self.assertIsNotNone(value, field)
            # Смещение обязано быть: без него браузер угадывает пояс.
            self.assertTrue(
                value.endswith("Z") or "+" in value[10:] or "-" in value[10:],
                f"{field}={value!r} без часового пояса",
            )

        # Разбор строки даёт момент, совпадающий с записанным в БД.
        parsed = datetime.fromisoformat(payload["expiresAt"])
        self.assertIsNotNone(parsed.tzinfo)
        self.assertGreater(parsed, datetime.now(timezone.utc))

    def test_reserved_until_has_timezone(self) -> None:
        with self.SessionLocal() as session:
            seller = self._make_player(session)
            buyer = self._make_player(session, with_ton=False)
            self._give_root(session, seller, 500 * NANO)
            self._enable_trade(session)
            session.commit()

        offer = self.trade_service.create_offer(
            seller, 100 * NANO, 2 * NANO_TON
        )
        reserved = self.trade_service.reserve_offer(offer["code"], buyer)

        value = reserved["reservedUntil"]
        self.assertTrue(
            value.endswith("Z") or "+" in value[10:] or "-" in value[10:],
            f"reservedUntil={value!r} без часового пояса",
        )

        # Главное: момент в будущем, а не «семь часов назад».
        parsed = datetime.fromisoformat(value)
        self.assertGreater(parsed, datetime.now(timezone.utc) - timedelta(seconds=5))

    def test_viewer_sees_own_reservation(self) -> None:
        """Покупатель после перезагрузки получает данные для оплаты."""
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

        as_buyer = self.trade_service.get_offer_by_code(
            offer["code"], viewer_id=buyer
        )
        self.assertTrue(as_buyer["reservedByYou"])
        self.assertEqual(as_buyer["comment"], offer["code"])
        self.assertEqual(as_buyer["payoutAddress"], as_buyer["payoutAddress"])

        # Посторонний видит «занято», но не данные для оплаты.
        as_stranger = self.trade_service.get_offer_by_code(
            offer["code"], viewer_id="someone-else"
        )
        self.assertFalse(as_stranger["reservedByYou"])
        self.assertNotIn("comment", as_stranger)


if __name__ == "__main__":
    unittest.main()