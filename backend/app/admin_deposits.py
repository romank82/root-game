"""Админ-разбор поступлений ROOT-jetton (P1-5 аудита TON-ввода).

Проблема, которую закрывает модуль: deposit_service пишет `pending` (перевод
пришёл, но отправитель не сопоставлен с игроком) и `rejected` (выключенный
депозит, ниже минимума, чужой jetton, не тот адрес). До этого модуля такие
строки не читал НИКТО: деньги лежали на сейфе, в ledger их не было, и узнать
об этом было неоткуда.

Эндпоинты:
  * GET  /api/v1/admin/deposits — список с фильтрами status/player/period;
  * POST /api/v1/admin/deposits/{id}/match — сопоставить с игроком и зачислить;
  * POST /api/v1/admin/deposits/{id}/reject — закрыть без зачисления.

Разрешения: players.read (список), players.manage (мутации) — как в
admin_withdrawals.

Гарантии денежной части:
  * сопоставить можно только `pending` (confirmed уже зачислен, rejected
    закрыт) — повторный вызов не создаст вторую проводку;
  * вторая линия идемпотентности — unique (wallet_id, reference_type,
    reference_id=tx_hash) в ledger: даже при гонке двух админов второй
    получит 409, а не второе начисление;
  * зачисление идёт по nanoROOT, дробная часть сохраняется;
  * финансовая проводка и аудит — в одной транзакции (A11).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.admin_access import require_permission
from app.admin_audit import write_admin_audit
from app.db import SessionLocal
from app.deposit_service import DEPOSIT_REFERENCE_TYPE, NANO_PER_ROOT
from app.mission_engine import (
    MissionEngineError,
    _add_wallet_nano,
    _get_root_wallet_for_update,
    _new_id,
    _utcnow,
)
from app.models import (
    AdminUser,
    GamePlayer,
    JettonDeposit,
    WalletTransaction,
)

router = APIRouter(
    prefix="/api/v1/admin/deposits",
    tags=["admin-deposits"],
)

PLAYERS_READ_PERMISSION = "players.read"
PLAYERS_MANAGE_PERMISSION = "players.manage"

DEFAULT_LIMIT = 50
MAX_LIMIT = 200

# period -> период в днях (created_at >= now - N days); "all" — без ограничения.
PERIOD_DAYS: dict[str, int | None] = {"day": 1, "week": 7, "month": 30, "all": None}

# Статусы JettonDeposit (CHECK-констрейнт модели).
VALID_STATUSES = ("pending", "confirmed", "rejected")

# Статусы, которые админ может разобрать вручную. confirmed уже зачислен,
# rejected закрыт — трогать их нельзя, иначе можно начислить дважды.
ACTIONABLE_STATUS = "pending"

MAX_REASON_LENGTH = 255


class DepositMatchPayload(BaseModel):
    """POST /{deposit_id}/match: кому зачислить и почему."""

    model_config = ConfigDict(extra="forbid")

    player_id: str = Field(..., min_length=1, max_length=64)
    reason: str = Field(..., min_length=1, max_length=MAX_REASON_LENGTH)


class DepositRejectPayload(BaseModel):
    """POST /{deposit_id}/reject: обязательная причина."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=1, max_length=MAX_REASON_LENGTH)


# Человекочитаемые причины: админ должен понять, что делать, а не читать
# машинный код. Неизвестный код показываем как есть — это диагностика.
REASON_LABELS: dict[str, str] = {
    "no_memo_or_linked_wallet": (
        "Не опознан плательщик: нет memo-кода в комментарии, а кошелёк "
        "отправителя не привязан ни к одному игроку. Сопоставьте вручную."
    ),
    "below_minimum": "Сумма меньше минимальной суммы пополнения.",
    "wrong_jetton": "Пришёл не ROOT, а другой жетон.",
    "wrong_destination": "Перевод пришёл не на адрес приёма.",
    "disabled": "Пополнение было выключено в момент перевода.",
    "deposit_wallet_not_configured": (
        "Адрес приёма не был настроен в момент перевода."
    ),
}


def _deposit_reason(deposit: JettonDeposit) -> str | None:
    """Причина отказа, записанная deposit_service в raw_payload["reason"].

    Отдельной колонки в модели нет (append-only схема не менялась), поэтому
    причина лежит в сыром JSON. Отдаём только её, не весь raw_payload:
    там транзакция из сети, админу она не нужна.
    """
    payload = deposit.raw_payload
    if not isinstance(payload, dict):
        return None
    reason = payload.get("reason")
    if not isinstance(reason, str):
        return None
    return REASON_LABELS.get(reason, reason)


def _serialize_deposit(
    deposit: JettonDeposit, nickname: str | None = None
) -> dict[str, Any]:
    """JettonDeposit -> JSON для админки (без raw_payload)."""
    return {
        "id": deposit.id,
        "txHash": deposit.tx_hash,
        "lt": deposit.lt,
        "queryId": deposit.query_id,
        "fromAddress": deposit.from_address,
        "toAddress": deposit.to_address,
        "jettonMaster": deposit.jetton_master,
        "amountNano": deposit.amount_nano,
        "amountRoot": deposit.amount_nano / NANO_PER_ROOT,
        "playerId": deposit.player_id,
        # Ник читаемее id: по playerId игрока в интерфейсе не найти.
        "playerNickname": nickname,
        "status": deposit.status,
        # Причина из raw_payload: почему перевод не зачислен автоматически.
        "reason": _deposit_reason(deposit),
        "createdAt": (
            deposit.created_at.isoformat() if deposit.created_at else None
        ),
        "confirmedAt": (
            deposit.confirmed_at.isoformat() if deposit.confirmed_at else None
        ),
    }


def _period_start(period: str) -> datetime | None:
    """Начало period-окна (naive UTC, как сервер хранит created_at)."""
    days = PERIOD_DAYS.get(period)
    if days is None:
        return None
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    return now - timedelta(days=days)


def _load_deposit_for_update(session: Session, deposit_id: str) -> JettonDeposit:
    """Захватить поступление под блокировку строки (или 404)."""
    deposit = session.scalar(
        select(JettonDeposit)
        .where(JettonDeposit.id == deposit_id)
        .with_for_update()
    )
    if deposit is None:
        raise MissionEngineError(404, "Поступление не найдено.")
    return deposit


def _assert_actionable(deposit: JettonDeposit) -> None:
    """Разбирать можно только pending; иначе — 409 с понятной причиной."""
    if deposit.status == "confirmed":
        raise MissionEngineError(
            409, "Поступление уже зачислено — повторное начисление запрещено."
        )
    if deposit.status == "rejected":
        raise MissionEngineError(
            409,
            "Поступление уже отклонено. Для начисления вручную используйте "
            "корректировку баланса игрока.",
        )
    if deposit.status != ACTIONABLE_STATUS:  # pragma: no cover — CHECK в БД
        raise MissionEngineError(
            409, f"Статус {deposit.status} нельзя разобрать вручную."
        )


def _match_deposit(
    session: Session,
    *,
    deposit_id: str,
    player_id: str,
    reason: str,
    admin: AdminUser,
    request: Request | None,
) -> dict[str, Any]:
    """Сопоставить pending-поступление с игроком и зачислить ROOT.

    Работает в переданной сессии (flush, без commit): вызывающий решает,
    когда фиксировать. Финансовая проводка и аудит попадают в одну
    транзакцию — при сбое аудита откатывается и начисление (A11).
    """
    deposit = _load_deposit_for_update(session, deposit_id)
    _assert_actionable(deposit)

    player = session.get(GamePlayer, player_id)
    if player is None:
        raise MissionEngineError(404, "Игрок не найден.")

    # Вторая линия идемпотентности: если по этому tx_hash уже есть проводка
    # зачисления (например, поллер успел зачислить между выборкой и lock),
    # второе начисление недопустимо.
    existing_credit = session.scalar(
        select(WalletTransaction.id).where(
            WalletTransaction.reference_type == DEPOSIT_REFERENCE_TYPE,
            WalletTransaction.reference_id == deposit.tx_hash,
        )
    )
    if existing_credit is not None:
        raise MissionEngineError(
            409,
            "По этому переводу зачисление уже существует в ledger "
            f"({existing_credit}).",
        )

    wallet = _get_root_wallet_for_update(session, player_id)
    balance_before_nano = (
        wallet.available_balance_nano
        if wallet.available_balance_nano is not None
        else wallet.available_balance * NANO_PER_ROOT
    )

    # nanoROOT — источник истины: дробная часть сохраняется.
    _add_wallet_nano(wallet, deposit.amount_nano)

    session.add(
        WalletTransaction(
            id=_new_id("wallet-transaction"),
            wallet_id=wallet.id,
            amount=deposit.amount_nano // NANO_PER_ROOT,
            amount_nano=deposit.amount_nano,
            balance_after=wallet.available_balance,
            balance_after_nano=wallet.available_balance_nano,
            transaction_type="credit",
            reason=f"Jetton deposit {deposit.tx_hash} (manual match)",
            reference_type=DEPOSIT_REFERENCE_TYPE,
            reference_id=deposit.tx_hash,
            metadata_json={
                "fromAddress": deposit.from_address,
                "toAddress": deposit.to_address,
                "jettonMaster": deposit.jetton_master,
                "matchedByAdminId": admin.id,
                "matchReason": reason,
            },
        )
    )

    deposit.player_id = player_id
    deposit.status = "confirmed"
    deposit.confirmed_at = _utcnow()
    session.flush()

    write_admin_audit(
        session,
        actor=admin,
        action="deposit.matched",
        entity_type="jetton_deposit",
        entity_id=deposit.id,
        request=request,
        permission_code=PLAYERS_MANAGE_PERMISSION,
        before={"status": "pending", "playerId": None},
        after={
            "status": "confirmed",
            "playerId": player_id,
            "amountNano": deposit.amount_nano,
        },
        metadata={
            "txHash": deposit.tx_hash,
            "reason": reason,
            "balanceBeforeNano": balance_before_nano,
            "balanceAfterNano": wallet.available_balance_nano,
        },
    )
    session.flush()

    return _serialize_deposit(deposit, player.nickname)


def _reject_deposit(
    session: Session,
    *,
    deposit_id: str,
    reason: str,
    admin: AdminUser,
    request: Request | None,
) -> dict[str, Any]:
    """Закрыть поступление без зачисления (статус rejected + причина)."""
    deposit = _load_deposit_for_update(session, deposit_id)
    _assert_actionable(deposit)

    deposit.status = "rejected"
    # Причина хранится в raw_payload: отдельной колонки модель не имеет.
    payload = dict(deposit.raw_payload or {})
    payload["reason"] = f"admin_rejected: {reason}"
    deposit.raw_payload = payload
    session.flush()

    write_admin_audit(
        session,
        actor=admin,
        action="deposit.rejected",
        entity_type="jetton_deposit",
        entity_id=deposit.id,
        request=request,
        permission_code=PLAYERS_MANAGE_PERMISSION,
        before={"status": "pending"},
        after={"status": "rejected"},
        metadata={"txHash": deposit.tx_hash, "reason": reason},
    )
    session.flush()

    return _serialize_deposit(deposit)


@router.get("")
def list_admin_deposits(
    status: str | None = None,
    player_id: str | None = None,
    period: str = "all",
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    _admin: AdminUser = Depends(require_permission(PLAYERS_READ_PERMISSION)),
) -> dict[str, Any]:
    """Список поступлений ROOT-jetton: статус/игрок/период/пагинация.

    Без параметра status отдаёт все. Для разбора «застрявших» переводов
    админ обычно запрашивает status=pending.
    """
    if status is not None and status not in VALID_STATUSES:
        raise HTTPException(
            status_code=422,
            detail=(
                "status должен быть одним из: pending, confirmed, rejected."
            ),
        )
    if period not in PERIOD_DAYS:
        raise HTTPException(
            status_code=422,
            detail="period должен быть 'day', 'week', 'month' или 'all'.",
        )

    safe_limit = max(1, min(limit, MAX_LIMIT))
    safe_offset = max(0, offset)

    filters = []
    if status is not None:
        filters.append(JettonDeposit.status == status)
    if player_id is not None:
        filters.append(JettonDeposit.player_id == player_id)
    period_start = _period_start(period)
    if period_start is not None:
        filters.append(JettonDeposit.created_at >= period_start)

    with SessionLocal() as session:  # read-only, не begin()
        total = (
            session.scalar(
                select(func.count())
                .select_from(JettonDeposit)
                .where(*filters)
            )
            or 0
        )
        rows = list(
            session.scalars(
                select(JettonDeposit)
                .where(*filters)
                .order_by(
                    JettonDeposit.created_at.desc(),
                    JettonDeposit.id.desc(),
                )
                .offset(safe_offset)
                .limit(safe_limit)
            ).all()
        )

        # Ники одним запросом: в таблице нужен логин, а не id.
        nicknames: dict[str, str | None] = {}
        player_ids = {row.player_id for row in rows if row.player_id}
        if player_ids:
            nickname_rows = session.execute(
                select(GamePlayer.id, GamePlayer.nickname).where(
                    GamePlayer.id.in_(player_ids)
                )
            ).all()
            nicknames = {row[0]: row[1] for row in nickname_rows}

    return {
        "deposits": [
            _serialize_deposit(row, nicknames.get(row.player_id))
            for row in rows
        ],
        "total": total,
        "limit": safe_limit,
        "offset": safe_offset,
    }


@router.post("/{deposit_id}/match")
def match_admin_deposit(
    deposit_id: str,
    payload: DepositMatchPayload,
    request: Request,
    admin: AdminUser = Depends(require_permission(PLAYERS_MANAGE_PERMISSION)),
) -> dict[str, Any]:
    """Сопоставить поступление с игроком и зачислить ROOT.

    Используется, когда игрок пополнил до привязки TON-кошелька (deposit
    ушёл в pending) или прислал адрес вручную.
    """
    try:
        with SessionLocal.begin() as session:
            return _match_deposit(
                session,
                deposit_id=deposit_id,
                player_id=payload.player_id,
                reason=payload.reason,
                admin=admin,
                request=request,
            )
    except MissionEngineError as error:
        raise HTTPException(
            status_code=error.status_code, detail=error.detail
        ) from error


@router.post("/{deposit_id}/reject")
def reject_admin_deposit(
    deposit_id: str,
    payload: DepositRejectPayload,
    request: Request,
    admin: AdminUser = Depends(require_permission(PLAYERS_MANAGE_PERMISSION)),
) -> dict[str, Any]:
    """Отклонить поступление без зачисления (например, чужой перевод)."""
    try:
        with SessionLocal.begin() as session:
            return _reject_deposit(
                session,
                deposit_id=deposit_id,
                reason=payload.reason,
                admin=admin,
                request=request,
            )
    except MissionEngineError as error:
        raise HTTPException(
            status_code=error.status_code, detail=error.detail
        ) from error
