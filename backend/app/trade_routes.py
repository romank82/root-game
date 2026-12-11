"""HTTP-эндпоинты P2P-торговли ROOT (этап 1).

Отдельный роутер, а не функции в main.py: main.py уже 2600+ строк, и
торговля — самостоятельная область со своими правилами.

Эндпоинты:
  GET  /api/v1/trade/offer/{code}      — публичная карточка заявки (без входа)
  POST /api/v1/trade/offers            — создать заявку (продавец)
  GET  /api/v1/trade/offers/mine       — свои заявки
  POST /api/v1/trade/offer/{code}/reserve  — занять заявку (покупатель)
  POST /api/v1/trade/offer/{code}/pay      — сообщить об оплате
  POST /api/v1/trade/offer/{code}/cancel   — отменить заявку (продавец)

Проверка платежа ходит в сеть (tonapi) и может идти секунды, поэтому
эндпоинт оплаты объявлен async и вызывает блокирующую проверку через
run_in_threadpool — иначе один медленный запрос заблокировал бы воркер.
"""
from __future__ import annotations

import logging

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.mission_engine import MissionEngineError
from app.rate_limit import limiter
from app import trade_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/trade", tags=["trade"])

# Пределы, защищающие от абсурдных значений в запросе. Реальные лимиты —
# в CMS (trade.*), здесь только грубая отсечка, чтобы не считать мусор.
MAX_AMOUNT_ROOT = 10_000_000
MAX_PRICE_NANO = 10**15  # 1 000 000 TON


class CreateOfferPayload(BaseModel):
    amountNano: int = Field(gt=0, le=MAX_AMOUNT_ROOT * 100_000_000)
    priceNano: int = Field(gt=0, le=MAX_PRICE_NANO)


class PayPayload(BaseModel):
    # Хеш необязателен: платёж ищется по коду заявки в комментарии.
    txHash: str | None = Field(default=None, max_length=128)


def _http_error(error: MissionEngineError) -> HTTPException:
    return HTTPException(status_code=error.status_code, detail=error.detail)


def get_current_player_id(request: Request) -> str:
    """Игрок из cookie-сессии.

    Тонкая обёртка над одноимённой зависимостью в main.py: импорт внутри
    функции, а не на уровне модуля. На уровне модуля это дало бы цикл
    (main подключает этот роутер в конце), и при импорте роутера первым
    схема OpenAPI не строилась бы. К моменту запроса main уже загружен.
    """
    from app.main import get_current_player_id as resolve_player

    return resolve_player(request)


class LoginWidgetPayload(BaseModel):
    """Данные Telegram Login Widget как есть (id, hash, auth_date, ...).

    Поля не перечисляем поимённо: подпись считается по ВСЕМ полям, которые
    прислал виджет, и любое поле, потерянное при разборе, сломало бы hash.
    Лишние поля отбрасываются внутри verify_login_widget.
    """

    model_config = {"extra": "allow"}


@limiter.limit("10/minute")
@router.post("/auth/telegram-widget")
def login_with_telegram_widget(
    request: Request,
    response: Response,
    payload: LoginWidgetPayload,
):
    """Войти через Telegram Login Widget и получить cookie сессии.

    Нужен покупателю: он открыл ссылку на заявку в браузере, аккаунта в игре
    у него может не быть. Виджет создаёт/находит профиль и выдаёт ту же
    cookie, что и Mini App, — дальше ROOT есть куда зачислить.
    """
    from app.config import settings
    from app.telegram_auth import (
        TelegramAuthError,
        create_session_token,
        verify_login_widget,
    )

    try:
        telegram_user = verify_login_widget(
            payload.model_dump(exclude_none=True),
            bot_token=settings.telegram_bot_token,
            max_age_seconds=settings.telegram_initdata_max_age_seconds,
        )
    except TelegramAuthError as error:
        raise HTTPException(
            status_code=error.status_code, detail=error.detail
        ) from error

    # Ленивый импорт: main подключает этот роутер в конце, а на уровне
    # модуля это дало бы цикл (см. get_current_player_id ниже).
    from app.main import _upsert_telegram_player

    player = _upsert_telegram_player(
        telegram_id=telegram_user.telegram_id,
        first_name=telegram_user.first_name,
        last_name=telegram_user.last_name,
        username=telegram_user.username,
        photo_url=telegram_user.photo_url,
        start_param=None,
    )

    if player.status != "active":
        raise HTTPException(
            status_code=403, detail="Игровой профиль неактивен."
        )

    session_token = create_session_token(
        player_id=player.id,
        session_secret=settings.game_session_secret,
        lifetime_seconds=settings.game_session_lifetime_seconds,
    )
    response.set_cookie(
        key="chimera_session",
        value=session_token,
        max_age=settings.game_session_lifetime_seconds,
        httponly=True,
        secure=settings.app_env == "production",
        samesite="lax",
        path="/",
    )
    return {
        "authenticated": True,
        "player": {
            "id": player.id,
            "displayName": player.display_name,
            "telegramUsername": player.telegram_username,
        },
    }


@limiter.limit("60/minute")
@router.get("/config")
def get_trade_config(request: Request):
    """Публичные параметры торговли для страницы на сайте.

    botUsername нужен виджету входа: без него кнопка «Войти через Telegram»
    не отрисуется. enabled — чтобы страница честно сказала «торговля
    выключена», а не показывала форму, которая упадёт на создании заявки.
    """
    from app.config import settings
    from app.db import SessionLocal
    from app.system_settings_catalog import get_definition
    from sqlalchemy import select

    from app.models import SystemSetting

    bot_username = (settings.telegram_bot_username or "").strip()
    enabled = False
    with SessionLocal() as session:
        setting = session.scalar(
            select(SystemSetting).where(
                SystemSetting.key == "trade.enabled",
                SystemSetting.status == "active",
            )
        )
        if setting is not None and isinstance(setting.value_json, bool):
            enabled = setting.value_json
        else:
            definition = get_definition("trade.enabled")
            if definition is not None and isinstance(
                definition.default_value, bool
            ):
                enabled = definition.default_value
        # Имя бота может лежать в CMS (telegram.bot_username) — оно
        # приоритетнее .env, потому что меняется без перезапуска.
        bot_setting = session.scalar(
            select(SystemSetting).where(
                SystemSetting.key == "telegram.bot_username",
                SystemSetting.status == "active",
            )
        )
        if bot_setting is not None and isinstance(bot_setting.value_json, str):
            candidate = bot_setting.value_json.strip().lstrip("@")
            if candidate:
                bot_username = candidate

        # Процент газа за продажу: панель продавца показывает издержки до
        # нажатия кнопки, а не после ошибки 402.
        gas_percent = 0
        gas_setting = session.scalar(
            select(SystemSetting).where(
                SystemSetting.key == "trade.gas_fee_percent",
                SystemSetting.status == "active",
            )
        )
        if gas_setting is not None and isinstance(gas_setting.value_json, int):
            gas_percent = max(0, gas_setting.value_json)
        else:
            definition = get_definition("trade.gas_fee_percent")
            if definition is not None and isinstance(
                definition.default_value, int
            ):
                gas_percent = max(0, definition.default_value)

    return {
        "enabled": enabled,
        "gasFeePercent": gas_percent,
        "botUsername": bot_username or None,
    }


def _optional_player_id(request: Request) -> str | None:
    """Игрок из cookie, если сессия валидна. Иначе None.

    Публичные страницы не должны падать с 401 из-за отсутствия входа:
    покупатель вправе посмотреть условия до регистрации. Ошибку входа
    (нет cookie, истекла, битая подпись) здесь просто игнорируем.
    """
    from app.main import get_current_player_id

    try:
        return get_current_player_id(request)
    except Exception:  # noqa: BLE001 — нет сессии это норма, не ошибка
        return None


@limiter.limit("60/minute")
@router.get("/offer/{code}")
def get_offer(request: Request, code: str):
    """Публичная карточка заявки — открывается по ссылке без входа в игру.

    Покупатель должен увидеть условия до регистрации, иначе он не поймёт,
    что от него хотят. Внутренние id и id продавца не отдаём.

    Если пришёл с валидной сессией и держит резерв — отдаём ещё и данные
    для оплаты (reservedByYou), чтобы перезагрузка не теряла экран оплаты.
    """
    offer = trade_service.get_offer_by_code(
        code, viewer_id=_optional_player_id(request)
    )
    if offer is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена.")
    return offer


@limiter.limit("60/minute")
@router.get("/board")
def get_trade_board(
    request: Request,
    limit: int = 20,
    offset: int = 0,
    sort: str = "newest",
    q: str | None = None,
):
    """Публичная доска заявок: что продаётся прямо сейчас.

    Без входа: покупатель должен увидеть рынок до регистрации, иначе непонятно,
    зачем вообще заходить. Внутренние id продавцов и адреса кошельков не
    отдаём — только код заявки, цену, имя и счётчики репутации.

    Только `open`: зарезервированную заявку показывать нельзя, второй
    покупатель получит 409 и решит, что сайт сломан.
    """
    # Импорт внутри функции: trade_board тянет модели и настройки, а
    # модульный импорт в trade_routes создал бы цикл с trade_service.
    from app.trade_board import list_board

    return list_board(limit=limit, offset=offset, sort=sort, query=q)


@limiter.limit("20/minute")
@router.post("/offers")
def create_offer(
    request: Request,
    payload: CreateOfferPayload,
    player_id: str = Depends(get_current_player_id),
):
    """Создать заявку: ROOT уходит в эскроу, игрок получает ссылку."""
    try:
        return trade_service.create_offer(
            seller_id=player_id,
            amount_nano=payload.amountNano,
            price_nano=payload.priceNano,
        )
    except MissionEngineError as error:
        raise _http_error(error) from error


@limiter.limit("60/minute")
@router.get("/offers/mine")
def list_my_offers(
    request: Request,player_id: str = Depends(get_current_player_id)):
    """Свои заявки со статусами (включая завершённые и отменённые)."""
    return {"offers": trade_service.list_my_offers(player_id)}


@limiter.limit("30/minute")
@router.post("/offer/{code}/reserve")
def reserve_offer(
    request: Request,
    code: str,
    player_id: str = Depends(get_current_player_id),
):
    """Занять заявку под оплату: адрес продавца, сумма и код комментария."""
    try:
        return trade_service.reserve_offer(code, player_id)
    except MissionEngineError as error:
        raise _http_error(error) from error


@limiter.limit("10/minute")
@router.post("/offer/{code}/pay")
async def submit_payment(
    request: Request,
    code: str,
    payload: PayPayload,
    player_id: str = Depends(get_current_player_id),
):
    """Покупатель сообщил об оплате: проверить в блокчейне и зачислить ROOT.

    Проверка синхронная и сетевая, поэтому уводим её в threadpool: иначе
    запрос к tonapi (до 20 секунд) держал бы event loop.
    """
    try:
        return await run_in_threadpool(
            trade_service.submit_payment,
            code,
            player_id,
            payload.txHash,
        )
    except MissionEngineError as error:
        raise _http_error(error) from error


@limiter.limit("30/minute")
@router.post("/offer/{code}/cancel")
def cancel_offer(
    request: Request,
    code: str,
    player_id: str = Depends(get_current_player_id),
):
    """Отменить заявку и вернуть ROOT из эскроу."""
    try:
        return trade_service.cancel_offer(code, player_id)
    except MissionEngineError as error:
        raise _http_error(error) from error