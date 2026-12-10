#!/usr/bin/env python3
"""Состояние сделки P2P-торговли: заявка, балансы, газ, проводки.

Зачем скрипт, а не SQL руками: при живой сделке нужно сверить пять таблиц
и проверить, что суммы сходятся. Ошибка в запросе на глаз не видна, а
последствия дорогие — ROOT в эскроу или газ списан дважды.

Запуск на сервере из каталога репозитория:

    cd /opt/root-game/backend
    venv/bin/python ../deploy/trade-inspect.py                 # сводка
    venv/bin/python ../deploy/trade-inspect.py --code ABC123  # одна заявка
    venv/bin/python ../deploy/trade-inspect.py --watch        # следить

Скрипт только читает. Ничего не меняет.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))

# .env читаем сами: скрипт запускают и вне systemd, где переменные не заданы.
ENV_FILE = BACKEND / ".env"
if ENV_FILE.exists() and "DATABASE_URL" not in os.environ:
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("DATABASE_URL="):
            os.environ["DATABASE_URL"] = line.split("=", 1)[1].strip('"').strip("'")
            break

NANO_PER_ROOT = 100_000_000
NANO_PER_TON = 1_000_000_000


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    """SQLite отдаёт naive datetime, PostgreSQL — aware. Считаем naive за UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _root(nano: int | None) -> str:
    if nano is None:
        return "—"
    return f"{nano / NANO_PER_ROOT:,.8f}".rstrip("0").rstrip(".")


def _ton(nano: int | None) -> str:
    if nano is None:
        return "—"
    return f"{nano / NANO_PER_TON:,.9f}".rstrip("0").rstrip(".")


def _when(value: datetime | None) -> str:
    """Время в местной зоне сервера — так проще сверять с часами."""
    aware = _as_utc(value)
    if aware is None:
        return "—"
    local = aware.astimezone()
    seconds = int((aware - _utcnow()).total_seconds())
    # Полминуты в обе стороны — «только что»: иначе у свежей заявки
    # печаталось «просрочено на 0 мин», что читается как ошибка.
    if abs(seconds) < 30:
        tail = "только что"
    elif seconds < 0:
        tail = f"прошло {-seconds // 60} мин"
    else:
        tail = f"через {seconds // 60} мин {seconds % 60} с"
    return f"{local:%Y-%m-%d %H:%M:%S %Z} ({tail})"


def _gas(value) -> str:
    if value is None:
        return "—"
    return f"{value}"


def show_offer(session, code: str) -> None:
    from sqlalchemy import select

    from app.models import GamePlayer, TonWallet, TradeDeal, TradeOffer

    offer = session.scalar(
        select(TradeOffer).where(TradeOffer.code == code.strip().upper())
    )
    if offer is None:
        print(f"Заявка {code} не найдена.")
        return

    seller = session.get(GamePlayer, offer.seller_id)
    buyer = session.get(GamePlayer, offer.buyer_id) if offer.buyer_id else None
    reserved_by = (
        session.get(GamePlayer, offer.reserved_by) if offer.reserved_by else None
    )

    print("=" * 72)
    print(f"ЗАЯВКА {offer.code}")
    print("=" * 72)
    print(f"  id            : {offer.id}")
    print(f"  статус        : {offer.status}")
    print(f"  ROOT          : {_root(offer.amount_nano)}")
    print(f"  цена          : {_ton(offer.price_nano)} TON")
    print(f"  адрес выплаты : {offer.payout_address}")
    print(f"  продавец      : {offer.seller_id} ({seller.display_name if seller else '?'})")
    print(f"  создана       : {_when(offer.created_at)}")
    print(f"  истекает      : {_when(offer.expires_at)}")
    if reserved_by is not None:
        print(f"  держит        : {offer.reserved_by} ({reserved_by.display_name})")
        print(f"  резерв до     : {_when(offer.reserved_until)}")
    if buyer is not None:
        print(f"  покупатель    : {offer.buyer_id} ({buyer.display_name})")
    if offer.completed_at is not None:
        print(f"  завершена     : {_when(offer.completed_at)}")

    deals = session.scalars(
        select(TradeDeal).where(TradeDeal.offer_id == offer.id)
    ).all()
    print(f"\n  попыток покупки: {len(deals)}")
    for deal in deals:
        print(f"    - {deal.status:10} {_when(deal.created_at)}")
        if deal.tx_hash:
            print(f"      tx: {deal.tx_hash}")
        if deal.reject_reason:
            print(f"      причина: {deal.reject_reason}")

    # Привязанный кошелёк продавца: должен совпадать с адресом выплаты,
    # иначе покупатель заплатит не туда.
    ton_wallet = session.scalar(
        select(TonWallet).where(
            TonWallet.player_id == offer.seller_id,
            TonWallet.status == "active",
        )
    )
    if ton_wallet is not None:
        match = ton_wallet.address == offer.payout_address
        print(
            f"\n  кошелёк продавца: {ton_wallet.address}"
            f"  {'совпадает с заявкой' if match else 'НЕ СОВПАДАЕТ — проверьте'}"
        )


def show_player(session, player_id: str) -> None:
    from sqlalchemy import select

    from app.models import GamePlayer, GasWallet, Wallet

    player = session.get(GamePlayer, player_id)
    name = player.display_name if player else "?"
    print(f"\n{player_id} ({name})")

    wallet = session.scalar(
        select(Wallet).where(
            Wallet.player_id == player_id, Wallet.currency == "ROOT"
        )
    )
    if wallet is None:
        print("  ROOT-кошелёк: НЕТ")
    else:
        available = wallet.available_balance_nano
        locked = wallet.locked_balance_nano
        total = (available or 0) + (locked or 0)
        print(f"  доступно : {_root(available)}")
        print(f"  в эскроу : {_root(locked)}")
        print(f"  всего    : {_root(total)}")

    gas = session.scalar(
        select(GasWallet).where(GasWallet.player_id == player_id)
    )
    if gas is None:
        print("  газ      : кошелька нет")
    else:
        print(f"  газ      : {_gas(gas.balance)}")


def check_invariants(session) -> int:
    """Сверки, которые ловят самые дорогие ошибки.

    Возвращает число найденных проблем.
    """
    from sqlalchemy import func, select

    from app.models import TradeOffer, Wallet

    problems = 0

    # 1. Замороженный ROOT должен совпадать с суммой живых заявок.
    #    Если locked больше — ROOT завис; если меньше — эскроу не обеспечен.
    locked_total = session.scalar(
        select(func.coalesce(func.sum(Wallet.locked_balance_nano), 0))
    )
    offers_total = session.scalar(
        select(func.coalesce(func.sum(TradeOffer.amount_nano), 0)).where(
            TradeOffer.status.in_(("open", "reserved"))
        )
    )
    if (locked_total or 0) != (offers_total or 0):
        print(
            f"  ПРОБЛЕМА: в эскроу {_root(locked_total)} ROOT, "
            f"а живых заявок на {_root(offers_total)}"
        )
        problems += 1
    else:
        print(f"  эскроу сходится: {_root(locked_total)} ROOT в заявках")

    # 2. Отрицательных балансов быть не может.
    negative = session.scalar(
        select(func.count(Wallet.id)).where(
            (Wallet.available_balance_nano < 0)
            | (Wallet.locked_balance_nano < 0)
        )
    )
    if negative:
        print(f"  ПРОБЛЕМА: отрицательный баланс у {negative} кошельков")
        problems += 1

    # 3. Заявка в reserved должна иметь резерв с будущим сроком.
    stale = session.scalar(
        select(func.count(TradeOffer.id)).where(
            TradeOffer.status == "reserved",
            TradeOffer.reserved_until.is_(None),
        )
    )
    if stale:
        print(f"  ПРОБЛЕМА: {stale} заявок в reserved без reserved_until")
        problems += 1

    return problems


def summary(session) -> int:
    from sqlalchemy import func, select

    from app.models import GasTransaction, TradeDeal, TradeOffer

    print("=" * 72)
    print("СВОДКА ПО ТОРГОВЛЕ")
    print("=" * 72)

    rows = session.execute(
        select(TradeOffer.status, func.count(TradeOffer.id))
        .group_by(TradeOffer.status)
        .order_by(TradeOffer.status)
    ).all()
    if not rows:
        print("  заявок нет")
    for status, count in rows:
        print(f"  {status:12} {count}")

    live = session.scalars(
        select(TradeOffer)
        .where(TradeOffer.status.in_(("open", "reserved")))
        .order_by(TradeOffer.created_at.desc())
        .limit(10)
    ).all()
    if live:
        print("\n  живые заявки:")
        for offer in live:
            print(
                f"    {offer.code}  {_root(offer.amount_nano):>12} ROOT"
                f"  за {_ton(offer.price_nano)} TON"
                f"  {offer.status}"
            )

    deals = session.scalar(select(func.count(TradeDeal.id)))
    print(f"\n  попыток покупки всего: {deals}")

    gas_rows = session.execute(
        select(
            GasTransaction.reference_type,
            func.count(GasTransaction.id),
            func.sum(GasTransaction.amount),
        )
        .where(GasTransaction.reference_type.like("trade%"))
        .group_by(GasTransaction.reference_type)
    ).all()
    if gas_rows:
        print("  газ по торговле:")
        for ref, count, total in gas_rows:
            print(f"    {ref:22} {count} шт, сумма {total}")
    else:
        print("  газ по торговле: проводок нет")

    print("\n  сверки:")
    # Возвращаем результат, а не печатаем второй раз: раньше check_invariants
    # вызывался и здесь, и в main — сверка выводилась дважды.
    return check_invariants(session)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--code", help="код заявки (12 символов)")
    parser.add_argument(
        "--player", help="показать балансы игрока (id)"
    )
    parser.add_argument(
        "--watch", action="store_true", help="повторять каждые 5 секунд"
    )
    args = parser.parse_args()

    from app.db import SessionLocal

    problems = 0
    while True:
        with SessionLocal() as session:
            print(f"\n{datetime.now():%H:%M:%S}")
            if args.code:
                show_offer(session, args.code)
                offer_code = args.code.strip().upper()
                from sqlalchemy import select

                from app.models import TradeOffer

                offer = session.scalar(
                    select(TradeOffer).where(TradeOffer.code == offer_code)
                )
                if offer is not None:
                    show_player(session, offer.seller_id)
                    if offer.buyer_id:
                        show_player(session, offer.buyer_id)
                    elif offer.reserved_by:
                        show_player(session, offer.reserved_by)
            elif args.player:
                show_player(session, args.player)
            else:
                problems = summary(session)

        if not args.watch:
            break
        time.sleep(5)

    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
