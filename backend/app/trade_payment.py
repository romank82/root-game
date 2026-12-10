"""Проверка TON-платежа покупателя для P2P-торговли ROOT.

Зачем отдельный модуль: сервер не должен верить ни продавцу («не пришло»),
ни покупателю («я заплатил»). Единственный источник истины — блокчейн.

Как ищем платёж:
  * запрашиваем последние транзакции адреса ПРОДАВЦА (это его кошелёк,
    ему платят — значит входящее сообщение будет именно там);
  * отбираем успешные, неотбитые (bounced) входящие;
  * сверяем: комментарий содержит код заявки, сумма >= цены, время не
    раньше начала сделки.

Почему по комментарию, а не только по хешу: хеш, который показывает кошелёк
покупателя, — это хеш транзакции на ЕГО аккаунте. У получателя транзакция
другая, с другим хешем. Поэтому искать «по хешу» на адресе продавца напрямую
нельзя. Комментарий же переносится вместе с сообщением и однозначно
указывает на заявку. Если покупатель всё же прислал хеш — сверяем и его:
совпадение хеша или хеша входящего сообщения подтверждает выбор.

Транспорт — tonapi.io, как в ton_payout_lookup: TonCenter v2 getTransactions
на истории отдаёт 500 «cannot locate transaction» и для поиска непригоден.
"""
from __future__ import annotations

import asyncio
import base64
import logging
from datetime import datetime, timezone
from typing import Any

import httpx
from pytoniq_core import Address, Cell

from app.config import settings
from app.trade_codes import normalize_trade_code

logger = logging.getLogger(__name__)

# Сколько транзакций за один запрос (максимум tonapi — 100).
PAGE_LIMIT = 100
# Сколько страниц листать назад. Платёж по заявке почти всегда в первой
# странице: заявка живёт часы, а не месяцы.
MAX_PAGES = 3

# Допуск по времени: перевод мог уйти за минуту до создания сделки
# (часы расходятся, покупатель оплатил сразу после открытия ссылки).
TIME_TOLERANCE_SECONDS = 600

# Коды причин отказа (показываются покупателю).
REASON_OK = None
REASON_NOT_FOUND = "not_found"
REASON_AMOUNT_MISMATCH = "amount_mismatch"
REASON_WRONG_DESTINATION = "wrong_destination"
REASON_TOO_OLD = "too_old"
REASON_INVALID_HASH = "invalid_hash"
REASON_NO_COMMENT = "no_comment"

# Комментарий-перевод: op=0 (32 нулевых бита), дальше UTF-8 текст.
TEXT_COMMENT_OP = 0


def _indexer_endpoint() -> str:
    """Адрес индексера tonapi: явная настройка или по сети."""
    configured = (settings.ton_indexer_endpoint or "").strip().rstrip("/")
    if configured:
        return configured
    if (settings.ton_network or "testnet").lower() == "mainnet":
        return "https://tonapi.io/v2"
    return "https://testnet.tonapi.io/v2"


def to_raw_address(value: str | None) -> str | None:
    """Адрес в raw-форме (0:hex) для сравнения. None, если не разобрать.

    Сравнивать EQA… и UQB… напрямую нельзя: это разные представления одного
    адреса (bounceable/не bounceable, testnet-флаг). raw-форма однозначна.
    """
    if not value:
        return None
    try:
        return Address(value).to_str(is_user_friendly=False)
    except Exception:  # noqa: BLE001 — битый адрес не должен ронять проверку
        return None


def _comment_from_body(raw_body: str | None) -> str | None:
    """Текст комментария из raw_body (base64 BOC) входящего сообщения.

    Формат: 32 нулевых бита (op=0) + UTF-8. Всё остальное — не комментарий.
    """
    if not raw_body:
        return None
    try:
        cell = Cell.one_from_boc(base64.b64decode(raw_body))
        parser = cell.begin_parse()
        if parser.remaining_bits < 32:
            return None
        if parser.load_uint(32) != TEXT_COMMENT_OP:
            return None
        payload = parser.load_bits(parser.remaining_bits)
        # TvmBitarray поддерживает bytes(), но не to_bytes().
        return bytes(payload).decode("utf-8", errors="ignore").strip()
    except Exception:  # noqa: BLE001 — не комментарий, и ладно
        return None


def _comment_from_msg(in_msg: dict) -> str | None:
    """Комментарий из входящего сообщения: decoded_body, иначе raw_body."""
    decoded = in_msg.get("decoded_body")
    if isinstance(decoded, dict):
        for key in ("comment", "text"):
            value = decoded.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return _comment_from_body(in_msg.get("raw_body"))


def _message_value_nano(in_msg: dict) -> int:
    """Сумма сообщения в наноTON. tonapi отдаёт строкой, бывает int."""
    raw = in_msg.get("value")
    if raw is None:
        return 0
    try:
        return int(str(raw))
    except (TypeError, ValueError):
        return 0


def _tx_utime(tx: dict) -> int:
    """Время транзакции (unix). В tonapi это utime, в старых ответах now."""
    for key in ("utime", "now"):
        value = tx.get(key)
        if value is not None:
            try:
                return int(str(value))
            except (TypeError, ValueError):
                continue
    return 0


async def _fetch_transactions(
    client: httpx.AsyncClient, address_raw: str
) -> list[dict]:
    """Последние транзакции адреса (до MAX_PAGES страниц)."""
    url = f"{_indexer_endpoint()}/blockchain/accounts/{address_raw}/transactions"
    collected: list[dict] = []
    before_lt: str | None = None
    for _page in range(MAX_PAGES):
        params: dict[str, Any] = {"limit": PAGE_LIMIT}
        if before_lt:
            params["before_lt"] = before_lt
        response = await client.get(url, params=params)
        response.raise_for_status()
        batch = response.json().get("transactions") or []
        if not batch:
            break
        collected.extend(batch)
        # Пагинация в прошлое: берём lt самой старой транзакции страницы.
        oldest = batch[-1]
        before_lt = str(oldest.get("lt")) if oldest.get("lt") else None
        if not before_lt:
            break
    return collected


def _evaluate(
    transactions: list[dict],
    *,
    seller_raw: str,
    expected_nano: int,
    code: str,
    not_before_ts: int,
    tx_hash: str | None,
) -> dict[str, Any]:
    """Разобрать список транзакций и выбрать подходящий платёж.

    Возвращает dict с ключами ok, reason, txHash, amountNano, fromAddress.
    """
    wanted_hash = (tx_hash or "").strip().lower() or None
    normalized_code = normalize_trade_code(code)

    # Кандидаты: успешные неотбитые входящие с комментарием.
    saw_comment = False
    saw_wrong_amount = False

    for tx in transactions:
        if not tx.get("success"):
            continue
        in_msg = tx.get("in_msg") or {}
        if not in_msg or in_msg.get("bounced"):
            continue

        destination = (in_msg.get("destination") or {}).get("address")
        if to_raw_address(destination) != seller_raw:
            continue

        comment = _comment_from_msg(in_msg)
        if not comment:
            continue
        saw_comment = True

        # Код заявки должен присутствовать в комментарии. Покупатель может
        # добавить к нему что угодно — ищем вхождение, а не точное равенство.
        if normalized_code and normalized_code not in normalize_trade_code(comment):
            continue

        if _tx_utime(tx) < not_before_ts:
            continue

        value_nano = _message_value_nano(in_msg)
        if value_nano < expected_nano:
            saw_wrong_amount = True
            continue

        tx_hash_found = str(tx.get("hash") or "").lower() or None
        in_hash_found = str(in_msg.get("hash") or "").lower() or None

        # Если покупатель назвал хеш — он должен совпасть с найденным.
        if wanted_hash and wanted_hash not in (tx_hash_found, in_hash_found):
            continue

        return {
            "ok": True,
            "reason": REASON_OK,
            "txHash": tx_hash_found,
            "amountNano": value_nano,
            "fromAddress": (in_msg.get("source") or {}).get("address"),
            "comment": comment,
        }

    # Ничего не нашли — объясняем почему, чтобы покупатель понял, что делать.
    if wanted_hash:
        return {
            "ok": False,
            "reason": REASON_NOT_FOUND,
            "txHash": None,
            "amountNano": None,
            "fromAddress": None,
            "comment": None,
        }
    if saw_wrong_amount:
        return {
            "ok": False,
            "reason": REASON_AMOUNT_MISMATCH,
            "txHash": None,
            "amountNano": None,
            "fromAddress": None,
            "comment": None,
        }
    if not saw_comment:
        return {
            "ok": False,
            "reason": REASON_NO_COMMENT,
            "txHash": None,
            "amountNano": None,
            "fromAddress": None,
            "comment": None,
        }
    return {
        "ok": False,
        "reason": REASON_NOT_FOUND,
        "txHash": None,
        "amountNano": None,
        "fromAddress": None,
        "comment": None,
    }


def _as_utc(value: datetime) -> datetime:
    """Привести время к aware-UTC.

    SQLite (и часть драйверов) возвращает наивные datetime. Для них
    astimezone() подставил бы ЛОКАЛЬНЫЙ пояс — и «не раньше 12:00 UTC»
    превратилось бы в другое время. Поэтому наивное считаем UTC.
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


async def verify_payment_async(
    *,
    seller_address: str,
    expected_nano: int,
    code: str,
    not_before: datetime,
    tx_hash: str | None = None,
) -> dict[str, Any]:
    """Найти и проверить платёж покупателя в блокчейне.

    seller_address — адрес продавца в любой форме (EQA…/UQB…/raw).
    expected_nano  — требуемая сумма в наноTON.
    code           — код заявки (ожидается в комментарии).
    not_before     — раньше этого времени платёж не принимаем.
    tx_hash        — необязательная подсказка от покупателя.

    Сетевые ошибки не превращаются в «не оплачено»: исключение уходит наверх,
    вызывающий код оставляет сделку в pending и предлагает повторить.
    """
    seller_raw = to_raw_address(seller_address)
    if seller_raw is None:
        raise ValueError(f"Некорректный адрес продавца: {seller_address!r}")

    not_before_ts = int(_as_utc(not_before).timestamp())
    not_before_ts -= TIME_TOLERANCE_SECONDS

    timeout = httpx.Timeout(20.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        transactions = await _fetch_transactions(client, seller_raw)

    result = _evaluate(
        transactions,
        seller_raw=seller_raw,
        expected_nano=expected_nano,
        code=code,
        not_before_ts=not_before_ts,
        tx_hash=tx_hash,
    )
    logger.info(
        "Проверка платежа по заявке %s: ok=%s reason=%s сумма=%s",
        code,
        result["ok"],
        result["reason"],
        result["amountNano"],
    )
    return result


def verify_payment_sync(
    *,
    seller_address: str,
    expected_nano: int,
    code: str,
    not_before: datetime,
    tx_hash: str | None = None,
) -> dict[str, Any]:
    """Синхронная обёртка для вызова из sync-эндпоинтов и тестов."""
    return asyncio.run(
        verify_payment_async(
            seller_address=seller_address,
            expected_nano=expected_nano,
            code=code,
            not_before=not_before,
            tx_hash=tx_hash,
        )
    )