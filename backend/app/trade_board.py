"""Доска заявок: публичный список того, что продаётся.

Зачем отдельная функция, а не list_my_offers с фильтром: у доски другие
требования.

  * Только `open`. Зарезервированная заявка занята другим покупателем —
    показывать её значит приглашать на неё второго, который получит 409.
  * Нужны имя продавца и репутация одним запросом. Через list_my_offers это
    была бы N+1 выборка: на 50 заявок — 100 лишних запросов к базе.
  * Сортировка и поиск. Без них доска — просто лента.

Цена за ROOT: на доске разные лоты (100 ROOT за 2.5 TON и 10 ROOT за 0.5 TON
не сравнить напрямую), поэтому считаем TON за 1 ROOT. Сами цены не трогаем:
порядок задаёт клиент, если захочет другой.

Пагинация: limit/offset. Смещение может пропустить заявку, если между
запросами что-то появилось или закрылось — доска не обязана быть
транзакционно точной, а курсорная пагинация для неё избыточна.
"""
from __future__ import annotations

import logging
from decimal import Decimal

from sqlalchemy import Numeric, func, select

from app.admin_player_wallet import ACTIVE_SETTING_STATUS
from app.db import SessionLocal
from app.mission_engine import NANO_PER_ROOT
from app.models import GamePlayer, SystemSetting, TradeOffer, TradeStats
from app.system_settings_catalog import get_definition

logger = logging.getLogger(__name__)

TRADE_ENABLED_KEY = "trade.enabled"

# Больше 100 за раз не отдаём: доска — обзор, а не выгрузка.
MAX_LIMIT = 100
DEFAULT_LIMIT = 20

# Потолок кандидатов для поиска, когда регистронезависимость приходится
# обеспечивать в Python (SQLite без ICU). Дальше — не доска, а архив.
SEARCH_WINDOW = 500

SORT_NEWEST = "newest"
SORT_PRICE_ASC = "price_asc"
SORT_PRICE_DESC = "price_desc"
SORT_AMOUNT_DESC = "amount_desc"
VALID_SORTS = (SORT_NEWEST, SORT_PRICE_ASC, SORT_PRICE_DESC, SORT_AMOUNT_DESC)


def _read_bool_setting(session, key: str, fallback: bool) -> bool:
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


def _price_per_root(price_nano: int, amount_nano: int) -> float | None:
    """Сколько TON стоит 1 ROOT в этой заявке. None — считать нельзя.

    price_nano — наноТОN (10^9 в TON), amount_nano — наноРООТ (10^8 в ROOT).

        TON за ROOT = (price_nano / 10^9) / (amount_nano / 10^8)
                    = price_nano / (amount_nano * 10)

    Проверка: 100 ROOT за 2.5 TON → 2.5e9 / (1e10 * 10) = 0.025 — верно.
    """
    if amount_nano <= 0:
        return None
    value = Decimal(price_nano) / (Decimal(amount_nano) * Decimal(10))
    return float(round(value, 8))


def _seller_name(player: GamePlayer | None) -> str:
    """Публичное имя продавца. Внутренний id наружу не отдаём."""
    if player is None:
        return "Продавец"
    if player.display_name:
        return player.display_name
    if player.telegram_username:
        return "@" + player.telegram_username
    return "Продавец"


def _matches(player: GamePlayer | None, needle: str) -> bool:
    """Совпадение имени с поиском без учёта регистра, включая кириллицу.

    SQLite без ICU не опускает регистр не-ASCII, поэтому сравниваем в Python:
    casefold корректно работает и с «Алиса», и с «ALICE».
    """
    if player is None:
        return False
    candidate = " ".join(
        part for part in (player.display_name, player.telegram_username) if part
    )
    return needle.casefold() in candidate.casefold()


def list_board(
    *,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    sort: str = SORT_NEWEST,
    query: str | None = None,
) -> dict:
    """Открытые заявки с именем и репутацией продавца.

    Вызывается без авторизации: доска публичная. Внутренние id и адреса
    кошельков продавца наружу не отдаём — только код заявки, цену, имя.
    """
    limit = max(1, min(int(limit), MAX_LIMIT))
    offset = max(0, int(offset))
    if sort not in VALID_SORTS:
        sort = SORT_NEWEST

    search = (query or "").strip()
    if len(search) > 64:
        search = search[:64]

    with SessionLocal() as session:
        if not _read_bool_setting(session, TRADE_ENABLED_KEY, False):
            # Доска выключена вместе с торговлей: не показываем лоты,
            # которые нельзя купить.
            return {
                "enabled": False,
                "offers": [],
                "total": 0,
                "limit": limit,
                "offset": offset,
                "sort": sort,
                "query": search or None,
            }

        # Только открытые. Срок мог истечь, а таймер ещё не прошёл —
        # такую заявку тоже не показываем.
        conditions = [
            TradeOffer.status == "open",
            TradeOffer.expires_at.is_(None)
            | (TradeOffer.expires_at > func.now()),
        ]

        order = {
            SORT_NEWEST: TradeOffer.created_at.desc(),
            # Сортировка по цене за ROOT: без деления лоты разного размера
            # несравнимы. price_nano / amount_nano — то же соотношение,
            # константа 10 сокращается.
            #
            # cast в Numeric, а не в Decimal: Decimal — это тип Python, а не
            # SQLAlchemy, и .cast(Decimal) падает на попытке взять
            # comparator_factory. Numeric даёт дробное деление и в SQLite,
            # и в PostgreSQL (иначе целочисленное деление дало бы 0).
            SORT_PRICE_ASC: (
                TradeOffer.price_nano.cast(Numeric) / TradeOffer.amount_nano
            ).asc(),
            SORT_PRICE_DESC: (
                TradeOffer.price_nano.cast(Numeric) / TradeOffer.amount_nano
            ).desc(),
            SORT_AMOUNT_DESC: TradeOffer.amount_nano.desc(),
        }[sort]

        # Поиск по имени. В PostgreSQL iLIKE опускает регистр и для
        # кириллицы; в SQLite (локальные тесты) — нет. Поэтому там, где
        # база не умеет, берём окно кандидатов и фильтруем в Python.
        dialect = session.get_bind().dialect.name
        python_search = bool(search) and dialect == "sqlite"

        if search and not python_search:
            conditions.append(
                TradeOffer.seller_id.in_(
                    select(GamePlayer.id).where(
                        GamePlayer.display_name.ilike(f"%{search}%")
                        | GamePlayer.telegram_username.ilike(f"%{search}%")
                    )
                )
            )

        total = session.scalar(
            select(func.count(TradeOffer.id)).where(*conditions)
        ) or 0

        # Окно: при python-поиске берём с запасом (фильтр съест часть),
        # иначе — ровно страницу.
        fetch_limit = SEARCH_WINDOW if python_search else limit + offset

        rows = session.scalars(
            select(TradeOffer)
            .where(*conditions)
            .order_by(order)
            .limit(max(1, fetch_limit))
            .offset(0 if python_search else offset)
        ).all()

        # Имена и репутация одним заходом: без этого на 50 заявок ушло бы
        # 100 отдельных запросов.
        seller_ids = {offer.seller_id for offer in rows}
        players = (
            {
                player.id: player
                for player in session.scalars(
                    select(GamePlayer).where(GamePlayer.id.in_(seller_ids))
                ).all()
            }
            if seller_ids
            else {}
        )
        stats = (
            {
                row.player_id: row
                for row in session.scalars(
                    select(TradeStats).where(
                        TradeStats.player_id.in_(seller_ids)
                    )
                ).all()
            }
            if seller_ids
            else {}
        )

        if python_search:
            rows = [
                offer
                for offer in rows
                if _matches(players.get(offer.seller_id), search)
            ]
            total = len(rows)
            rows = rows[offset : offset + limit]

        offers = []
        for offer in rows:
            player = players.get(offer.seller_id)
            stat = stats.get(offer.seller_id)
            offers.append(
                {
                    "code": offer.code,
                    "amountNano": offer.amount_nano,
                    "amountRoot": offer.amount_nano / NANO_PER_ROOT,
                    "priceNano": offer.price_nano,
                    "priceTon": offer.price_nano / 1_000_000_000,
                    "pricePerRoot": _price_per_root(
                        offer.price_nano, offer.amount_nano
                    ),
                    "sellerName": _seller_name(player),
                    "seller": {
                        "soldCount": stat.sold_count if stat else 0,
                        "boughtCount": stat.bought_count if stat else 0,
                        "cancelledCount": (
                            stat.cancelled_count if stat else 0
                        ),
                        "disputeCount": stat.dispute_count if stat else 0,
                    },
                    "createdAt": (
                        offer.created_at.isoformat()
                        if offer.created_at is not None
                        else None
                    ),
                    "expiresAt": (
                        offer.expires_at.isoformat()
                        if offer.expires_at is not None
                        else None
                    ),
                }
            )

        return {
            "enabled": True,
            "offers": offers,
            "total": total,
            "limit": limit,
            "offset": offset,
            "sort": sort,
            "query": search or None,
        }
