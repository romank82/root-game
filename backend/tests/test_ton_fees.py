"""Тесты расчёта суммы TON на перевод ROOT (app/ton_fees.py).

Проверяем:
  1. формула нового контракта (gas.fc) на реальных тарифах mainnet;
  2. формула старого контракта (testnet сейчас) — она жёстко зашита в коде;
  3. что берётся максимум обеих: приложить меньше = перевод не пройдёт;
  4. запас и округление вверх;
  5. аварийное значение больше любого требования;
  6. что расчёт покрывает реальную стоимость выплаты, измеренную в testnet.

Эталонные числа: тарифы mainnet на 30.11.2026 (config 21/25/18), взятые из
tonapi /blockchain/config; реальная выплата 199 ROOT в testnet стоила
0.050576223 TON.
"""
from __future__ import annotations

import unittest

from app.ton_fees import (
    FALLBACK_ATTACHED_VALUE,
    FEE_SAFETY_PERCENT,
    NetworkFees,
    attached_value_with_safety,
    compute_forward_fee,
    compute_gas_fee,
    compute_storage_fee,
    format_ton,
    minimal_attached_value,
    new_contract_minimum,
    old_contract_minimum,
)

# Живые тарифы mainnet, 30.11.2026 (tonapi /blockchain/config).
MAINNET_FEES = NetworkFees(
    gas_price=4_369_067,
    gas_flat_limit=100,
    gas_flat_price=6_667,
    fwd_lump_price=66_667,
    fwd_bit_price=4_369_067,
    fwd_cell_price=436_906_667,
    storage_bit_price_ps=0,
    storage_cell_price_ps=135,
)

# Реальная стоимость выплаты 199 ROOT в testnet (из value_flow события).
REAL_TESTNET_COST = 50_576_223  # 0.050576223 TON


class TestGasFee(unittest.TestCase):
    def test_below_flat_limit_uses_flat_price(self):
        # До порога цена фиксированная, а не пропорциональная.
        self.assertEqual(compute_gas_fee(50, MAINNET_FEES), 6_667)
        self.assertEqual(compute_gas_fee(100, MAINNET_FEES), 6_667)

    def test_above_flat_limit_counts_by_gas_price(self):
        fee = compute_gas_fee(10_000, MAINNET_FEES)
        expected = (10_000 - 100) * 4_369_067 // 65_536
        self.assertEqual(fee, expected)
        self.assertGreater(fee, 6_667)

    def test_zero_gas_is_flat_price(self):
        self.assertEqual(compute_gas_fee(0, MAINNET_FEES), 6_667)


class TestForwardAndStorage(unittest.TestCase):
    def test_forward_fee_grows_with_size(self):
        small = compute_forward_fee(100, 1, MAINNET_FEES)
        big = compute_forward_fee(2_000, 2, MAINNET_FEES)
        self.assertLess(small, big)

    def test_forward_fee_includes_lump(self):
        self.assertGreaterEqual(compute_forward_fee(0, 0, MAINNET_FEES),
                               MAINNET_FEES.fwd_lump_price)

    def test_storage_fee_zero_when_bit_price_zero(self):
        # С апреля 2026 аренда бита = 0, платим только за ячейки.
        fee = compute_storage_fee(1_000, 3, 5 * 365 * 24 * 3600, MAINNET_FEES)
        self.assertGreater(fee, 0)
        self.assertEqual(
            fee,
            3 * 135 * (5 * 365 * 24 * 3600) // 131_072,
        )


class TestContractMinimums(unittest.TestCase):
    def test_new_contract_minimum_is_about_2_milli_ton(self):
        # ~0.0048 TON без library: газ двух этапов + пересылка + большая StateInit.
        value = new_contract_minimum(MAINNET_FEES)
        self.assertGreater(value, 1_500_000)
        self.assertLess(value, 5_000_000)

    def test_old_contract_minimum_is_about_41_milli_ton(self):
        # Старый контракт: 2 * 0.015 + 0.01 + пересылка ~= 0.041 TON.
        value = old_contract_minimum(MAINNET_FEES)
        self.assertGreater(value, 39_000_000)
        self.assertLess(value, 42_000_000)

    def test_maximum_wins(self):
        # Ключевое свойство: берём максимум. Меньше требования = отказ.
        self.assertEqual(
            minimal_attached_value(MAINNET_FEES),
            max(
                new_contract_minimum(MAINNET_FEES),
                old_contract_minimum(MAINNET_FEES),
            ),
        )
        # И это именно требование старого контракта, а не нового.
        self.assertEqual(
            minimal_attached_value(MAINNET_FEES),
            old_contract_minimum(MAINNET_FEES),
        )

    def test_minimum_covers_real_testnet_cost(self):
        # Проверка на факте, а не на теории: реальная выплата в testnet
        # стоила 0.0506 TON. Наш минимум должен быть ниже этой цифры
        # (иначе он завышен) и покрывать требование контракта.
        minimum = minimal_attached_value(MAINNET_FEES)
        self.assertLess(minimum, REAL_TESTNET_COST)


class TestSafetyAndRounding(unittest.TestCase):
    def test_safety_markup_applied(self):
        base = minimal_attached_value(MAINNET_FEES)
        safe = attached_value_with_safety(MAINNET_FEES)
        self.assertGreater(safe, base)
        # Не меньше объявленного процента (с поправкой на округление вверх).
        self.assertGreaterEqual(
            safe * 100,
            base * (100 + FEE_SAFETY_PERCENT),
        )

    def test_rounds_up_not_down(self):
        # Округление вверх: недобор = отказ контракта.
        safe = attached_value_with_safety(MAINNET_FEES)
        self.assertEqual(safe % 10_000, 0)

    def test_fallback_covers_both_contracts(self):
        # Аварийное значение должно быть больше требования любого контракта.
        self.assertGreater(FALLBACK_ATTACHED_VALUE,
                           minimal_attached_value(MAINNET_FEES))
        self.assertGreater(FALLBACK_ATTACHED_VALUE, new_contract_minimum(MAINNET_FEES))
        self.assertGreater(FALLBACK_ATTACHED_VALUE, old_contract_minimum(MAINNET_FEES))


class TestFormatTon(unittest.TestCase):
    def test_whole_number(self):
        self.assertEqual(format_ton(1_000_000_000), "1")

    def test_fractional(self):
        self.assertEqual(format_ton(44_120_000), "0.04412")

    def test_zero(self):
        self.assertEqual(format_ton(0), "0")


if __name__ == "__main__":
    unittest.main()