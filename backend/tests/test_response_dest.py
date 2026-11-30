"""Тесты response_destination в теле transfer ROOT.

Зачем. Если в TEP-74 transfer указать response_destination = addr_none,
контракт оставляет остаток приложенных TON на jetton-кошельке получателя
навсегда: метода вывода TON в контракте нет. Замерено в testnet — три
перевода оставили 0.0976 TON при оплаченных 0.0506 на перевод.

Проверяем:
  1. сдача идёт на указанный адрес, а не теряется;
  2. без адреса тело остаётся валидным (addr_none) — обратная совместимость;
  3. поля стоят в порядке TEP-74 (иначе контракт прочитает адрес игрока как
     response-адрес и ROOT уйдут не туда);
  4. батч отдаёт адрес кошелька выплат фронтенду.
"""
from __future__ import annotations

import unittest
from unittest.mock import patch

from pytoniq_core import Address, Cell

from app.ton_service import JETTON_TRANSFER_OP, _jetton_transfer_body

OWNER_RAW = "0:2a0e945818d24b6b802a960a0b75364af45c02752d315f47304aeafc2ee4d1cf"
OWNER_FRIENDLY = "EQAqDpRYGNJLa4AqlgoLdTZK9FwCdS0xX0cwSur8LuTRz4R3"
PLAYER_RAW = "0:e2fa59da771d017b098c033efe86f7d2f352d1f3b234a2ea033122dc2c6e75ef"
QUERY_ID = 123456789


def parse_body(cell: Cell) -> dict:
    """Разобрать тело transfer обратно — проверка позиций полей."""
    s = cell.begin_parse()
    return {
        "op": s.load_uint(32),
        "queryId": s.load_uint(64),
        "amount": s.load_coins(),
        "destination": s.load_address(),
        "responseDest": s.load_address(),
        "customPayload": s.load_bit(),
        "forwardTon": s.load_coins(),
        "forwardPayload": s.load_bit(),
        "remainingBits": s.remaining_bits,
    }


class TestResponseDestination(unittest.TestCase):
    def test_response_dest_is_payout_wallet(self):
        body = _jetton_transfer_body(
            Address(PLAYER_RAW), 155_000_00000, QUERY_ID,
            response_dest=Address(OWNER_RAW),
        )
        parsed = parse_body(body)
        self.assertIsNotNone(parsed["responseDest"])
        self.assertEqual(
            parsed["responseDest"].to_str(is_user_friendly=False),
            OWNER_RAW,
        )

    def test_destination_is_player_not_payout(self):
        # Получатель ROOT — игрок, сдача — нам. Перепутать нельзя.
        body = _jetton_transfer_body(
            Address(PLAYER_RAW), 155_000_00000, QUERY_ID,
            response_dest=Address(OWNER_RAW),
        )
        parsed = parse_body(body)
        self.assertEqual(
            parsed["destination"].to_str(is_user_friendly=False), PLAYER_RAW
        )
        self.assertNotEqual(
            parsed["destination"].to_str(is_user_friendly=False),
            parsed["responseDest"].to_str(is_user_friendly=False),
        )

    def test_accepts_user_friendly_response_address(self):
        # Фронтенд передаёт адрес из CMS, обычно в user-friendly виде.
        body = _jetton_transfer_body(
            Address(PLAYER_RAW), 155_000_00000, QUERY_ID,
            response_dest=Address(OWNER_FRIENDLY),
        )
        self.assertEqual(
            parse_body(body)["responseDest"].to_str(is_user_friendly=False),
            OWNER_RAW,
        )

    def test_without_response_dest_stays_addr_none(self):
        # Обратная совместимость: вызов без адреса не ломается.
        parsed = parse_body(_jetton_transfer_body(Address(PLAYER_RAW), 1, QUERY_ID))
        self.assertIsNone(parsed["responseDest"])

    def test_fields_keep_te74_order(self):
        parsed = parse_body(
            _jetton_transfer_body(
                Address(PLAYER_RAW), 155_000_00000, QUERY_ID,
                response_dest=Address(OWNER_RAW),
            )
        )
        self.assertEqual(parsed["op"], JETTON_TRANSFER_OP)
        self.assertEqual(parsed["queryId"], QUERY_ID)
        self.assertEqual(parsed["amount"], 155_000_00000)
        # custom_payload = 0, forward_ton_amount = 0, forward_payload = 0
        self.assertEqual(parsed["customPayload"], 0)
        self.assertEqual(parsed["forwardTon"], 0)
        self.assertEqual(parsed["forwardPayload"], 0)
        # Тело прочиталось до конца, без остатка бит.
        self.assertEqual(parsed["remainingBits"], 0)


class TestBatchExposesPayoutWallet(unittest.TestCase):
    def test_reads_cms_address(self):
        from app.payout_batch_service import _resolve_payout_wallet

        with patch(
            "app.ton_payout_lookup._read_payout_wallet",
            return_value=OWNER_FRIENDLY,
        ):
            self.assertEqual(_resolve_payout_wallet(), OWNER_FRIENDLY)

    def test_returns_none_when_unset(self):
        from app.payout_batch_service import _resolve_payout_wallet

        with patch("app.ton_payout_lookup._read_payout_wallet", return_value=""):
            self.assertIsNone(_resolve_payout_wallet())


if __name__ == "__main__":
    unittest.main()