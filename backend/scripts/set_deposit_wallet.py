"""Задать кошелёк приёма ROOT и включить депозит.

Запуск на сервере:
    cd /opt/root-game/backend
    venv/bin/python -m scripts.set_deposit_wallet UQAmTxW2...

Что делает:
  1. проверяет адрес: разбирается, mainnet (совпадает с TON_NETWORK),
     workchain 0;
  2. отказывается, если адрес совпадает с кошельком ВЫПЛАТ
     (`ton.payout_wallet`) — это разные роли, смешивать нельзя;
  3. пишет `ton.deposit_wallet` в user-friendly bounceable форме (EQ…):
     если игрок по ошибке отправит TON вместо ROOT, платёж вернётся, а не
     сгорит на неактивированном аккаунте;
  4. включает `ton.deposit_enabled=true` (можно отключить `--disable`);
  5. печатает итог. Перезапуск поллера не нужен: он читает адрес каждый цикл.

Коды возврата: 0 — успех, 1 — адрес отклонён.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.deposit_service import (  # noqa: E402
    DEPOSIT_ENABLED_KEY,
    DEPOSIT_WALLET_KEY,
    _read_string_setting,
)
from app.models import SystemSetting  # noqa: E402

PAYOUT_WALLET_KEY = "ton.payout_wallet"

# Метаданные для случая, когда строки настройки ещё нет (обычно есть).
SETTING_META = {
    DEPOSIT_WALLET_KEY: (
        "string",
        "ton",
        "Кошелёк приёма ROOT",
        "Адрес, на который игроки вносят ROOT-jetton (ввод). "
        "Не путать с ton.payout_wallet — кошельком выплат.",
    ),
    DEPOSIT_ENABLED_KEY: (
        "boolean",
        "ton",
        "Депозит ROOT включён",
        "Показывать игрокам адрес пополнения и зачислять поступления.",
    ),
}


def _raw(address: str) -> str:
    from pytoniq_core import Address

    return Address(address).to_str(is_user_friendly=False)


def _fail(message: str) -> int:
    print(f"ОШИБКА: {message}", file=sys.stderr)
    return 1


def _upsert(session, key: str, value) -> str:
    """Записать значение настройки. Возвращает 'создана'/'обновлена'."""
    row = session.scalar(select(SystemSetting).where(SystemSetting.key == key))
    if row is None:
        value_type, category, title, description = SETTING_META[key]
        row = SystemSetting(
            key=key,
            value_json=value,
            value_type=value_type,
            category=category,
            title=title,
            description=description,
            is_sensitive=False,
            status="active",
        )
        session.add(row)
        return "создана"
    row.value_json = value
    row.status = "active"
    return "обновлена"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Задать кошелёк приёма ROOT и включить депозит."
    )
    parser.add_argument("address", nargs="?", help="TON-адрес кошелька приёма")
    parser.add_argument(
        "--disable",
        action="store_true",
        help="не включать депозит (только записать адрес)",
    )
    parser.add_argument(
        "--keep-form",
        action="store_true",
        help="сохранить адрес в исходной форме, не приводя к bounceable (EQ…)",
    )
    args = parser.parse_args(argv)

    if not args.address:
        return _fail("не указан адрес. Пример: python -m scripts.set_deposit_wallet UQ…")

    # --- 1. Разбор и проверка адреса -------------------------------------
    try:
        from pytoniq_core import Address

        parsed = Address(args.address.strip())
    except Exception as error:  # noqa: BLE001 — любой сбой разбора = отказ
        return _fail(f"адрес не разбирается как TON-адрес ({error})")

    if parsed.wc != 0:
        return _fail(f"workchain {parsed.wc}: поддерживается только 0 (basechain)")

    if parsed.is_test_only:
        return _fail(
            "адрес помечен как testnet, а сервер работает в mainnet. "
            "Игроки не смогут отправить на него ROOT."
        )

    network = (settings.ton_network or "").strip().lower()
    if network and network != "mainnet":
        print(
            f"ВНИМАНИЕ: TON_NETWORK={network}, а адрес mainnet. "
            "Проверьте, что сеть на сервере настроена верно."
        )

    # --- 2. Не пересекаться с кошельком выплат ---------------------------
    with SessionLocal() as session:
        payout = _read_string_setting(session, PAYOUT_WALLET_KEY).strip()
    if payout:
        try:
            if _raw(payout) == _raw(args.address):
                return _fail(
                    "этот адрес уже используется как ton.payout_wallet "
                    "(кошелёк выплат). Приём и выплаты должны быть разными "
                    "кошельками."
                )
        except Exception:  # noqa: BLE001 — payout может быть битым, не блокируем
            pass

    # --- 3. Каноническая форма для показа игрокам ------------------------
    if args.keep_form:
        stored = args.address.strip()
    else:
        stored = parsed.to_str(is_user_friendly=True, is_bounceable=True)

    # --- 4. Запись -------------------------------------------------------
    enable = not args.disable
    with SessionLocal() as session:
        wallet_action = _upsert(session, DEPOSIT_WALLET_KEY, stored)
        enabled_action = ""
        if enable:
            enabled_action = _upsert(session, DEPOSIT_ENABLED_KEY, True)
        session.commit()

    print("=== кошелёк приёма ROOT ===")
    print(f"адрес (как задан) : {args.address.strip()}")
    print(f"адрес (в CMS)     : {stored}")
    print(f"raw               : {_raw(stored)}")
    print(f"сеть              : {network or 'не задана'}")
    print(f"настройка         : {wallet_action}")
    if enable:
        print(f"депозит           : включён ({enabled_action})")
    else:
        print("депозит           : НЕ включён (--disable)")
    print(
        "\nПоллер читает адрес каждый цикл — перезапуск не нужен. "
        "Проверить состояние: python -m scripts.check_ton_config"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
