"""Самопроверка TON-конфигурации: говорит правду о готовности депозита.

Запускается деплоем (deploy/deploy.sh) и вручную:
    cd backend && venv/bin/python -m scripts.check_ton_config

Печатает сеть, endpoint, минтер, адрес приёма и состояние рубильников.
Секретов не выводит: мнемоника и API-ключ только «задан/не задан».

ВАЖНО про роли кошельков (разные сущности, не взаимозаменяемы):
  * `ton.deposit_wallet` — НА него игроки вносят ROOT (ввод);
  * `ton.payout_wallet`  — С него платят игрокам (вывод).
Проверки приёма смотрят только на deposit_wallet. Вывод проверяется
отдельно и в депозит не вмешивается.

Коды возврата:
  0 — конфигурация рабочая (или депозит сознательно выключен);
  1 — депозит включён, но принимать ROOT некуда: это тихая поломка, о которой
      иначе узнают только по жалобам игроков.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Запуск как скрипт: backend/ в sys.path, чтобы работали импорты app.*
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.deposit_service import (  # noqa: E402
    DEPOSIT_ENABLED_KEY,
    DEPOSIT_WALLET_KEY,
    _read_bool_setting,
    _read_string_setting,
)
from app.models import SystemSetting  # noqa: E402

WITHDRAWAL_ENABLED_KEY = "ton.withdrawal_enabled"
PAYOUT_WALLET_KEY = "ton.payout_wallet"
PAYOUT_PUBLIC_KEY = "ton.payout_wallet_public_key"


def _active_value(session, key: str):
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
        deposit_wallet = _read_string_setting(
            session, DEPOSIT_WALLET_KEY
        ).strip()
        withdrawal_enabled = _read_bool_setting(
            session, WITHDRAWAL_ENABLED_KEY, False
        )
        payout_wallet = _active_value(session, PAYOUT_WALLET_KEY)
        payout_public_key = _active_value(session, PAYOUT_PUBLIC_KEY)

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
    print("--- ввод (депозит) ---")
    print(f"ton.deposit_wallet        : {deposit_wallet or '(пусто)'}")
    print(f"депозит                   : {flag(deposit_enabled)}")
    print("--- вывод (payout) ---")
    print(f"ton.payout_wallet         : {payout_wallet or '(пусто)'}")
    print(f"ton.payout_wallet_pubkey  : {given(payout_public_key)}")
    print(f"мнемоника выплат          : {given(settings.ton_payout_mnemonic)}")
    print(f"вывод                     : {flag(withdrawal_enabled)}")

    problems: list[str] = []
    warnings: list[str] = []

    if not settings.ton_api_endpoint:
        problems.append("не задан TON_API_ENDPOINT — поллер и выплаты не работают")
    if not settings.ton_root_jetton_master:
        problems.append(
            "не задан TON_ROOT_JETTON_MASTER — токены ROOT не распознаются"
        )

    # Ввод: только ton.deposit_wallet. Кошелёк выплат сюда не подставляется.
    if deposit_enabled and not deposit_wallet:
        problems.append(
            "депозит включён, но ton.deposit_wallet пуст: ROOT придёт в сеть "
            "и не будет зачислен. Задайте отдельный кошелёк приёма."
        )

    # Вывод: своя проверка, не связанная с приёмом.
    if withdrawal_enabled and not payout_wallet:
        problems.append("вывод включён, но ton.payout_wallet пуст")
    if withdrawal_enabled and payout_wallet and not payout_public_key:
        problems.append(
            "вывод включён, но ton.payout_wallet_public_key пуст: "
            "подтверждение батча вернёт 503"
        )

    # Живость адреса ПРИЁМА: отдать игрокам адрес, ключа от которого у проекта
    # нет, — значит потерять их ROOT безвозвратно.
    if deposit_wallet:
        probe = _network_probe(deposit_wallet)
        if probe is None:
            warnings.append(
                "проверка адреса приёма по сети пропущена (индексер недоступен)"
            )
        else:
            status, human = probe
            print(f"проверка в сети    : {human}")
            if status == "invalid":
                # Адрес не разбирается — принимать на него нельзя.
                problems.append(
                    f"адрес приёма {deposit_wallet} не является TON-адресом"
                )
            elif status == "nonexist":
                # Нормальное состояние нового кошелька: аккаунт ещё не
                # активирован, jetton-кошелёк развернётся при первом переводе.
                # Это не ошибка, но ключ должен быть у проекта.
                print(
                    "  (новый кошелёк: аккаунт ещё не активирован — это "
                    "нормально, ROOT зачислятся после первого перевода)"
                )
                warnings.append(
                    f"адрес приёма {deposit_wallet} ещё не активирован в сети "
                    f"{settings.ton_network}. Для нового кошелька это "
                    "нормально, но убедитесь, что ключ от него у проекта."
                )
            elif status != "active":
                warnings.append(
                    f"адрес приёма {deposit_wallet} в сети "
                    f"{settings.ton_network}: {human}. Проверьте адрес перед "
                    "включением приёма."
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
    if deposit_enabled and not deposit_wallet:
        return 1
    if not problems:
        print("\nКонфигурация TON в порядке.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
