"""Тарифы сети TON из конфигов chain (источник — tonapi, разбор их JSON).

Почему tonapi, а не TonCenter getConfigParam: TonCenter отдаёт конфиг как BOC,
который пришлось бы разбирать по битовым смещениям вручную — лишний риск
ошибки в деньгах. tonapi отдаёт те же параметры уже разобранными в JSON и
уже используется в проекте как транспорт проверки выплат
(ton_payout_lookup.py), поэтому новой зависимости не появляется.

Кэш в памяти процесса: тарифы меняются голосованием валидаторов, то есть
редко (последние изменения — ноябрь 2025, апрель 2026), а запрашивать их на
каждый перевод бессмысленно. Час кэша — безопасный компромисс.

При любой ошибке (нет сети, лимит, кривой ответ) возвращаем None. Вызывающий
код обязан взять консервативное значение, а не молча посчитать «0».
"""
from __future__ import annotations

import logging
import time

import httpx

from app.config import settings
from app.ton_fees import NetworkFees

logger = logging.getLogger(__name__)

# Тарифы меняются редко — час кэша.
_CACHE_TTL_SECONDS = 3600

_cached: NetworkFees | None = None
_cached_at: float = 0.0


def _endpoint() -> str:
    """Адрес tonapi: явная настройка или по сети (как в ton_payout_lookup)."""
    configured = (settings.ton_indexer_endpoint or "").strip().rstrip("/")
    if configured:
        return configured
    if (settings.ton_network or "testnet").lower() == "mainnet":
        return "https://tonapi.io/v2"
    return "https://testnet.tonapi.io/v2"


def parse_config(config: dict) -> NetworkFees:
    """Разобрать ответ tonapi /blockchain/config в NetworkFees.

    Ключи 18/21/25 — те же конфиги, что читает сам блокчейн:
      18 — StoragePrices (аренда), берём последнюю действующую запись;
      21 — GasLimitsPrices basechain;
      25 — MsgForwardPrices basechain (24 — masterchain, нам не нужен).
    """
    storage_entries = config["18"]["storage_prices"]
    now = int(time.time())
    # Действует запись с наибольшим utime_since <= now; если таких нет —
    # первая попавшаяся (тарифы ещё не вступили в силу, берём плановые).
    active = [entry for entry in storage_entries if entry["utime_since"] <= now]
    storage = active[-1] if active else storage_entries[-1]

    gas = config["21"]["gas_limits_prices"]
    forward = config["25"]["msg_forward_prices"]

    return NetworkFees(
        gas_price=int(gas["gas_price"]),
        gas_flat_limit=int(gas["flat_gas_limit"]),
        gas_flat_price=int(gas["flat_gas_price"]),
        fwd_lump_price=int(forward["lump_price"]),
        fwd_bit_price=int(forward["bit_price"]),
        fwd_cell_price=int(forward["cell_price"]),
        storage_bit_price_ps=int(storage["bit_price_ps"]),
        storage_cell_price_ps=int(storage["cell_price_ps"]),
    )


def fetch_network_fees(force: bool = False) -> NetworkFees | None:
    """Тарифы сети. None — получить не удалось (вызывающий берёт запас)."""
    global _cached, _cached_at
    now = time.monotonic()
    if not force and _cached is not None and now - _cached_at < _CACHE_TTL_SECONDS:
        return _cached

    try:
        with httpx.Client(timeout=10.0) as client:
            response = client.get(f"{_endpoint()}/blockchain/config")
            response.raise_for_status()
            fees = parse_config(response.json())
        _cached = fees
        _cached_at = now
        return fees
    except Exception as error:  # noqa: BLE001 — сеть может быть недоступна
        logger.warning("Тарифы сети TON недоступны: %s", error)
        return None


def reset_cache() -> None:
    """Сброс кэша — для тестов и при переключении сети."""
    global _cached, _cached_at
    _cached = None
    _cached_at = 0.0