"""check_ton_config: проверка адреса приёма по сети.

Зачем. Самая дорогая ошибка в депозите — показать игроку адрес, ключа от
которого у проекта нет: ROOT уйдут в никуда, и вернуть их нельзя. Ровно это
грозит, если в CMS остался адрес из старой инструкции
(`0QAqDpRY…`): в mainnet такого аккаунта нет вообще, он существует только в
testnet.

Проверка спрашивает у tonapi статус аккаунта:
  * active            -> всё в порядке, адрес живой;
  * nonexist/uninit   -> ПРЕДУПРЕЖДЕНИЕ: у адреса нет истории в этой сети.
                         Для нового кошелька это нормально, но требует
                         подтверждения, что ключ у проекта;
  * сеть недоступна   -> проверка пропускается (деплой не ломаем).
"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.deposit_service import (  # noqa: E402
    DEPOSIT_ENABLED_KEY,
    PAYOUT_WALLET_KEY,
    _read_bool_setting,
    resolve_deposit_owner_address,
)
from app.models import SystemSetting  # noqa: E402

WITHDRAWAL_ENABLED_KEY = "ton.withdrawal_enabled"


def _active_value(session, key: str):
    from sqlalchemy import select

    row = session.scalar(
        select(SystemSetting).where(
            SystemSetting.key == key, SystemSetting.status == "active"
        )
    )
    return getattr(row, "value_json", None)


def _network_probe(address: str) -> tuple[str, str] | None:
    """Статус аккаунта в сети: (status, human) или None, если сеть недоступна."""
    if not settings.ton_indexer_endpoint or not address:
        return None
    try:
        import httpx
        from pytoniq_core import Address
    except Exception:  # noqa: BLE001 — окружение без зависимостей
        return None

    try:
        raw = Address(address).to_str(is_user_friendly=False)
    except Exception:  # noqa: BLE001 — адрес не разобрался
        return ("invalid", "адрес не разбирается как TON-адрес")

    url = f"{settings.ton_indexer_endpoint.rstrip('/')}/accounts/{raw}"
    try:
        response = httpx.get(url, timeout=10.0)
        if response.status_code == 404:
            return ("nonexist", "аккаунт не найден в этой сети")
        response.raise_for_status()
        data = response.json()
    except Exception:  # noqa: BLE001 — сеть/индексер недоступны
        return None

    status = str(data.get("status") or "unknown")
    balance = data.get("balance") or 0
    if status == "active":
        return ("active", f"аккаунт активен, баланс {balance} наноTON")
    return (
        status,
        f"аккаунт в статусе {status} (баланс {balance} наноTON): "
        "истории в этой сети нет",
    )


def main() -> int:
    with SessionLocal() as session:
        deposit_enabled = _read_bool_setting(
            session, DEPOSIT_ENABLED_KEY, False
        )
        withdrawal_enabled = _read_bool_setting(
            session, WITHDRAWAL_ENABLED_KEY, False
        )
        owner_address = resolve_deposit_owner_address(session)
        deposit_wallet = _active_value(session, "ton.deposit_wallet")
        payout_wallet = _active_value(session, PAYOUT_WALLET_KEY)
        payout_public_key = _active_value(
            session, "ton.payout_wallet_public_key"
        )

    def flag(value: bool) -> str:
        return "вкл" if value else "выкл"

    def given(value: str) -> str:
        return "задан" if value else "НЕ ЗАДАН"

    print("=== TON configuration ===")
    print(f"сеть              : {settings.ton_network}")
    print(f"API endpoint      : {settings.ton_api_endpoint or 'НЕ ЗАДАН'}")
    print(f"индексер          : {settings.ton_indexer_endpoint or 'НЕ ЗАДАН'}")
    print(f"jetton master ROOT: {settings.ton_root_jetton_master or 'НЕ ЗАДАН'}")
    print(f"API-ключ TonCenter: {given(settings.ton_api_key)}")
    print(f"мнемоника выплат  : {given(settings.ton_payout_mnemonic)}")
    print("--- CMS ---")
    print(f"ton.deposit_wallet        : {deposit_wallet or '(пусто)'}")
    print(f"ton.payout_wallet         : {payout_wallet or '(пусто)'}")
    print(f"ton.payout_wallet_pubkey  : {given(payout_public_key)}")
    print(f"адрес приёма (итог)       : {owner_address or 'НЕ ОПРЕДЕЛЁН'}")
    print(f"депозит                   : {flag(deposit_enabled)}")
    print(f"вывод                     : {flag(withdrawal_enabled)}")

    problems: list[str] = []
    warnings: list[str] = []

    if not settings.ton_api_endpoint:
        problems.append("не задан TON_API_ENDPOINT — поллер и выплаты не работают")
    if not settings.ton_root_jetton_master:
        problems.append(
            "не задан TON_ROOT_JETTON_MASTER — токены ROOT не распознаются"
        )
    if deposit_enabled and not owner_address:
        problems.append(
            "депозит включён, но адрес приёма пуст: ROOT придёт в сеть и "
            "не будет зачислен. Задайте ton.deposit_wallet или "
            "ton.payout_wallet."
        )
    if withdrawal_enabled and not payout_wallet:
        problems.append("вывод включён, но ton.payout_wallet пуст")
    if withdrawal_enabled and payout_wallet and not payout_public_key:
        problems.append(
            "вывод включён, но ton.payout_wallet_public_key пуст: "
            "подтверждение батча вернёт 503"
        )

    # Живость адреса приёма: самая дорогая ошибка — отдать игрокам адрес,
    # ключа от которого у проекта нет.
    probe_address = owner_address or (payout_wallet if withdrawal_enabled else "")
    if probe_address:
        probe = _network_probe(probe_address)
        if probe is None:
            warnings.append(
                "проверка адреса по сети пропущена (индексер недоступен)"
            )
        else:
            status, human = probe
            print(f"проверка в сети    : {human}")
            if status not in ("active",):
                warnings.append(
                    f"адрес {probe_address} в сети {settings.ton_network}: "
                    f"{human}. Если ключ от него не у проекта, отправленные "
                    "ROOT будут потеряны — проверьте адрес перед включением "
                    "приёма."
                )

    if problems:
        print("\n=== ПРОБЛЕМЫ ===")
        for problem in problems:
            print(f"  - {problem}")
    if warnings:
        print("\n=== ПРЕДУПРЕЖДЕНИЯ ===")
        for warning in warnings:
            print(f"  - {warning}")

    # Блокирующий код только для состояния «приём включён, принимать некуда».
    if deposit_enabled and not owner_address:
        return 1
    if not problems:
        print("\nКонфигурация TON в порядке.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
