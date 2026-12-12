"""Поллер входящих ROOT-jetton (Sprint 1.6): отдельный процесс.

Цикл: тонкий поллер поверх ton_service (getTransactions/parse_jetton_transfer)
и deposit_service (process_incoming_transfer). Работает как standalone-процесс
(systemd: deploy/root-game-deposit-poller.service), НЕ внутри gunicorn: иначе
при -w 3 было бы 3 поллера (пункт C8 аудита), а с учётом денег это критично.

ГДЕ ИСКАТЬ ПЕРЕВОДЫ (важно, TEP-74). `ton.deposit_wallet` в CMS — это адрес
ВЛАДЕЛЬЦА сейфа: его показывают игроку, на него он отправляет ROOT. Но сам
входящий `internal_transfer` (OP 0x178d4519) приходит НЕ на этот адрес, а на
jetton-кошелёк владельца у минтера ROOT. Обычный кошелёк при
`forward_ton_amount = 0` не получает вообще ничего, поэтому опрос адреса
владельца всегда давал пустую историю. Адрес jetton-кошелька вычисляет
get-метод минтера `get_wallet_address(owner)` — тем же способом, что и для
выплат (ton_service.get_jetton_wallet_address).

КУРСОР. TonCenter отдаёт историю newest-first, а `lt`/`hash` — это точка
пагинации В ПРОШЛОЕ (документация getTransactions: «use the lt and hash from
the oldest transaction as the starting point for the next request»). Раньше
курсор ставился на самую НОВУЮ транзакцию и передавался в следующий запрос —
из-за этого каждый проход возвращал тот же срез, и всё, что пришло после
первого запуска, не виделось никогда. Теперь курсор двигается только вперёд
по lt: берём свежий срез, отбрасываем всё с `lt <= cursor.last_lt`, а если
срез целиком новее курсора (всплеск переводов) — дочитываем следующие
страницы вглубь, пока не упрёмся в уже прочитанное.

poll_once:
  1. рубильник ton.deposit_enabled=false -> 0 (ничего не читаем);
  2. адрес сейфа = CMS ton.deposit_wallet (пусто -> 0, warning);
  3. jetton-кошелёк сейфа = get_wallet_address(minter, owner);
  4. курсор singleton (ton_poll_cursor) -> новые tx (lt > last_lt);
  5. tx в порядке возрастания lt: parse -> process -> сдвиг курсора;
  6. commit; в finally закрываем httpx-клиент провайдера.

run_forever: бесконечный цикл с POLL_INTERVAL_SECONDS и защитой от исключений.
"""

from __future__ import annotations

import asyncio
import logging

import httpx
from pytoniq_core import Address
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.deposit_service import (
    DEPOSIT_ENABLED_KEY,
    _read_bool_setting,
    get_deposit_wallet_address,
    process_incoming_transfer,
)
from app.mission_engine import MissionEngineError
from app.models import TonPollCursor
from app.telegram_notifications import notify_deposit_credited
from app.ton_service import _TonCenterProvider, get_jetton_wallet_address

logger = logging.getLogger(__name__)

# Интервал опроса (сек) и размер страницы getTransactions.
POLL_INTERVAL_SECONDS = 30
POLL_LIMIT = 20
# Сколько страниц дочитывать вглубь, если срез целиком новее курсора.
# Всплеск больше POLL_LIMIT * MAX_CATCH_UP_PAGES переводов между двумя
# проходами маловероятен; если случится, лишние подтянутся следующим проходом.
MAX_CATCH_UP_PAGES = 5
# Фиксированный id singleton-курсора (см. TonPollCursor).
CURSOR_ID = "ton_poll_cursor"

# Ошибки, означающие «сеть/лимит подвёл», а не «транзакция плохая».
# Такие ошибки НЕ должны сдвигать курсор: иначе депозит игрока будет
# пропущен навсегда (parse_jetton_transfer ходит в сеть за get_wallet_data,
# и при 429 транзакция не разбирается).
TRANSIENT_ERRORS: tuple[type[BaseException], ...] = (
    httpx.HTTPError,
    asyncio.TimeoutError,
    ConnectionError,
    TimeoutError,
)


def _get_or_create_cursor(session: Session) -> TonPollCursor:
    """Singleton-курсор поллинга: получить или создать (last_lt=0, hash='')."""
    cursor = session.get(TonPollCursor, CURSOR_ID)
    if cursor is None:
        cursor = TonPollCursor(id=CURSOR_ID, last_lt=0, last_hash="")
        session.add(cursor)
        session.flush()
    return cursor


async def _jetton_wallet_for_owner(provider, owner_address: str) -> str:
    """Вычислить jetton-кошелёк владельца у минтера ROOT.

    Конфигурационные проблемы (нет TON_ROOT_JETTON_MASTER, битый адрес) —
    MissionEngineError: поллер логирует и пропускает проход, но не падает.
    """
    if not settings.ton_root_jetton_master:
        raise MissionEngineError(
            503,
            "TON_ROOT_JETTON_MASTER не настроен: jetton-кошелёк сейфа неизвестен.",
        )
    try:
        minter = Address(settings.ton_root_jetton_master)
        owner = Address(owner_address)
    except Exception as error:  # noqa: BLE001 — битая конфигурация/адрес
        raise MissionEngineError(
            503, f"Не удалось разобрать адрес минтера или сейфа: {error}"
        ) from error

    wallet = await get_jetton_wallet_address(minter, owner, provider)
    return wallet.to_str(is_user_friendly=True)


async def _collect_new_transactions(
    provider, address: str, cursor: TonPollCursor
) -> list[dict]:
    """Переводы новее курсора, от старых к новым.

    TonCenter отдаёт newest-first. Первый запрос — без lt (самый свежий срез).
    Если ВЕСЬ срез новее курсора, история могла уйти дальше одного окна:
    дочитываем вглубь по lt самой старой транзакции среза (это и есть
    семантика пагинации getTransactions). Как только в срезе встретилось
    уже прочитанное — останавливаемся.
    """
    cursor_lt = int(cursor.last_lt or 0)
    collected: list[dict] = []
    lt: int | None = None
    l_hash: str | None = None

    for _page in range(MAX_CATCH_UP_PAGES):
        page = await provider.get_transactions(
            address, limit=POLL_LIMIT, lt=lt, l_hash=l_hash
        )
        if not page:
            break

        fresh = [
            tx
            for tx in page
            if tx.get("lt") is not None and int(tx["lt"]) > cursor_lt
        ]
        collected.extend(fresh)

        # Первый запуск (курсора нет) — историю не перелистываем: берём
        # только самый свежий срез, чтобы не зачислять старые переводы.
        if cursor_lt <= 0 or len(fresh) < len(page):
            break

        oldest = page[-1]
        next_lt = oldest.get("lt")
        next_hash = oldest.get("hash")
        if next_lt is None or not next_hash:
            break
        lt = int(next_lt)
        l_hash = str(next_hash)

    collected.sort(key=lambda tx: int(tx["lt"]))
    return collected


def _advance_cursor(cursor: TonPollCursor, tx: dict) -> None:
    """Сдвинуть курсор на обработанную транзакцию (только вперёд)."""
    if tx.get("lt") is None:
        return
    # TonCenter возвращает lt строкой (может превышать int64): приводим к int
    # для BigInteger; hash — к str.
    value = int(tx["lt"])
    if value < int(cursor.last_lt or 0):
        return
    cursor.last_lt = value
    if tx.get("hash"):
        cursor.last_hash = str(tx["hash"])


async def poll_once(session: Session) -> int:
    """Один проход поллинга. Возвращает число зачтённых/обработанных переводов.

    Транзакцию (commit) ведёт поллер. Ошибки конфигурации (нет deposit wallet,
    нет endpoint) — не исключение наружу, а warning + 0 (поллер не должен
    падать из-за незаполненной CMS).
    """
    # 1. Рубильник депозита (CMS ton.deposit_enabled).
    if not _read_bool_setting(session, DEPOSIT_ENABLED_KEY, False):
        return 0

    # 2. Адрес сейфа (CMS ton.deposit_wallet) — адрес ВЛАДЕЛЬЦА.
    try:
        owner_address = get_deposit_wallet_address(session)
    except MissionEngineError as error:
        logger.warning("Deposit poller: %s", error.detail)
        return 0

    # 3. Курсор (singleton) и провайдер.
    cursor = _get_or_create_cursor(session)
    if not settings.ton_api_endpoint:
        logger.warning("Deposit poller: TON_API_ENDPOINT не настроен.")
        return 0

    provider = _TonCenterProvider(settings.ton_api_endpoint)
    processed = 0
    # (player_id, amount_nano) зачисленных депозитов — для уведомлений.
    credited: list[tuple[str, int | None]] = []
    try:
        # 4. Где искать: jetton-кошелёк сейфа, а не адрес владельца.
        try:
            jetton_wallet = await _jetton_wallet_for_owner(
                provider, owner_address
            )
        except MissionEngineError as error:
            logger.warning("Deposit poller: %s", error.detail)
            return 0

        transactions = await _collect_new_transactions(
            provider, jetton_wallet, cursor
        )

        # 5. От старых к новым: зачисляем и сдвигаем курсор.
        for tx in transactions:
            try:
                parsed = await provider.parse_jetton_transfer(tx, session)
                if parsed is not None:
                    deposit = process_incoming_transfer(
                        session, parsed, expected_destination=jetton_wallet
                    )
                    processed += 1
                    # Запоминаем зачисленные депозиты: уведомление отправим
                    # ПОСЛЕ коммита, иначе сетевой вызов держал бы
                    # транзакцию с блокировкой кошелька открытой.
                    if (
                        deposit is not None
                        and deposit.status == "confirmed"
                        and deposit.player_id
                    ):
                        credited.append(
                            (deposit.player_id, parsed.get("amount_nano"))
                        )
            except TRANSIENT_ERRORS as error:
                # Сеть/лимит TonCenter подвёл — это не свойство транзакции.
                # Курсор НЕ двигаем и прерываем проход: следующая итерация
                # перечитает эту транзакцию. Иначе депозит игрока потеряется
                # навсегда (ROOT в сети есть, в игре — нет).
                logger.warning(
                    "Deposit poller: временная ошибка на tx %s, "
                    "повторю в следующем проходе: %s",
                    tx.get("hash"),
                    error,
                )
                break
            except Exception:  # noqa: BLE001 — одна tx не должна ронять проход
                # Не-сетевая ошибка (битые данные, неожиданный формат).
                # Курсор двигаем: иначе «отравленная» транзакция остановит
                # поллинг навсегда.
                logger.exception(
                    "Deposit poller: транзакция %s не обработана",
                    tx.get("hash"),
                )
            _advance_cursor(cursor, tx)
            session.flush()

        session.commit()
    finally:
        await provider.aclose()

    # Деньги уже в базе — сообщаем игрокам. Ошибка доставки не влияет на
    # зачисление: send_message гасит ошибки Bot API, а _deliver не бросает.
    for player_id, amount_nano in credited:
        try:
            notify_deposit_credited(player_id, amount_nano=amount_nano)
        except Exception as error:  # noqa: BLE001 — поллер не должен падать
            logger.warning(
                "Deposit poller: уведомление о зачислении не отправлено: %s",
                error,
            )

    return processed


async def run_forever() -> None:
    """Бесконечный цикл поллинга с паузой POLL_INTERVAL_SECONDS.

    Любое исключение итерации логируется и не останавливает процесс.
    """
    while True:
        try:
            with SessionLocal() as session:
                await poll_once(session)
        except Exception as error:  # noqa: BLE001 — поллер не должен падать
            logger.exception("Deposit poller iteration failed: %s", error)
        await asyncio.sleep(POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_forever())
