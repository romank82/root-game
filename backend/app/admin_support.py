"""Админский раздел «Поддержка»: обращения игроков из Telegram-бота.

Игрок пишет боту `/support`, выбирает тему кнопкой и отправляет вопрос.
Обращение попадает сюда: список, переписка, ответ.

Эндпоинты:

  * GET  /api/v1/admin/support/tickets              — список с фильтрами;
  * GET  /api/v1/admin/support/tickets/{id}         — карточка с перепиской;
  * POST /api/v1/admin/support/tickets/{id}/reply   — ответ игроку;
  * POST /api/v1/admin/support/tickets/{id}/status  — взять в работу / закрыть;
  * GET  /api/v1/admin/support/summary              — счётчики для бейджей.

Разрешение — `support.manage`. Отдельно от super-admin: обращения не деньги,
но и не всем админам нужны.

Доставка ответа в Telegram идёт ПОСЛЕ коммита: сетевой вызов не должен
держать строки тикета под блокировкой, а недоставка не должна отменять уже
сохранённый ответ — игрок увидит его в игре/чате при следующей попытке, а
админ не получит ложную ошибку.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.admin_access import require_permission
from app.admin_audit import write_admin_audit
from app.db import SessionLocal
from app.models import (
    AdminUser,
    SUPPORT_AUTHOR_ADMIN,
    SUPPORT_TICKET_CLOSED,
    SUPPORT_TICKET_STATUSES,
    SupportMessage,
    SupportTicket,
)
from app.support_service import (
    ADMIN_LINK_TTL_MINUTES,
    SUPPORT_CATEGORIES,
    SupportError,
    counts_by_status,
    create_admin_link_code,
    get_ticket,
    list_tickets,
    player_display_name,
    set_status,
    ticket_messages,
    unlink_admin_chat,
    unread_total,
)
from app.telegram_notifications import notify_support_reply

router = APIRouter(
    prefix="/api/v1/admin/support",
    tags=["admin-support"],
)

SUPPORT_MANAGE_PERMISSION = "support.manage"


def _ticket_number(ticket_id: str) -> str:
    """Короткий номер обращения — тот же, что бот показывает игроку."""
    return ticket_id.rsplit("-", 1)[-1][-6:].upper()


def _serialize_message(
    message: SupportMessage, admin_usernames: dict[str, str]
) -> dict[str, Any]:
    """Сообщение переписки.

    Для админских сообщений подставляем username: по служебному id админа
    в интерфейсе непонятно, кто отвечал.
    """
    author_name = None
    if message.author_type == SUPPORT_AUTHOR_ADMIN:
        author_name = admin_usernames.get(message.author_id)
    return {
        "id": message.id,
        "authorType": message.author_type,
        "authorId": message.author_id,
        "authorName": author_name,
        "body": message.body,
        "createdAt": (
            message.created_at.isoformat() if message.created_at else None
        ),
    }


def _serialize_ticket(
    ticket: SupportTicket,
    *,
    player_name: str | None = None,
    messages: list[SupportMessage] | None = None,
    admin_usernames: dict[str, str] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": ticket.id,
        "number": _ticket_number(ticket.id),
        "playerId": ticket.player_id,
        "playerName": player_name,
        "category": ticket.category,
        "categoryTitle": SUPPORT_CATEGORIES.get(ticket.category, "Другое"),
        "status": ticket.status,
        "lastMessageAt": (
            ticket.last_message_at.isoformat()
            if ticket.last_message_at
            else None
        ),
        "unreadForAdmin": ticket.unread_for_admin,
        "unreadForPlayer": ticket.unread_for_player,
        "assignedAdminId": ticket.assigned_admin_id,
        "closedAt": ticket.closed_at.isoformat() if ticket.closed_at else None,
        "createdAt": (
            ticket.created_at.isoformat() if ticket.created_at else None
        ),
    }
    if messages is not None:
        names = admin_usernames or {}
        payload["messages"] = [
            _serialize_message(message, names) for message in messages
        ]
    return payload


def _admin_usernames(session: Session, messages: list[SupportMessage]) -> dict[str, str]:
    """username админов, отвечавших в тикете (один запрос)."""
    ids = {
        message.author_id
        for message in messages
        if message.author_type == SUPPORT_AUTHOR_ADMIN
    }
    if not ids:
        return {}
    from sqlalchemy import select

    rows = session.scalars(
        select(AdminUser).where(AdminUser.id.in_(ids))
    ).all()
    return {admin.id: admin.username for admin in rows}


@router.get("/tickets")
def list_support_tickets(
    status: str | None = None,
    category: str | None = None,
    limit: int = 50,
    offset: int = 0,
    admin: AdminUser = Depends(require_permission(SUPPORT_MANAGE_PERMISSION)),
):
    """Список обращений, свежие сверху."""
    safe_limit = max(1, min(limit, 200))
    safe_offset = max(0, offset)
    with SessionLocal() as session:
        tickets = list_tickets(
            session,
            status=status,
            category=category,
            limit=safe_limit,
            offset=safe_offset,
        )
        names = {
            ticket.player_id: player_display_name(session, ticket.player_id)
            for ticket in tickets
        }
        return {
            "tickets": [
                _serialize_ticket(ticket, player_name=names.get(ticket.player_id))
                for ticket in tickets
            ],
            "limit": safe_limit,
            "offset": safe_offset,
        }


@router.get("/summary")
def support_summary(
    admin: AdminUser = Depends(require_permission(SUPPORT_MANAGE_PERMISSION)),
):
    """Счётчики для бейджей в навигации."""
    with SessionLocal() as session:
        return {
            "byStatus": counts_by_status(session),
            "unread": unread_total(session),
        }


@router.get("/tickets/{ticket_id}")
def get_support_ticket(
    ticket_id: str,
    admin: AdminUser = Depends(require_permission(SUPPORT_MANAGE_PERMISSION)),
):
    """Карточка обращения с перепиской. Отмечает тикет прочитанным."""
    with SessionLocal.begin() as session:
        ticket = get_ticket(session, ticket_id)
        if ticket is None:
            raise HTTPException(status_code=404, detail="Обращение не найдено.")

        messages = ticket_messages(session, ticket_id)
        names = _admin_usernames(session, messages)
        # Админ открыл тикет — непрочитанные сообщения считаются прочитанными.
        ticket.unread_for_admin = 0
        session.flush()

        return _serialize_ticket(
            ticket,
            player_name=player_display_name(session, ticket.player_id),
            messages=messages,
            admin_usernames=names,
        )


@router.get("/telegram")
def get_support_telegram_status(
    admin: AdminUser = Depends(require_permission(SUPPORT_MANAGE_PERMISSION)),
):
    """Подключены ли у текущего админа уведомления в Telegram."""
    with SessionLocal() as session:
        current = session.get(AdminUser, admin.id)
        chat_id = current.telegram_chat_id if current is not None else None
        return {
            "linked": chat_id is not None,
            # Сам chat_id наружу не отдаём: админу он не нужен, а в
            # интерфейсе бесполезен.
            "linkedAt": None,
        }


@router.post("/telegram/link")
def create_support_telegram_link(
    admin: AdminUser = Depends(require_permission(SUPPORT_MANAGE_PERMISSION)),
):
    """Выдать deep-link для привязки чата.

    Админ нажимает ссылку — Telegram открывает бота и отправляет /start
    admin_<код>, бот запоминает chat_id. Команды вводить не нужно.
    """
    from app.telegram_bot import _bot_username

    with SessionLocal.begin() as session:
        username = _bot_username(session)
        if not username:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Имя бота не настроено: задайте telegram.bot_username "
                    "в настройках."
                ),
            )
        code, expires_at = create_admin_link_code(session, admin.id)

    return {
        "link": f"https://t.me/{username}?start=admin_{code}",
        "expiresAt": expires_at.isoformat(),
        "ttlMinutes": ADMIN_LINK_TTL_MINUTES,
    }


@router.delete("/telegram")
def delete_support_telegram_link(
    request: Request,
    admin: AdminUser = Depends(require_permission(SUPPORT_MANAGE_PERMISSION)),
):
    """Отключить уведомления: забыть chat_id."""
    with SessionLocal.begin() as session:
        unlinked = unlink_admin_chat(session, admin.id)
        write_admin_audit(
            session,
            actor=admin,
            action="support.telegram_unlinked",
            entity_type="admin_user",
            entity_id=admin.id,
            request=request,
            permission_code=SUPPORT_MANAGE_PERMISSION,
            metadata={"wasLinked": unlinked},
        )
        session.flush()
    return {"linked": False}


class SupportReplyPayload(BaseModel):
    body: str = Field(min_length=1, max_length=4_000)


@router.post("/tickets/{ticket_id}/reply")
def reply_to_support_ticket(
    ticket_id: str,
    payload: SupportReplyPayload,
    request: Request,
    admin: AdminUser = Depends(require_permission(SUPPORT_MANAGE_PERMISSION)),
):
    """Ответ игроку. Сохраняется всегда; доставка в чат — best effort."""
    error: SupportError | None = None
    deliver_to: str | None = None
    deliver_body = ""
    number = _ticket_number(ticket_id)

    with SessionLocal.begin() as session:
        try:
            from app.support_service import add_admin_reply

            message, ticket = add_admin_reply(
                session,
                ticket_id=ticket_id,
                admin_id=admin.id,
                body=payload.body,
            )
        except SupportError as exc:
            error = exc
        else:
            write_admin_audit(
                session,
                actor=admin,
                action="support.replied",
                entity_type="support_ticket",
                entity_id=ticket_id,
                request=request,
                permission_code=SUPPORT_MANAGE_PERMISSION,
                metadata={
                    "messageId": message.id,
                    "bodyLength": len(message.body),
                },
            )
            deliver_to = ticket.player_id
            deliver_body = message.body
            session.flush()
            result = _serialize_ticket(ticket)

    if error is not None:
        raise HTTPException(status_code=error.status_code, detail=error.message)

    # После коммита: сеть не держит блокировки.
    delivered = False
    if deliver_to:
        delivered = notify_support_reply(
            deliver_to, ticket_number=number, body=deliver_body
        )

    result["delivered"] = delivered
    return result


class SupportStatusPayload(BaseModel):
    status: str = Field(min_length=1, max_length=32)


@router.post("/tickets/{ticket_id}/status")
def change_support_ticket_status(
    ticket_id: str,
    payload: SupportStatusPayload,
    request: Request,
    admin: AdminUser = Depends(require_permission(SUPPORT_MANAGE_PERMISSION)),
):
    """Взять в работу или закрыть обращение."""
    if payload.status not in SUPPORT_TICKET_STATUSES:
        raise HTTPException(
            status_code=422,
            detail=f"Неизвестный статус. Допустимо: {sorted(SUPPORT_TICKET_STATUSES)}",
        )

    error: SupportError | None = None
    with SessionLocal.begin() as session:
        ticket = get_ticket(session, ticket_id)
        previous = ticket.status if ticket is not None else None
        try:
            ticket = set_status(
                session,
                ticket_id=ticket_id,
                status=payload.status,
                admin_id=admin.id,
            )
        except SupportError as exc:
            error = exc
        else:
            write_admin_audit(
                session,
                actor=admin,
                action="support.status_changed",
                entity_type="support_ticket",
                entity_id=ticket_id,
                request=request,
                permission_code=SUPPORT_MANAGE_PERMISSION,
                before={"status": previous},
                after={"status": ticket.status},
            )
            session.flush()
            result = _serialize_ticket(ticket)

    if error is not None:
        raise HTTPException(status_code=error.status_code, detail=error.message)
    return result
