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

from fastapi import APIRouter, Depends, HTTPException, Request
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


@limiter.limit("60/minute")
@router.get("/offer/{code}")
def get_offer(request: Request, code: str):
    """Публичная карточка заявки — открывается по ссылке без входа в игру.

    Покупатель должен увидеть условия до регистрации, иначе он не поймёт,
    что от него хотят. Внутренние id и id продавца не отдаём.
    """
    offer = trade_service.get_offer_by_code(code)
    if offer is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена.")
    return offer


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