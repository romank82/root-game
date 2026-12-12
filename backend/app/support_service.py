"""Обращения игроков в поддержку: тикеты и переписка.

Устройство: у игрока не больше одного открытого тикета. Пока он открыт,
все сообщения игрока дописываются в него; админ отвечает из админки, ответ
приходит игроку в Telegram.

Почему один открытый тикет, а не много: иначе игрок создаёт десять
обращений об одном и том же, и админ разбирается с дублями. Если прошлый
тикет закрыт — новое обращение создаёт новый, история остаётся.

Почему тема выбирается кнопками: админу проще сортировать, а игроку не
надо придумывать заголовок. Свободный текст остаётся телом обращения.

Антиспам: лимит сообщений в час на игрока. Считается по уже сохранённым
SupportMessage, без отдельного счётчика.
"""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    AdminUser,
    GamePlayer,
    SUPPORT_AUTHOR_ADMIN,
    SUPPORT_AUTHOR_PLAYER,
    SUPPORT_TICKET_CLOSED,
    SUPPORT_TICKET_IN_PROGRESS,
    SUPPORT_TICKET_OPEN,
    SUPPORT_TICKET_STATUSES,
    SupportMessage,
    SupportTicket,
    TelegramBotChat,
)

logger = logging.getLogger(__name__)

# Категории обращения. Ключ хранится в БД, подпись показывается кнопкой.
SUPPORT_CATEGORIES: dict[str, str] = {
    "payment": "Оплата и пополнение",
    "withdrawal": "Вывод ROOT",
    "mission": "Миссии и награды",
    "trade": "Торговля",
    "other": "Другое",
}

# Лимиты. Разумные значения без настройки в CMS: это защита от флуда, а не
# игровое правило, которое владелец захочет менять.
MAX_BODY_LENGTH = 4_000
MAX_MESSAGES_PER_HOUR = 20
MAX_MESSAGES_PER_TICKET = 200
MAX_OPEN_TICKETS_PER_PLAYER = 1

# Срок жизни кода привязки админского чата. Пятнадцати минут хватает, чтобы
# нажать ссылку; короткий срок не даёт старой ссылке из переписки навсегда
# остаться способом подписать чужой чат на админские уведомления.
ADMIN_LINK_TTL_MINUTES = 15


class SupportError(Exception):
    """Ошибка обращения. `code` — машинный признак для бота/API."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _next_seq(session: Session, ticket_id: str) -> int:
    """Следующий порядковый номер сообщения в тикете."""
    current = session.scalar(
        select(func.max(SupportMessage.seq)).where(
            SupportMessage.ticket_id == ticket_id
        )
    )
    return int(current or 0) + 1


def normalize_body(raw: str | None) -> str:
    """Проверить и нормализовать текст обращения."""
    body = (raw or "").strip()
    if not body:
        raise SupportError("empty_body", "Сообщение пустое.")
    if len(body) > MAX_BODY_LENGTH:
        raise SupportError(
            "body_too_long",
            f"Сообщение слишком длинное (максимум {MAX_BODY_LENGTH} символов).",
        )
    return body


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    """Привести время из БД к aware-UTC.

    PostgreSQL с ``timezone=True`` возвращает aware-datetime, а SQLite —
    naive. Без нормализации сравнение с ``_utcnow()`` падает с TypeError,
    и привязка чата ломается в локальной среде, работая на проде. Такое
    расхождение хуже явной ошибки: баг виден только у одного из двух.
    """
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _new_id(prefix: str) -> str:
    from uuid import uuid4

    return f"{prefix}-{uuid4().hex}"


def normalize_category(raw: str | None) -> str:
    """Неизвестная категория -> other (не ошибка)."""
    value = (raw or "").strip()
    return value if value in SUPPORT_CATEGORIES else "other"


def _messages_last_hour(session: Session, player_id: str) -> int:
    """Сколько сообщений игрок отправил за последний час (антиспам)."""
    since = _utcnow() - timedelta(hours=1)
    return int(
        session.scalar(
            select(func.count())
            .select_from(SupportMessage)
            .join(SupportTicket, SupportTicket.id == SupportMessage.ticket_id)
            .where(
                SupportTicket.player_id == player_id,
                SupportMessage.author_type == SUPPORT_AUTHOR_PLAYER,
                SupportMessage.created_at >= since,
            )
        )
        or 0
    )


def find_open_ticket(session: Session, player_id: str) -> SupportTicket | None:
    """Открытый (не закрытый) тикет игрока."""
    return session.scalar(
        select(SupportTicket)
        .where(
            SupportTicket.player_id == player_id,
            SupportTicket.status != SUPPORT_TICKET_CLOSED,
        )
        .order_by(SupportTicket.last_message_at.desc())
        .limit(1)
    )


def get_ticket(session: Session, ticket_id: str) -> SupportTicket | None:
    return session.get(SupportTicket, ticket_id)


def ticket_messages(session: Session, ticket_id: str) -> list[SupportMessage]:
    """Переписка тикета в хронологическом порядке."""
    return list(
        session.scalars(
            select(SupportMessage)
            .where(SupportMessage.ticket_id == ticket_id)
            .order_by(SupportMessage.seq, SupportMessage.id)
        ).all()
    )


def open_ticket(
    session: Session,
    *,
    player_id: str,
    category: str,
    body: str,
) -> SupportTicket:
    """Создать обращение либо дописать сообщение в открытое.

    Возвращает тикет. Если у игрока уже есть открытый — сообщение
    добавляется в него, чтобы не плодить дубли.
    """
    text = normalize_body(body)
    if _messages_last_hour(session, player_id) >= MAX_MESSAGES_PER_HOUR:
        raise SupportError(
            "too_many_messages",
            "Слишком много сообщений. Попробуйте через час.",
            status_code=429,
        )

    existing = find_open_ticket(session, player_id)
    if existing is not None:
        add_player_message(
            session, ticket_id=existing.id, player_id=player_id, body=text
        )
        return existing

    now = _utcnow()
    ticket = SupportTicket(
        id=_new_id("support-ticket"),
        player_id=player_id,
        category=normalize_category(category),
        status=SUPPORT_TICKET_OPEN,
        last_message_at=now,
        unread_for_admin=1,
        unread_for_player=0,
    )
    session.add(ticket)
    session.flush()

    session.add(
        SupportMessage(
            id=_new_id("support-message"),
            ticket_id=ticket.id,
            seq=1,
            author_type=SUPPORT_AUTHOR_PLAYER,
            author_id=player_id,
            body=text,
        )
    )
    session.flush()
    return ticket


def add_player_message(
    session: Session,
    *,
    ticket_id: str,
    player_id: str,
    body: str,
) -> SupportMessage:
    """Дописать сообщение игрока в открытый тикет."""
    text = normalize_body(body)
    ticket = session.scalar(
        select(SupportTicket)
        .where(SupportTicket.id == ticket_id)
        .with_for_update()
    )
    if ticket is None:
        raise SupportError("ticket_not_found", "Обращение не найдено.", 404)
    if ticket.player_id != player_id:
        raise SupportError("not_your_ticket", "Это не ваше обращение.", 403)
    if ticket.status == SUPPORT_TICKET_CLOSED:
        raise SupportError(
            "ticket_closed",
            "Обращение закрыто. Начните новое: /support",
        )
    if _messages_last_hour(session, player_id) >= MAX_MESSAGES_PER_HOUR:
        raise SupportError(
            "too_many_messages",
            "Слишком много сообщений. Попробуйте через час.",
            status_code=429,
        )

    total = int(
        session.scalar(
            select(func.count())
            .select_from(SupportMessage)
            .where(SupportMessage.ticket_id == ticket_id)
        )
        or 0
    )
    if total >= MAX_MESSAGES_PER_TICKET:
        raise SupportError(
            "ticket_full",
            "Обращение слишком длинное. Дождитесь ответа или начните новое.",
        )

    message = SupportMessage(
        id=_new_id("support-message"),
        ticket_id=ticket_id,
        seq=_next_seq(session, ticket_id),
        author_type=SUPPORT_AUTHOR_PLAYER,
        author_id=player_id,
        body=text,
    )
    session.add(message)
    ticket.last_message_at = _utcnow()
    ticket.unread_for_admin += 1
    # Игрок написал — значит он видел прошлый ответ.
    ticket.unread_for_player = 0
    session.flush()
    return message


def add_admin_reply(
    session: Session,
    *,
    ticket_id: str,
    admin_id: str,
    body: str,
) -> tuple[SupportMessage, SupportTicket]:
    """Ответ админа. Возвращает сообщение и тикет.

    Доставку в Telegram выполняет вызывающий код ПОСЛЕ коммита: сетевой
    вызов не должен держать строки тикета под блокировкой.
    """
    text = normalize_body(body)
    ticket = session.scalar(
        select(SupportTicket)
        .where(SupportTicket.id == ticket_id)
        .with_for_update()
    )
    if ticket is None:
        raise SupportError("ticket_not_found", "Обращение не найдено.", 404)
    if ticket.status == SUPPORT_TICKET_CLOSED:
        raise SupportError(
            "ticket_closed", "Обращение закрыто — отвечать нельзя.", 409
        )

    message = SupportMessage(
        id=_new_id("support-message"),
        ticket_id=ticket_id,
        seq=_next_seq(session, ticket_id),
        author_type=SUPPORT_AUTHOR_ADMIN,
        author_id=admin_id,
        body=text,
    )
    session.add(message)
    ticket.last_message_at = _utcnow()
    ticket.unread_for_player += 1
    ticket.unread_for_admin = 0
    # Первый ответ переводит тикет в работу, если он ещё «открыт».
    if ticket.status == SUPPORT_TICKET_OPEN:
        ticket.status = SUPPORT_TICKET_IN_PROGRESS
    if ticket.assigned_admin_id is None:
        ticket.assigned_admin_id = admin_id
    session.flush()
    return message, ticket


def set_status(
    session: Session,
    *,
    ticket_id: str,
    status: str,
    admin_id: str,
) -> SupportTicket:
    """Сменить статус обращения."""
    if status not in SUPPORT_TICKET_STATUSES:
        raise SupportError("invalid_status", "Неизвестный статус обращения.")
    ticket = session.scalar(
        select(SupportTicket)
        .where(SupportTicket.id == ticket_id)
        .with_for_update()
    )
    if ticket is None:
        raise SupportError("ticket_not_found", "Обращение не найдено.", 404)

    ticket.status = status
    if status == SUPPORT_TICKET_CLOSED:
        ticket.closed_at = _utcnow()
    elif ticket.closed_at is not None:
        # Переоткрытие: тикет снова в работе.
        ticket.closed_at = None
    if ticket.assigned_admin_id is None:
        ticket.assigned_admin_id = admin_id
    session.flush()
    return ticket


def mark_read_by_admin(session: Session, ticket_id: str) -> None:
    ticket = session.get(SupportTicket, ticket_id)
    if ticket is not None:
        ticket.unread_for_admin = 0
        session.flush()


def mark_read_by_player(session: Session, player_id: str) -> int:
    """Игрок прочитал ответы: сбросить счётчик во всех его тикетах."""
    tickets = session.scalars(
        select(SupportTicket).where(SupportTicket.player_id == player_id)
    ).all()
    changed = 0
    for ticket in tickets:
        if ticket.unread_for_player:
            ticket.unread_for_player = 0
            changed += 1
    if changed:
        session.flush()
    return changed


def list_tickets(
    session: Session,
    *,
    status: str | None = None,
    category: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[SupportTicket]:
    """Список обращений для админки: свежие сверху."""
    query = select(SupportTicket)
    if status and status in SUPPORT_TICKET_STATUSES:
        query = query.where(SupportTicket.status == status)
    if category and category in SUPPORT_CATEGORIES:
        query = query.where(SupportTicket.category == category)
    query = query.order_by(
        SupportTicket.last_message_at.desc(), SupportTicket.id
    ).limit(limit).offset(offset)
    return list(session.scalars(query).all())


def counts_by_status(session: Session) -> dict[str, int]:
    """Сколько тикетов в каждом статусе (для бейджей в админке)."""
    rows = session.execute(
        select(SupportTicket.status, func.count())
        .select_from(SupportTicket)
        .group_by(SupportTicket.status)
    ).all()
    return {status: int(count) for status, count in rows}


def unread_total(session: Session) -> int:
    """Сколько сообщений ждут ответа админа."""
    return int(
        session.scalar(
            select(func.coalesce(func.sum(SupportTicket.unread_for_admin), 0))
        )
        or 0
    )


def create_admin_link_code(session: Session, admin_id: str) -> tuple[str, datetime]:
    """Выдать одноразовый код привязки чата. Возвращает (код, срок).

    Код кладётся в deep-link ``t.me/<bot>?start=admin_<код>``: админу не
    нужно вводить команды, достаточно нажать ссылку.
    """
    admin = session.get(AdminUser, admin_id)
    if admin is None:
        raise SupportError("admin_not_found", "Администратор не найден.", 404)

    # token_urlsafe даёт [A-Za-z0-9_-] — ровно тот алфавит, который Telegram
    # принимает в start-параметре.
    code = secrets.token_urlsafe(24)
    expires_at = _utcnow() + timedelta(minutes=ADMIN_LINK_TTL_MINUTES)
    admin.telegram_link_code = code
    admin.telegram_link_expires_at = expires_at
    session.flush()
    return code, expires_at


def link_admin_chat(session: Session, *, code: str, chat_id: int) -> AdminUser | None:
    """Привязать чат к админу по коду. None — код неизвестен или истёк.

    Код гасится при успехе: повторное нажатие той же ссылки не перепривяжет
    чат к другому аккаунту.
    """
    if not code:
        return None
    admin = session.scalar(
        select(AdminUser).where(AdminUser.telegram_link_code == code)
    )
    if admin is None:
        return None
    expires_at = _as_utc(admin.telegram_link_expires_at)
    if expires_at is not None and expires_at < _utcnow():
        # Истёкший код не принимаем, но и не оставляем мусором в базе.
        admin.telegram_link_code = None
        admin.telegram_link_expires_at = None
        session.flush()
        return None
    if not admin.is_active or admin.is_deleted:
        return None

    admin.telegram_chat_id = chat_id
    admin.telegram_link_code = None
    admin.telegram_link_expires_at = None
    session.flush()
    return admin


def unlink_admin_chat(session: Session, admin_id: str) -> bool:
    """Отключить уведомления: забыть chat_id."""
    admin = session.get(AdminUser, admin_id)
    if admin is None:
        return False
    had_chat = admin.telegram_chat_id is not None
    admin.telegram_chat_id = None
    session.flush()
    return had_chat


def admin_notification_chat_ids(session: Session) -> list[int]:
    """Чаты админов, подключивших уведомления о новых обращениях."""
    rows = session.scalars(
        select(AdminUser.telegram_chat_id).where(
            AdminUser.telegram_chat_id.is_not(None),
            AdminUser.is_active.is_(True),
            AdminUser.is_deleted.is_(False),
        )
    ).all()
    return [int(chat_id) for chat_id in rows if chat_id is not None]


def chat_for_player(session: Session, player_id: str) -> TelegramBotChat | None:
    """Чат игрока — чтобы отправить ответ админа в Telegram."""
    return session.scalar(
        select(TelegramBotChat)
        .where(TelegramBotChat.player_id == player_id)
        .order_by(TelegramBotChat.last_seen_at.desc())
        .limit(1)
    )


def player_display_name(session: Session, player_id: str) -> str | None:
    """Имя игрока для админского списка и уведомлений."""
    player = session.get(GamePlayer, player_id)
    if player is None:
        return None
    return (player.display_name or "").strip() or None
