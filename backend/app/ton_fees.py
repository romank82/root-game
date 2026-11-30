"""Сколько TON надо приложить к переводу ROOT (TEP-74).

Зачем модуль. У jetton-кошелька внутри есть проверка «хватит ли приложенных
TON»: если сумма меньше требования контракта, перевод отклоняется с ошибкой
not_enough_gas и ROOT не доходят до получателя. Сумма — не любезность
отправителя, а жёсткое требование; её нельзя выдумать «на глаз».

Раньше сумма была зашита константой: 0.05 TON в UI
(src/components/admin/PayoutTonConnect.tsx) и 0.06 TON в legacy-автоотправке
(ton_service.JETTON_TRANSFER_GAS). Тарифы TON меняются голосованием
валидаторов (12.11.2025 газ x2.5, 21.04.2026 аренда x3.7), поэтому
фиксированная цифра однажды станет меньше минимума.

ДВЕ ФОРМУЛЫ, И ОБЕ НУЖНЫ. В проекте встречаются два разных контракта
jetton-кошелька, и требования у них отличаются в 20 раз:

  * Старый (ton-blockchain/token-contract, он же задеплоен в testnet сейчас,
    код кошелька fdd0e33b…): проверка жёстко зашита —
        msg_value > fwd_count*fwd_fee + 2*0.015 TON + 0.01 TON
    то есть примерно 0.041 TON. Работающая выплата 155/199 ROOT в testnet
    стоила 0.0506 TON при приложенных 0.05.

  * Новый (ton-blockchain/jetton-contract, планируется в mainnet): считает по
    конфигам сети (газ, пересылка, аренда) и требует ~0.0021 TON.

Поэтому функция возвращает МАКСИМУМ обеих формул: приложить больше требования
безопасно (излишек возвращается отправителю сообщением excesses), приложить
меньше — перевод не пройдёт.

Тарифы сети берутся из конфигов chain (модуль ton_network_fees), а не из кода:
  * config param 21 — цены газа basechain;
  * config param 25 — цены пересылки сообщений basechain;
  * config param 18 — цены хранения (аренда).
Газовые константы (сколько единиц газа съедает этап) — параметры контракта,
они лежат в contracts/gas.fc референса.
"""
from __future__ import annotations

from dataclasses import dataclass

# --- Новый контракт: gas.fc (ton-blockchain/jetton-contract) ----------------
# Сколько единиц газа съедает каждый этап перевода.
SEND_TRANSFER_GAS = 8_923
RECEIVE_TRANSFER_GAS = 10_121

# Размеры состояния jetton-кошелька — по ним считается аренда.
JETTON_WALLET_BITS = 7_563
JETTON_WALLET_CELLS = 17
# StateInit — отдельный набор, по нему считается надбавка за пересылку init.
JETTON_WALLET_INITSTATE_BITS = 7_461
JETTON_WALLET_INITSTATE_CELLS = 17

# Аренда места под кошелёк получателя, которую контракт требует оплатить.
MIN_STORAGE_DURATION_SECONDS = 5 * 365 * 24 * 3600  # 5 лет, из gas.fc

# Размер тела internal_transfer (TL-B jetton) — для оценки пересылки.
INTERNAL_TRANSFER_BITS = 491
INTERNAL_TRANSFER_CELLS = 1

# Сколько пересылок оплачивает контракт. В gas.fc:
#     int fwd_count = forward_ton_amount ? 2 : 1;
# У нас forward_ton_amount = 0 (комментарий к переводу не прикладываем),
# значит контракт считает ровно одну пересылку wal1 -> wal2.
FWD_MESSAGES_NO_FORWARD = 1

# --- Старый контракт: ft/jetton-wallet.fc (token-contract) ------------------
# Эти две цифры в старом контракте зашиты в коде, не считаются из тарифов.
OLD_GAS_CONSUMPTION = 15_000_000        # 0.015 TON, «gas_consumption()»
OLD_MIN_TONS_FOR_STORAGE = 10_000_000   # 0.01 TON, «min_tons_for_storage()»

# Запас на округления и на изменение тарифов между подписью и исполнением.
FEE_SAFETY_PERCENT = 10

NANO_PER_TON = 1_000_000_000


@dataclass(frozen=True)
class NetworkFees:
    """Актуальные тарифы сети из конфигов chain (все значения — наноTON)."""

    gas_price: int              # наноTON за 65536 единиц газа
    gas_flat_limit: int         # порог, до которого действует flat_gas_price
    gas_flat_price: int         # фиксированная цена газа ниже порога
    fwd_lump_price: int         # базовая цена пересылки одного сообщения
    fwd_bit_price: int          # цена бита пересылки
    fwd_cell_price: int         # цена ячейки пересылки
    storage_bit_price_ps: int   # аренда бита в секунду
    storage_cell_price_ps: int  # аренда ячейки в секунду


def compute_gas_fee(gas_units: int, fees: NetworkFees) -> int:
    """Стоимость газа: до flat-порога фиксированная цена, выше — по цене газа."""
    if gas_units <= fees.gas_flat_limit:
        return fees.gas_flat_price
    return (gas_units - fees.gas_flat_limit) * fees.gas_price // 65_536


def compute_forward_fee(bits: int, cells: int, fees: NetworkFees) -> int:
    """Цена пересылки одного сообщения заданного размера."""
    return (
        fees.fwd_lump_price
        + bits * fees.fwd_bit_price // 65_536
        + cells * fees.fwd_cell_price // 65_536
    )


def compute_storage_fee(
    bits: int, cells: int, seconds: int, fees: NetworkFees
) -> int:
    """Аренда состояния контракта на заданный срок."""
    return (
        bits * fees.storage_bit_price_ps + cells * fees.storage_cell_price_ps
    ) * seconds // 131_072


def new_contract_minimum(fees: NetworkFees) -> int:
    """Минимум по формуле нового контракта (contracts/gas.fc).

    check_amount_is_enough_to_transfer:
      msg_value > forward_ton_amount + fwd_count*fwd_fee + init_overhead
                  + compute_fee(send_gas) + compute_fee(receive_gas)
                  + min_storage_fee
    У нас forward_ton_amount = 0, поэтому и слагаемое равно нулю.
    """
    send_fee = compute_gas_fee(SEND_TRANSFER_GAS, fees)
    receive_fee = compute_gas_fee(RECEIVE_TRANSFER_GAS, fees)
    storage_fee = compute_storage_fee(
        JETTON_WALLET_BITS,
        JETTON_WALLET_CELLS,
        MIN_STORAGE_DURATION_SECONDS,
        fees,
    )
    init_overhead = compute_forward_fee(
        JETTON_WALLET_INITSTATE_BITS, JETTON_WALLET_INITSTATE_CELLS, fees
    )
    transfer_forward = compute_forward_fee(
        INTERNAL_TRANSFER_BITS, INTERNAL_TRANSFER_CELLS, fees
    )
    return (
        send_fee
        + receive_fee
        + storage_fee
        + init_overhead
        + FWD_MESSAGES_NO_FORWARD * transfer_forward
    )


def old_contract_minimum(fees: NetworkFees) -> int:
    """Минимум по формуле старого контракта (ft/jetton-wallet.fc).

    throw_unless(709, msg_value >
        forward_ton_amount + fwd_count * fwd_fee
        + 2 * gas_consumption()      ;; 2 * 0.015 TON
        + min_tons_for_storage()     ;; 0.01 TON
    )
    Первый член — это fwd_fee самого сообщения wal1 -> wal2 (он входит в
    сообщение), поэтому его тоже добавляем как пересылку internal_transfer.
    """
    transfer_forward = compute_forward_fee(
        INTERNAL_TRANSFER_BITS, INTERNAL_TRANSFER_CELLS, fees
    )
    return (
        FWD_MESSAGES_NO_FORWARD * transfer_forward
        + 2 * OLD_GAS_CONSUMPTION
        + OLD_MIN_TONS_FOR_STORAGE
    )


def minimal_attached_value(fees: NetworkFees) -> int:
    """Минимум, который удовлетворит ЛЮБОЙ из двух контрактов.

    Берём максимум: приложить больше безопасно (излишек вернётся отправителю
    сообщением excesses), приложить меньше — перевод отклонится.
    """
    return max(new_contract_minimum(fees), old_contract_minimum(fees))


def attached_value_with_safety(fees: NetworkFees) -> int:
    """Минимум + запас FEE_SAFETY_PERCENT, округлённый вверх.

    Округление вверх: недобор — отказ контракта, перебор — лишь чуть больше
    сдачи вернётся отправителю.
    """
    base = minimal_attached_value(fees)
    with_safety = base * (100 + FEE_SAFETY_PERCENT) // 100
    step = 10_000  # 0.00001 TON
    return (with_safety + step - 1) // step * step


# Аварийное значение, если тарифы сети получить не удалось. Выбрано как
# большее из требований: старый контракт (~0.041 TON) + запас. Совпадает с
# тем, что реально работало в testnet (приложено 0.05 — прошло).
FALLBACK_ATTACHED_VALUE = 60_000_000  # 0.06 TON


def format_ton(nano: int) -> str:
    """НаноTON -> строка вида «0.0512» без лишних нулей (для UI)."""
    whole, frac = divmod(nano, NANO_PER_TON)
    if frac == 0:
        return str(whole)
    return f"{whole}.{frac:09d}".rstrip("0")
