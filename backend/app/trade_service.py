"""P2P-торговля ROOT: заявки, эскроу, проверка платежа (этап 1).

Схема (см. docs/roadmap.md, раздел «P2P-торговля ROOT»):

    open ──reserve──> reserved ──payment verified──> completed
      │                   │
      │                   └──timeout──> open (снова)
      └──cancel/expire──> cancelled / expired  (ROOT возвращается продавцу)

Деньги не проходят через сервер. Покупатель платит TON напрямую на адрес
продавца, сервер держит только ROOT в эскроу и проверяет платёж в блокчейне
(app.trade_payment). Поэтому:

  * chargeback невозможен — перевод в TON необратим;
  * продавец не может сказать «не пришло» — сервер видит транзакцию;
  * покупатель не может подделать скриншот — сервер видит транзакцию.

Эскроу — это locked_balance, а не списание: ROOT остаётся у продавца, но
недоступен ни для вывода, ни для перевода, ни для второй заявки. При отмене
или истечении возвращается тем же движением.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.admin_player_wallet import ACTIVE_SETTING_STATUS
from app.db import SessionLocal
from app.mission_engine import (
    NANO_PER_ROOT,
    MissionEngineError,
    _add_wallet_nano,
    _get_root_wallet_for_update,
    _new_id,
    _wallet_balance_nano,
)
from app.models import (
    GamePlayer,
    TonWallet,
    TradeDeal,
    TradeOffer,
    TradeStats,
    WalletTransaction,
    SystemSetting,
    TRADE_DEAL_PENDING,
    TRADE_DEAL_REJECTED,
    TRADE_DEAL_VERIFIED,
    TRADE_ESCROW_REFERENCE_TYPE,
    TRADE_OFFER_CANCELLED,
    TRADE_OFFER_COMPLETED,
    TRADE_OFFER_EXPIRED,
    TRADE_OFFER_OPEN,
    TRADE_OFFER_RESERVED,
    TRADE_PURCHASE_REFERENCE_TYPE,
    TRADE_REFUND_REFERENCE_TYPE,
    TRADE_RELEASE_REFERENCE_TYPE,
)
from app.player_restrictions_engine import get_active_restrictions
from app.telegram_notifications import notify_trade_completed
from app.system_settings_catalog import get_definition
from app.trade_codes import generate_trade_code, normalize_trade_code, trade_link
from app.trade_gas import (
    TRADE_GAS_FEE_PERCENT_KEY,
    charge_gas_for_offer,
    compute_gas_fee,
    refund_gas_for_offer,
)
from app.trade_payment import verify_payment_sync

logger = logging.getLogger(__name__)

# --- Ключи CMS -------------------------------------------------------------

TRADE_ENABLED_KEY = "trade.enabled"
TRADE_MIN_AMOUNT_KEY = "trade.min_amount_root"
TRADE_MAX_AMOUNT_KEY = "trade.max_amount_root"
TRADE_MAX_OPEN_OFFERS_KEY = "trade.max_open_offers"
TRADE_RESERVE_MINUTES_KEY = "trade.reserve_minutes"
TRADE_OFFER_TTL_HOURS_KEY = "trade.offer_ttl_hours"

# Значения по умолчанию, если настройки нет ни в БД, ни в каталоге.
DEFAULT_MIN_AMOUNT = 1
DEFAULT_MAX_AMOUNT = 100_000
DEFAULT_MAX_OPEN_OFFERS = 10
DEFAULT_RESERVE_MINUTES = 30
DEFAULT_OFFER_TTL_HOURS = 24
# Газ за продажу, если настройки нет ни в БД, ни в каталоге. 0 — без газа:
# по умолчанию не берём ничего, пока владелец не выставит процент.
DEFAULT_GAS_FEE_PERCENT = 0

# Сколько секунд даём на проверку платежа после ввода хеша.
PAYMENT_CHECK_WINDOW_SECONDS = 3600


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    """Привести время из БД к aware-UTC.

    SQLite возвращает наивные datetime, PostgreSQL — aware. Сравнивать их
    напрямую нельзя (TypeError), а считать наивное локальным — ошибка:
    тогда «резерв истёк» наступил бы не в то время. Наивное считаем UTC.
    """
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _read_int_setting(session: Session, key: str, fallback: int) -> int:
    """Активная SystemSetting -> default каталога -> fallback."""
    setting = session.scalar(
        select(SystemSetting).where(
            SystemSetting.key == key,
            SystemSetting.status == ACTIVE_SETTING_STATUS,
        )
    )
    if (
        setting is not None
        and isinstance(setting.value_json, int)
        and setting.value_json >= 0
    ):
        return setting.value_json
    definition = get_definition(key)
    if definition is not None and isinstance(definition.default_value, int):
        return definition.default_value
    return fallback


def _read_bool_setting(session: Session, key: str, fallback: bool) -> bool:
    """Активная SystemSetting с bool-значением -> default каталога -> fallback."""
    setting = session.scalar(
        select(SystemSetting).where(
            SystemSetting.key == key,
            SystemSetting.status == ACTIVE_SETTING_STATUS,
        )
    )
    if setting is not None and isinstance(setting.value_json, bool):
        return setting.value_json
    definition = get_definition(key)
    if definition is not None and isinstance(definition.default_value, bool):
        return definition.default_value
    return fallback


# --- Эскроу -----------------------------------------------------------------


def _locked_nano(wallet) -> int:
    """Текущая заморозка в наноROOT (NULL в старых строках -> из целого)."""
    nano = getattr(wallet, "locked_balance_nano", None)
    if nano is None:
        nano = wallet.locked_balance * NANO_PER_ROOT
    return nano


def _set_locked_nano(wallet, nano: int) -> None:
    """Заморозка в наноROOT + зеркало в целое поле."""
    wallet.locked_balance_nano = nano
    wallet.locked_balance = nano // NANO_PER_ROOT


def _escrow_hold(wallet, amount_nano: int) -> None:
    """Перевести amount из доступного в замороженное."""
    _add_wallet_nano(wallet, -amount_nano)
    _set_locked_nano(wallet, _locked_nano(wallet) + amount_nano)


def _escrow_release_to_seller(wallet, amount_nano: int) -> None:
    """Снять заморозку и вернуть в доступное (отмена, истечение)."""
    _set_locked_nano(wallet, _locked_nano(wallet) - amount_nano)
    _add_wallet_nano(wallet, amount_nano)


def _add_stats(session: Session, player_id: str) -> TradeStats:
    """Строка репутации игрока (создаётся при первом обращении)."""
    stats = session.get(TradeStats, player_id)
    if stats is None:
        stats = TradeStats(player_id=player_id)
        session.add(stats)
        session.flush()
    return stats


def _get_seller_address(session: Session, player_id: str) -> str | None:
    """Привязанный TON-адрес продавца (active). None — не привязан."""
    wallet = session.scalar(
        select(TonWallet).where(
            TonWallet.player_id == player_id,
            TonWallet.status == "active",
        )
    )
    return wallet.address if wallet is not None else None


# --- Сериализация -----------------------------------------------------------


def build_comment_payload(code: str) -> str:
    """BOC тела сообщения с текстовым комментарием (base64).

    Это то, что кошелёк подставит в поле «Комментарий». Формат совпадает с
    тем, что читает app.trade_payment._comment_from_body, иначе платёж не
    найдётся по коду.
    """
    from base64 import b64encode

    from pytoniq_core import begin_cell

    cell = begin_cell().store_uint(0, 32).store_string(code).end_cell()
    return b64encode(cell.to_boc()).decode("ascii")


def _iso_utc(value: datetime | None) -> str | None:
    """Время в ISO-8601 с явным UTC-смещением.

    Без смещения браузер трактует строку как локальное время (см. шапку
    модуля) — таймер резерва уезжал на разницу поясов.
    """
    if value is None:
        return None
    aware = _as_utc(value)
    return aware.isoformat() if aware is not None else None


def _serialize_offer(
    offer: TradeOffer,
    *,
    stats: TradeStats | None = None,
    gas_percent: int = 0,
) -> dict:
    """Публичное представление заявки (без внутренних id продавца)."""
    payload = {
        "code": offer.code,
        "link": trade_link(offer.code),
        "amountNano": offer.amount_nano,
        "amountRoot": offer.amount_nano / NANO_PER_ROOT,
        "priceNano": offer.price_nano,
        "priceTon": offer.price_nano / 1_000_000_000,
        "payoutAddress": offer.payout_address,
        # Сколько газа спишется за заявку — показываем до нажатия кнопки.
        "gasFeePercent": gas_percent,
        "gasFee": str(compute_gas_fee(offer.amount_nano, gas_percent)),
        "status": offer.status,
        "expiresAt": _iso_utc(offer.expires_at),
        "reservedUntil": _iso_utc(offer.reserved_until),
        "createdAt": _iso_utc(offer.created_at),
    }
    if stats is not None:
        payload["seller"] = {
            "soldCount": stats.sold_count,
            "boughtCount": stats.bought_count,
            "cancelledCount": stats.cancelled_count,
            "disputeCount": stats.dispute_count,
        }
    return payload


# --- Создание заявки --------------------------------------------------------


def _ensure_trade_allowed(session: Session, player_id: str, *, role: str) -> None:
    """Ограничения игрока (античит) обязаны блокировать и торговлю.

    Раньше P2P-торговля была единственным путём вывести ROOT в TON и
    полностью игнорировала `PlayerRestriction`: игрок с
    `transfer_restricted` / `withdrawal_restricted` выставлял ROOT на
    публичную доску и получал TON, а покупатель с `payment_restricted`
    спокойно оплачивал сделку.

      - продавец (выводит ROOT за TON) — blocked/suspended,
        transfer_restricted, withdrawal_restricted;
      - покупатель (платит TON) — blocked/suspended, payment_restricted.
    """
    active = {r.restriction_type for r in get_active_restrictions(session, player_id)}
    if active & {"blocked", "suspended"}:
        raise MissionEngineError(403, "Аккаунт ограничен администратором.")
    if role == "seller":
        if active & {"transfer_restricted", "withdrawal_restricted"}:
            raise MissionEngineError(403, "Операции с ROOT ограничены.")
    else:
        if "payment_restricted" in active:
            raise MissionEngineError(403, "Платежи ограничены.")


def create_offer(
    seller_id: str,
    amount_nano: int,
    price_nano: int,
) -> dict:
    """Выставить ROOT на продажу: заморозить и создать заявку.

    ROOT уходит в эскроу сразу. Иначе продавец выставил бы одну и ту же
    сумму десять раз, и последние покупатели остались бы ни с чем.
    """
    if amount_nano <= 0:
        raise MissionEngineError(422, "Сумма должна быть положительной.")
    if price_nano <= 0:
        raise MissionEngineError(422, "Цена должна быть положительной.")

    with SessionLocal.begin() as session:
        if not _read_bool_setting(session, TRADE_ENABLED_KEY, False):
            raise MissionEngineError(403, "Торговля ROOT сейчас выключена.")

        _ensure_trade_allowed(session, seller_id, role="seller")

        min_amount = _read_int_setting(
            session, TRADE_MIN_AMOUNT_KEY, DEFAULT_MIN_AMOUNT
        )
        max_amount = _read_int_setting(
            session, TRADE_MAX_AMOUNT_KEY, DEFAULT_MAX_AMOUNT
        )
        if amount_nano < min_amount * NANO_PER_ROOT:
            raise MissionEngineError(
                422, f"Минимум для продажи — {min_amount} ROOT."
            )
        if amount_nano > max_amount * NANO_PER_ROOT:
            raise MissionEngineError(
                422, f"Максимум для одной заявки — {max_amount} ROOT."
            )

        # Адрес, на который покупатель будет платить. Без него заявка
        # бессмысленна: проверять платёж будет негде.
        payout_address = _get_seller_address(session, seller_id)
        if not payout_address:
            raise MissionEngineError(
                409,
                "Сначала привяжите TON-кошелёк — на него придёт оплата.",
            )

        # Ограничение числа открытых заявок: иначе один игрок завалит доску.
        max_open = _read_int_setting(
            session, TRADE_MAX_OPEN_OFFERS_KEY, DEFAULT_MAX_OPEN_OFFERS
        )
        open_count = session.scalar(
            select(func.count(TradeOffer.id)).where(
                TradeOffer.seller_id == seller_id,
                TradeOffer.status.in_(
                    (TRADE_OFFER_OPEN, TRADE_OFFER_RESERVED)
                ),
            )
        ) or 0
        if open_count >= max_open:
            raise MissionEngineError(
                429, f"У вас уже {max_open} активных заявок."
            )

        wallet = _get_root_wallet_for_update(session, seller_id)
        if _wallet_balance_nano(wallet) < amount_nano:
            raise MissionEngineError(409, "Недостаточно ROOT для этой заявки.")

        ttl_hours = _read_int_setting(
            session, TRADE_OFFER_TTL_HOURS_KEY, DEFAULT_OFFER_TTL_HOURS
        )
        now = _utcnow()

        # Код генерируем до вставки и проверяем уникальность запросом:
        # коллизия почти невозможна, но падать на IntegrityError некрасиво.
        code = generate_trade_code()
        for _attempt in range(5):
            exists = session.scalar(
                select(TradeOffer.id).where(TradeOffer.code == code)
            )
            if exists is None:
                break
            code = generate_trade_code()
        else:
            raise MissionEngineError(503, "Не удалось выдать код заявки.")

        offer = TradeOffer(
            id=_new_id("trade-offer"),
            code=code,
            seller_id=seller_id,
            amount_nano=amount_nano,
            price_nano=price_nano,
            payout_address=payout_address,
            status=TRADE_OFFER_OPEN,
            expires_at=now + timedelta(hours=ttl_hours) if ttl_hours else None,
        )
        session.add(offer)

        _escrow_hold(wallet, amount_nano)
        session.add(
            WalletTransaction(
                id=_new_id("wallet-transaction"),
                wallet_id=wallet.id,
                amount=amount_nano // NANO_PER_ROOT,
                amount_nano=amount_nano,
                balance_after=wallet.available_balance,
                balance_after_nano=wallet.available_balance_nano,
                transaction_type="debit",
                reason=f"Trade escrow hold {offer.id}",
                reference_type=TRADE_ESCROW_REFERENCE_TYPE,
                reference_id=offer.id,
                metadata_json={"code": code, "priceNano": price_nano},
            )
        )

        # Газ за продажу платит продавец, списываем сразу: он должен видеть
        # издержки при создании, а не узнать о них в момент оплаты. Если
        # газа не хватит, charge_gas_for_offer бросит 402 и вся транзакция
        # откатится — эскроу не останется висеть без заявки.
        gas_percent = _read_int_setting(
            session, TRADE_GAS_FEE_PERCENT_KEY, DEFAULT_GAS_FEE_PERCENT
        )
        charge_gas_for_offer(
            session=session,
            seller_id=seller_id,
            offer_id=offer.id,
            amount_nano=amount_nano,
            percent=gas_percent,
        )
        _add_stats(session, seller_id)
        session.flush()

        return _serialize_offer(offer, gas_percent=gas_percent)


# --- Просмотр ---------------------------------------------------------------


def get_offer_by_code(code: str, viewer_id: str | None = None) -> dict | None:
    """Заявка по коду ссылки (публичное представление).

    viewer_id — кто смотрит, если удалось определить по сессии. Нужен, чтобы
    покупатель после перезагрузки страницы увидел СВОЮ резервацию с адресом
    и таймером, а не «занято кем-то». Для незалогиненного остаётся публичная
    карточка без лишних полей.
    """
    normalized = normalize_trade_code(code)
    if not normalized:
        return None
    with SessionLocal() as session:
        offer = session.scalar(
            select(TradeOffer).where(TradeOffer.code == normalized)
        )
        if offer is None:
            return None
        stats = session.get(TradeStats, offer.seller_id)
        payload = _serialize_offer(offer, stats=stats)
        # Публичное имя продавца: покупатель должен понимать, у кого берёт.
        # Внутренний player_id наружу не отдаём.
        seller = session.get(GamePlayer, offer.seller_id)
        if seller is not None:
            payload["sellerName"] = (
                seller.display_name
                or (seller.telegram_username and "@" + seller.telegram_username)
                or "Продавец"
            )
        # Держит ли резерв именно смотрящий: без этого после перезагрузки
        # страницы покупатель терял экран оплаты и не понимал, что делать.
        payload["reservedByYou"] = bool(
            viewer_id
            and offer.status == TRADE_OFFER_RESERVED
            and offer.reserved_by == viewer_id
        )
        if payload["reservedByYou"]:
            # Всё, что нужно для оплаты, без отдельного запроса reserve.
            payload["payoutAddress"] = offer.payout_address
            payload["comment"] = offer.code
            payload["priceNano"] = offer.price_nano
            payload["payload"] = build_comment_payload(offer.code)
        return payload


def list_my_offers(player_id: str) -> list[dict]:
    """Заявки игрока (все статусы, свежие сверху)."""
    with SessionLocal() as session:
        rows = session.scalars(
            select(TradeOffer)
            .where(TradeOffer.seller_id == player_id)
            .order_by(TradeOffer.created_at.desc())
            .limit(100)
        ).all()
        return [_serialize_offer(offer) for offer in rows]


# --- Резерв -----------------------------------------------------------------


def reserve_offer(code: str, buyer_id: str) -> dict:
    """Занять заявку на время оплаты.

    Без резерва два покупателя заплатят одновременно, и одному придётся
    возвращать деньги вручную. Резерв держит заявку только за одним.
    """
    normalized = normalize_trade_code(code)
    if not normalized:
        raise MissionEngineError(404, "Заявка не найдена.")

    with SessionLocal.begin() as session:
        offer = session.scalar(
            select(TradeOffer)
            .where(TradeOffer.code == normalized)
            .with_for_update()
        )
        if offer is None:
            raise MissionEngineError(404, "Заявка не найдена.")
        if offer.seller_id == buyer_id:
            raise MissionEngineError(409, "Нельзя купить собственную заявку.")

        _ensure_trade_allowed(session, buyer_id, role="buyer")

        now = _utcnow()
        reserved_until = _as_utc(offer.reserved_until)
        expires_at = _as_utc(offer.expires_at)
        if offer.status == TRADE_OFFER_RESERVED:
            if offer.reserved_by == buyer_id:
                # Своя резервация: покупатель нажал «Купить» повторно или
                # перезагрузил страницу. Возвращаем те же условия и продлеваем
                # срок — иначе он получал 409 и терял возможность оплатить.
                minutes = _read_int_setting(
                    session, TRADE_RESERVE_MINUTES_KEY, DEFAULT_RESERVE_MINUTES
                )
                offer.reserved_until = now + timedelta(minutes=minutes)
                deal = session.scalar(
                    select(TradeDeal)
                    .where(
                        TradeDeal.offer_id == offer.id,
                        TradeDeal.buyer_id == buyer_id,
                        TradeDeal.status == TRADE_DEAL_PENDING,
                    )
                    .order_by(TradeDeal.created_at.desc())
                )
                if deal is None:
                    deal = TradeDeal(
                        id=_new_id("trade-deal"),
                        offer_id=offer.id,
                        buyer_id=buyer_id,
                        status=TRADE_DEAL_PENDING,
                    )
                    session.add(deal)
                deal.expires_at = offer.reserved_until
                session.flush()
                return {
                    "dealId": deal.id,
                    "code": offer.code,
                    "amountNano": offer.amount_nano,
                    "priceNano": offer.price_nano,
                    "payoutAddress": offer.payout_address,
                    "comment": offer.code,
                    "payload": build_comment_payload(offer.code),
                    "reservedUntil": _iso_utc(offer.reserved_until),
                    "expiresAt": _iso_utc(offer.expires_at),
                }
            if reserved_until and reserved_until > now:
                raise MissionEngineError(
                    409, "Заявку уже занимает другой покупатель."
                )
            offer.status = TRADE_OFFER_OPEN
            offer.reserved_by = None
            offer.reserved_until = None
        if offer.status != TRADE_OFFER_OPEN:
            raise MissionEngineError(409, "Заявка недоступна для покупки.")
        if expires_at and expires_at <= now:
            raise MissionEngineError(409, "Срок заявки истёк.")

        minutes = _read_int_setting(
            session, TRADE_RESERVE_MINUTES_KEY, DEFAULT_RESERVE_MINUTES
        )
        offer.status = TRADE_OFFER_RESERVED
        offer.reserved_by = buyer_id
        offer.reserved_until = now + timedelta(minutes=minutes)

        # Сделка-попытка: в ней появится хеш платежа и результат проверки.
        deal = TradeDeal(
            id=_new_id("trade-deal"),
            offer_id=offer.id,
            buyer_id=buyer_id,
            status=TRADE_DEAL_PENDING,
            expires_at=offer.reserved_until,
        )
        session.add(deal)
        session.flush()

        return {
            "dealId": deal.id,
            "code": offer.code,
            "amountNano": offer.amount_nano,
            "priceNano": offer.price_nano,
            "payoutAddress": offer.payout_address,
            "comment": offer.code,
            # Готовое тело сообщения для TON Connect: кошелёк подставит
            # адрес, сумму и комментарий сам, без копирования вручную.
            "payload": build_comment_payload(offer.code),
            "reservedUntil": _iso_utc(offer.reserved_until),
            "expiresAt": _iso_utc(offer.expires_at),
        }


# --- Оплата -----------------------------------------------------------------


def submit_payment(code: str, buyer_id: str, tx_hash: str | None) -> dict:
    """Покупатель сообщил об оплате: проверить в блокчейне и завершить сделку.

    Возвращает {status: 'completed'|'pending'|'rejected', reason, deal}.
    Сетевые ошибки -> 503 и сделка остаётся pending: повтор безопасен,
    потому что хеш уникален и второе зачисление невозможно.
    """
    normalized = normalize_trade_code(code)
    if not normalized:
        raise MissionEngineError(404, "Заявка не найдена.")

    # Заполняются только при успешном завершении сделки; None означает
    # «уведомлять некого» (ранний выход, отказ, повтор платежа).
    notify_seller_id: str | None = None
    notify_amount_nano: int | None = None
    notify_price_nano: int | None = None

    with SessionLocal() as session:
        offer = session.scalar(
            select(TradeOffer).where(TradeOffer.code == normalized)
        )
        if offer is None:
            raise MissionEngineError(404, "Заявка не найдена.")
        deal = session.scalar(
            select(TradeDeal)
            .where(
                TradeDeal.offer_id == offer.id,
                TradeDeal.buyer_id == buyer_id,
                TradeDeal.status == TRADE_DEAL_PENDING,
            )
            .order_by(TradeDeal.created_at.desc())
        )
        if deal is None:
            raise MissionEngineError(
                409, "Нет активной попытки покупки. Начните заново."
            )

        _ensure_trade_allowed(session, buyer_id, role="buyer")

        seller_address = offer.payout_address
        expected_nano = offer.price_nano
        # Окно поиска платежа — от САМОЙ РАННЕЙ попытки этого покупателя по
        # этой заявке, а не от текущей. Иначе покупатель, чей резерв истёк,
        # платил, а после повторного резерва его платёж оказывался «до окна»
        # и не находился: деньги у продавца, ROOT в эскроу, разбор только
        # руками. Безопасно: платёж привязан к заявке кодом в комментарии,
        # хеш уникален, а зачисление идёт только при действующем резерве.
        earliest_deal_created = session.scalar(
            select(func.min(TradeDeal.created_at)).where(
                TradeDeal.offer_id == offer.id,
                TradeDeal.buyer_id == buyer_id,
            )
        )
        not_before = (
            _as_utc(earliest_deal_created)
            or _as_utc(deal.created_at)
            or _utcnow()
        )
        deal_id = deal.id
        offer_id = offer.id
        seller_id = offer.seller_id
        amount_nano = offer.amount_nano

    # Сеть опрашиваем ВНЕ транзакции БД: HTTP может идти секунды, а держать
    # row-lock всё это время нельзя.
    result = verify_payment_sync(
        seller_address=seller_address,
        expected_nano=expected_nano,
        code=normalized,
        not_before=not_before,
        tx_hash=tx_hash,
    )

    if not result["ok"]:
        with SessionLocal.begin() as session:
            deal = session.get(TradeDeal, deal_id)
            if deal is not None and deal.status == TRADE_DEAL_PENDING:
                deal.reject_reason = result["reason"]
                deal.verification_json = {
                    "reason": result["reason"],
                    "checkedAt": _utcnow().isoformat(),
                }
                # rejected только при явной ошибке в данных; при not_found
                # оставляем pending, чтобы покупатель мог попробовать снова.
                if result["reason"] in (
                    "amount_mismatch",
                    "wrong_destination",
                    "too_old",
                    "invalid_hash",
                ):
                    deal.status = TRADE_DEAL_REJECTED
        return {
            "status": "pending" if result["reason"] == "not_found" else "rejected",
            "reason": result["reason"],
        }

    # Платёж подтверждён — переводим ROOT и закрываем заявку одной транзакцией.
    try:
        with SessionLocal.begin() as session:
            offer = session.scalar(
                select(TradeOffer)
                .where(TradeOffer.id == offer_id)
                .with_for_update()
            )
            deal = session.scalar(
                select(TradeDeal)
                .where(TradeDeal.id == deal_id)
                .with_for_update()
            )
            if offer is None or deal is None:
                raise MissionEngineError(409, "Заявка больше недоступна.")
            if offer.status == TRADE_OFFER_COMPLETED:
                return {"status": "completed", "reason": None}

            # Начислять ROOT можно только по действующей резервации этого
            # покупателя. Иначе отменённая или чужая заявка дала бы зачисление
            # без списания у продавца (locked ушёл бы в минус) — то есть
            # эмиссию из воздуха. Проверка стоит ДО любых движений средств.
            if offer.status != TRADE_OFFER_RESERVED:
                deal.status = TRADE_DEAL_REJECTED
                deal.reject_reason = "offer_not_reserved"
                deal.verification_json = {
                    "reason": "offer_not_reserved",
                    "offerStatus": offer.status,
                    "checkedAt": _utcnow().isoformat(),
                }
                return {
                    "status": "rejected",
                    "reason": "offer_not_reserved",
                }
            if offer.reserved_by != buyer_id:
                deal.status = TRADE_DEAL_REJECTED
                deal.reject_reason = "reserved_by_other"
                deal.verification_json = {
                    "reason": "reserved_by_other",
                    "checkedAt": _utcnow().isoformat(),
                }
                return {
                    "status": "rejected",
                    "reason": "reserved_by_other",
                }

            # Уникальный индекс по tx_hash — последняя линия защиты от
            # повторного предъявления одного и того же перевода.
            duplicate = session.scalar(
                select(TradeDeal.id).where(
                    TradeDeal.tx_hash == result["txHash"],
                    TradeDeal.id != deal.id,
                )
            )
            if duplicate is not None:
                deal.status = TRADE_DEAL_REJECTED
                deal.reject_reason = "already_used"
                deal.tx_hash = result["txHash"]
                return {"status": "rejected", "reason": "already_used"}

            seller_wallet = _get_root_wallet_for_update(session, seller_id)
            buyer_wallet = _get_root_wallet_for_update(session, buyer_id)

            # Снимаем заморозку у продавца и зачисляем покупателю.
            _set_locked_nano(
                seller_wallet, _locked_nano(seller_wallet) - amount_nano
            )
            # Продавец: ROOT уже списан из доступного баланса при escrow hold
            # (create_offer), поэтому в момент продажи доступный баланс НЕ
            # меняется — ROOT уходит покупателю из замороженного.
            # Проводка релиза — след о movement'е, сумму ledger она не меняет
            # (amount = 0), иначе ROOT списывался бы дважды и сверка
            # ledger vs баланса в админке расходилась бы на всю сумму сделки.
            session.add(
                WalletTransaction(
                    id=_new_id("wallet-transaction"),
                    wallet_id=seller_wallet.id,
                    amount=0,
                    amount_nano=0,
                    balance_after=seller_wallet.available_balance,
                    balance_after_nano=seller_wallet.available_balance_nano,
                    transaction_type="debit",
                    reason=f"Trade sold {offer.id} (ROOT передан покупателю)",
                    reference_type=TRADE_RELEASE_REFERENCE_TYPE,
                    reference_id=offer.id,
                    metadata_json={
                        "code": offer.code,
                        "priceNano": offer.price_nano,
                        "txHash": result["txHash"],
                    },
                )
            )
            _add_wallet_nano(buyer_wallet, amount_nano)
            session.add(
                WalletTransaction(
                    id=_new_id("wallet-transaction"),
                    wallet_id=buyer_wallet.id,
                    amount=amount_nano // NANO_PER_ROOT,
                    amount_nano=amount_nano,
                    balance_after=buyer_wallet.available_balance,
                    balance_after_nano=buyer_wallet.available_balance_nano,
                    transaction_type="credit",
                    reason=f"Trade bought {offer.id}",
                    reference_type=TRADE_PURCHASE_REFERENCE_TYPE,
                    reference_id=offer.id,
                    metadata_json={
                        "code": offer.code,
                        "priceNano": offer.price_nano,
                        "txHash": result["txHash"],
                    },
                )
            )

            now = _utcnow()
            offer.status = TRADE_OFFER_COMPLETED
            offer.buyer_id = buyer_id
            offer.completed_at = now
            offer.reserved_by = None
            offer.reserved_until = None

            deal.status = TRADE_DEAL_VERIFIED
            deal.tx_hash = result["txHash"]
            deal.verified_amount_nano = result["amountNano"]
            deal.verified_from = result["fromAddress"]
            deal.completed_at = now
            deal.verification_json = {
                "comment": result["comment"],
                "checkedAt": now.isoformat(),
            }

            seller_stats = _add_stats(session, seller_id)
            seller_stats.sold_count += 1
            seller_stats.volume_sold_nano += amount_nano
            buyer_stats = _add_stats(session, buyer_id)
            buyer_stats.bought_count += 1

            # Данные для уведомления снимаем внутри транзакции; сама отправка
            # ниже, после коммита, чтобы сетевой вызов не держал блокировки.
            notify_seller_id = seller_id
            notify_amount_nano = amount_nano
            notify_price_nano = offer.price_nano

            session.flush()
    except IntegrityError:
        # Гонка на уникальном индексе tx_hash: этот перевод уже использован.
        logger.warning("Повторное предъявление платежа %s", result["txHash"])
        return {"status": "rejected", "reason": "already_used"}

    # Сделка закоммичена — сообщаем продавцу, что TON пришёл.
    if notify_seller_id:
        notify_trade_completed(
            notify_seller_id,
            amount_nano=notify_amount_nano,
            price_nano=notify_price_nano,
        )

    return {"status": "completed", "reason": None, "txHash": result["txHash"]}


# --- Отмена и истечение -----------------------------------------------------


def cancel_offer(code: str, seller_id: str) -> dict:
    """Отменить заявку и вернуть ROOT из эскроу."""
    normalized = normalize_trade_code(code)
    if not normalized:
        raise MissionEngineError(404, "Заявка не найдена.")

    with SessionLocal.begin() as session:
        offer = session.scalar(
            select(TradeOffer)
            .where(TradeOffer.code == normalized)
            .with_for_update()
        )
        if offer is None:
            raise MissionEngineError(404, "Заявка не найдена.")
        if offer.seller_id != seller_id:
            raise MissionEngineError(403, "Это не ваша заявка.")
        if offer.status in (TRADE_OFFER_COMPLETED, TRADE_OFFER_CANCELLED):
            raise MissionEngineError(409, "Заявка уже закрыта.")
        # Пока покупатель оплачивает, отменять нельзя: он мог уже отправить
        # TON на адрес продавца. Отмена вернула бы ROOT продавцу, а деньги
        # покупателя остались бы у него же — двойная выгода за чужой счёт.
        # Ждём истечения резерва: тогда заявка снова станет open.
        if offer.status == TRADE_OFFER_RESERVED:
            raise MissionEngineError(
                409,
                "Покупатель оплачивает заявку. Отмена станет доступна, "
                "если резерв истечёт.",
            )

        _refund_offer(session, offer, TRADE_OFFER_CANCELLED)
        stats = _add_stats(session, seller_id)
        stats.cancelled_count += 1
        session.flush()
        return _serialize_offer(offer)


def _refund_offer(session: Session, offer: TradeOffer, status: str) -> None:
    """Вернуть ROOT продавцу и закрыть заявку указанным статусом."""
    wallet = _get_root_wallet_for_update(session, offer.seller_id)
    _escrow_release_to_seller(wallet, offer.amount_nano)
    session.add(
        WalletTransaction(
            id=_new_id("wallet-transaction"),
            wallet_id=wallet.id,
            amount=offer.amount_nano // NANO_PER_ROOT,
            amount_nano=offer.amount_nano,
            balance_after=wallet.available_balance,
            balance_after_nano=wallet.available_balance_nano,
            transaction_type="credit",
            reason=f"Trade refund {offer.id}",
            reference_type=TRADE_REFUND_REFERENCE_TYPE,
            reference_id=offer.id,
            metadata_json={"code": offer.code, "status": status},
        )
    )
    # Газ возвращаем вместе с ROOT: продавец не должен платить за заявку,
    # которая не дошла до покупателя.
    refund_gas_for_offer(session, offer)

    offer.status = status
    offer.reserved_by = None
    offer.reserved_until = None


def expire_stale() -> dict:
    """Снять просроченные резервы и закрыть истёкшие заявки.

    Вызывается по расписанию (как поллер депозитов). Без этого замороженный
    ROOT висел бы вечно, если покупатель закрыл вкладку.
    """
    now = _utcnow()
    released_reserves = 0
    expired_offers = 0

    with SessionLocal.begin() as session:
        # 1. Просроченные резервы -> заявка снова open.
        stale = session.scalars(
            select(TradeOffer)
            .where(
                TradeOffer.status == TRADE_OFFER_RESERVED,
                TradeOffer.reserved_until.is_not(None),
                TradeOffer.reserved_until <= now,
            )
            .with_for_update()
        ).all()
        for offer in stale:
            offer.status = TRADE_OFFER_OPEN
            offer.reserved_by = None
            offer.reserved_until = None
            released_reserves += 1

        session.flush()

        # 2. Истёкшие открытые заявки -> возврат ROOT продавцу.
        expired = session.scalars(
            select(TradeOffer)
            .where(
                TradeOffer.status == TRADE_OFFER_OPEN,
                TradeOffer.expires_at.is_not(None),
                TradeOffer.expires_at <= now,
            )
            .with_for_update()
        ).all()
        for offer in expired:
            _refund_offer(session, offer, TRADE_OFFER_EXPIRED)
            expired_offers += 1

        # 3. Просроченные сделки -> expired.
        for deal in session.scalars(
            select(TradeDeal).where(
                TradeDeal.status == TRADE_DEAL_PENDING,
                TradeDeal.expires_at.is_not(None),
                TradeDeal.expires_at <= now,
            )
        ).all():
            deal.status = "expired"

        session.flush()

    if released_reserves or expired_offers:
        logger.info(
            "Торговля: снято резервов %s, истекло заявок %s",
            released_reserves,
            expired_offers,
        )
    return {"releasedReserves": released_reserves, "expiredOffers": expired_offers}