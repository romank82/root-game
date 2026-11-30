"""Тесты парсинга тарифов сети (app/ton_network_fees.py) и отдачи их батчем.

Сеть не вызывается: parse_config проверяется на реальном JSON конфигов,
fetch_network_fees — на подменённом httpx. Отдельно проверяем, что батч
отдаёт сумму перевода и корректно деградирует, если тарифы недоступны.
"""
from __future__ import annotations

import unittest
from unittest.mock import patch

from app import ton_network_fees
from app.ton_fees import (
    FALLBACK_ATTACHED_VALUE,
    format_ton,
    minimal_attached_value,
)

# Реальный ответ tonapi /blockchain/config (mainnet, 30.11.2026), сокращённый
# до нужных ключей.
CONFIG = {
    "18": {
        "storage_prices": [
            {
                "utime_since": 0,
                "bit_price_ps": 1,
                "cell_price_ps": 500,
            },
            {
                "utime_since": 1_777_500_000,
                "bit_price_ps": 0,
                "cell_price_ps": 135,
            },
        ]
    },
    "21": {
        "gas_limits_prices": {
            "flat_gas_limit": 100,
            "flat_gas_price": 6_667,
            "gas_price": 4_369_067,
        }
    },
    "25": {
        "msg_forward_prices": {
            "lump_price": 66_667,
            "bit_price": 4_369_067,
            "cell_price": 436_906_667,
        }
    },
}


class TestParseConfig(unittest.TestCase):
    def test_reads_gas_prices(self):
        fees = ton_network_fees.parse_config(CONFIG)
        self.assertEqual(fees.gas_price, 4_369_067)
        self.assertEqual(fees.gas_flat_limit, 100)
        self.assertEqual(fees.gas_flat_price, 6_667)

    def test_reads_forward_prices(self):
        fees = ton_network_fees.parse_config(CONFIG)
        self.assertEqual(fees.fwd_lump_price, 66_667)
        self.assertEqual(fees.fwd_bit_price, 4_369_067)
        self.assertEqual(fees.fwd_cell_price, 436_906_667)

    def test_picks_active_storage_entry(self):
        # Действует последняя запись с utime_since <= now, а не первая.
        fees = ton_network_fees.parse_config(CONFIG)
        self.assertEqual(fees.storage_bit_price_ps, 0)
        self.assertEqual(fees.storage_cell_price_ps, 135)

    def test_raises_on_missing_key(self):
        broken = {"21": CONFIG["21"]}
        with self.assertRaises(KeyError):
            ton_network_fees.parse_config(broken)


class TestFetchFailureIsGraceful(unittest.TestCase):
    def setUp(self):
        ton_network_fees.reset_cache()

    def tearDown(self):
        ton_network_fees.reset_cache()

    def test_returns_none_when_network_fails(self):
        # Главное свойство: недоступность сети не бросает исключение,
        # иначе выплата упадёт из-за тарифов.
        with patch("app.ton_network_fees.httpx.Client") as client_cls:
            client_cls.return_value.__enter__.return_value.get.side_effect = (
                OSError("сеть недоступна")
            )
            self.assertIsNone(ton_network_fees.fetch_network_fees(force=True))

    def test_returns_none_when_response_not_ok(self):
        with patch("app.ton_network_fees.httpx.Client") as client_cls:
            response = client_cls.return_value.__enter__.return_value.get.return_value
            response.raise_for_status.side_effect = RuntimeError("429")
            self.assertIsNone(ton_network_fees.fetch_network_fees(force=True))

    def test_caches_result(self):
        with patch("app.ton_network_fees.httpx.Client") as client_cls:
            response = client_cls.return_value.__enter__.return_value.get.return_value
            response.json.return_value = CONFIG
            first = ton_network_fees.fetch_network_fees(force=True)
            second = ton_network_fees.fetch_network_fees()
        self.assertIsNotNone(first)
        self.assertIs(first, second)
        # Второй вызов взят из кэша: сеть дёрнули один раз.
        self.assertEqual(
            client_cls.return_value.__enter__.return_value.get.call_count, 1
        )


class TestBatchTransferFee(unittest.TestCase):
    """Сколько TON батч отдаёт фронтенду на перевод."""

    def setUp(self):
        ton_network_fees.reset_cache()

    def tearDown(self):
        ton_network_fees.reset_cache()

    def _fees(self):
        return ton_network_fees.parse_config(CONFIG)

    def test_reports_amount_per_item_and_total(self):
        from app.payout_batch_service import _resolve_transfer_fee

        with patch("app.ton_network_fees.fetch_network_fees",
                   return_value=self._fees()):
            fee = _resolve_transfer_fee(3)

        self.assertEqual(fee["source"], "network")
        self.assertEqual(fee["itemCount"], 3)
        # Сумма на перевод покрывает требование контракта.
        self.assertGreater(fee["amountNano"], minimal_attached_value(self._fees()))
        # Итог = сумма на перевод, умноженная на число заявок.
        self.assertEqual(fee["totalNano"], fee["amountNano"] * 3)
        self.assertEqual(fee["amountTon"], format_ton(fee["amountNano"]))
        self.assertEqual(fee["totalTon"], format_ton(fee["totalNano"]))

    def test_degrades_when_fees_unavailable(self):
        from app.payout_batch_service import _resolve_transfer_fee

        with patch("app.ton_network_fees.fetch_network_fees", return_value=None):
            fee = _resolve_transfer_fee(5)

        # Никаких выдуманных чисел: UI увидит "unavailable" и возьмёт запас.
        self.assertEqual(fee["source"], "unavailable")
        self.assertIsNone(fee["amountNano"])
        self.assertIsNone(fee["totalNano"])

    def test_zero_items(self):
        from app.payout_batch_service import _resolve_transfer_fee

        with patch("app.ton_network_fees.fetch_network_fees",
                   return_value=self._fees()):
            fee = _resolve_transfer_fee(0)
        self.assertEqual(fee["totalNano"], 0)


class TestFallbackValue(unittest.TestCase):
    def test_fallback_is_at_least_old_contract_requirement(self):
        # Аварийное значение должно покрывать более требовательный контракт.
        from app.ton_fees import old_contract_minimum

        fees = ton_network_fees.parse_config(CONFIG)
        self.assertGreater(FALLBACK_ATTACHED_VALUE, old_contract_minimum(fees))


if __name__ == "__main__":
    unittest.main()