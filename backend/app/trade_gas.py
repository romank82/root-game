"""Газ при торговле ROOT: продавец платит процент при создании заявки.

Решение владельца: газ платит продавец, процент берётся из настройки CMS,
база — количество ROOT в заявке (а не TON-выручка: у нас нет курса, tonapi
rates отдаёт 0, считать в фиате нельзя).

Почему при создании, а не при продаже: продавец должен заранее знать
издержки и видеть их в момент выставления заявки. Если списывать в момент
оплаты, у него может не оказаться газа, и сделка сорвётся без его вины.

Почему возврат при отмене: ROOT возвращаются в эскроу-обратном движении,
и газ тоже — иначе продавец платил бы за отменённые заявки. Но только за
те, что не дошли до покупателя: если сделка состоялась, газ потрачен.

Настройка: отдельный ключ trade.gas_fee_percent, а не economy.gas_fee_percent.
Причины:
  * админ может менять их независимо (перевод 1%, продажа 2%);
  * значения по умолчанию могут разойтись, не ломая друг друга;
  * 0 означает «без газа при продаже» — обратная совместимость.

Идемпотентность: GasTransaction уникален по (wallet, reference_type,
reference_id). Списание и возврат идут под РАЗНЫМИ типами с одним
reference_id — иначе возврат упал бы на уникальном индексе.

Длины id: колонка id — String(64), а offer_id сам 44 символа
(«trade-offer-» + 32 hex). Поэтому префиксы короткие: «gas-fee-» и
«gas-refund-». Прежние длинные префиксы давали 70 и 73 символа и роняли
создание заявки на PostgreSQL (SQLite длину не проверяет, поэтому тесты
на нём этого не видели).
"""
from __future__ import annotations

import logging
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.mission_engine import MissionEngineError
from app.models import GasTransaction, GasWallet, TradeOffer

logger = logging.getLogger(__name__)

# Ключ настройки процента газа за продажу ROOT.
TRADE_GAS_FEE_PERCENT_KEY = "trade.gas_fee_percent"

# Типы проводок газа для торговли. Уникальность (wallet, type, ref) означает,
# что один ref может дать только одну проводку каждого типа — поэтому
# возврат идёт под своим типом, а не тем же.
TRADE_GAS_FEE_REFERENCE_TYPE = "trade_gas_fee"
TRADE_GAS_REFUND_REFERENCE_TYPE = "trade_gas_refund"


def compute_gas_fee(amount_nano: int, percent: int) -> Decimal:
    """Газ за продажу: percent% от количества ROOT в заявке.

    Возвращаем Decimal той же точности, что колонка balance Numeric(18,4):
    иначе при сложении/вычитании получаем расхождение в последнем знаке и
    сравнение `balance < fee` ведёт себя непредсказуемо.

    При percent=0 — Decimal("0"), газ не трогаем вовсе.
    """
    if percent <= 0 or amount_nano <= 0:
        return Decimal("0")
    # amount_nano — наноROOT (10^8 на ROOT). Процент от ROOT — это
    # amount_nano * percent / 100 / 10^8 в единицах ROOT.
    nano_fee = Decimal(amount_nano) * Decimal(percent) / Decimal(100)
    return (nano_fee / Decimal(1_00000000)).quantize(Decimal("0.0001"))


def charge_gas_for_offer(
    session: Session,
    seller_id: str,
    offer_id: str,
    amount_nano: int,
    percent: int,
) -> Decimal:
    """Списать газ с продавца за создание заявки. Вернуть списанное.

    Вызывается внутри транзакции создания заявки: если газа не хватит,
    бросаем 402 и вся заявка откатывается — эскроу не останется висеть.
    """
    fee = compute_gas_fee(amount_nano, percent)
    if fee <= 0:
        return Decimal("0")

    gas_wallet = session.scalar(
        select(GasWallet)
        .where(GasWallet.player_id == seller_id)
        .with_for_update()
    )
    if gas_wallet is None or gas_wallet.balance < fee:
        raise MissionEngineError(
            402,
            "Недостаточно газа для создания заявки. Купите газ.",
        )

    gas_wallet.balance -= fee
    session.add(
        GasTransaction(
            # Короткий id: колонка String(64), а offer_id сам 44 символа.
            # Прежний вариант «gas-transaction-trade-fee-...» давал 70 и
            # падал на PostgreSQL с StringDataRightTruncation.
            id=f"gas-fee-{offer_id}",
            gas_wallet_id=gas_wallet.id,
            amount=fee,
            balance_after=gas_wallet.balance,
            transaction_type="debit",
            reason=f"Trade offer fee {offer_id}",
            reference_type=TRADE_GAS_FEE_REFERENCE_TYPE,
            reference_id=offer_id,
            metadata_json={
                "percent": percent,
                "amountNano": amount_nano,
            },
        )
    )
    return fee


def refund_gas_for_offer(session: Session, offer: TradeOffer) -> Decimal:
    """Вернуть газ продавцу за отменённую или истёкшую заявку.

    Возвращаем ровно то, что списали, — из проводки, а не пересчётом: процент
    в настройках могли поменять между созданием и отменой, и пересчёт дал бы
    другую сумму. Возвращаем в обратном порядке.
    """
    charge = session.scalar(
        select(GasTransaction).where(
            GasTransaction.reference_type == TRADE_GAS_FEE_REFERENCE_TYPE,
            GasTransaction.reference_id == offer.id,
        )
    )
    if charge is None:
        return Decimal("0")

    # Уже возвращали (повторная отмена не должна давать второй возврат).
    already = session.scalar(
        select(GasTransaction.id).where(
            GasTransaction.reference_type == TRADE_GAS_REFUND_REFERENCE_TYPE,
            GasTransaction.reference_id == offer.id,
        )
    )
    if already is not None:
        return Decimal("0")

    gas_wallet = session.scalar(
        select(GasWallet)
        .where(GasWallet.id == charge.gas_wallet_id)
        .with_for_update()
    )
    if gas_wallet is None:
        # Кошелёк удалён — вернуть некуда. Не роняем отмену заявки из-за
        # этого: ROOT важнее газа.
        logger.warning(
            "Gas refund skipped for offer %s: gas wallet missing", offer.id
        )
        return Decimal("0")

    gas_wallet.balance += charge.amount
    session.add(
        GasTransaction(
            # Симметрично списанию: тоже короче 64.
            id=f"gas-refund-{offer.id}",
            gas_wallet_id=gas_wallet.id,
            amount=charge.amount,
            balance_after=gas_wallet.balance,
            transaction_type="credit",
            reason=f"Trade offer refund {offer.id}",
            reference_type=TRADE_GAS_REFUND_REFERENCE_TYPE,
            reference_id=offer.id,
            metadata_json={"code": offer.code},
        )
    )
    return charge.amount
