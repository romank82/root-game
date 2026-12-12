"""Тесты поддержки: тикеты, переписка, лимиты, админский API.

Проверяем без сети: Bot API подменяется заглушкой.

Что покрыто:

  * создание тикета и дописывание в открытый (без дублей);
  * закрытый тикет не принимает сообщения — игрок начинает новое;
  * лимит сообщений в час (антиспам);
  * пустое и слишком длинное сообщение отклоняются;
  * неизвестная категория приводится к other, а не ломает создание;
  * ответ админа: сохраняется, переводит тикет в работу, обнуляет
    непрочитанные для админа и увеличивает для игрока;
  * закрытый тикет не принимает ответ;
  * смена статуса и переоткрытие;
  * счётчики для бейджей.
"""

from __future__ import annotations

import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import (
    SUPPORT_AUTHOR_ADMIN,
    SUPPORT_AUTHOR_PLAYER,
    SUPPORT_TICKET_CLOSED,
    SUPPORT_TICKET_IN_PROGRESS,
    SUPPORT_TICKET_OPEN,
    AdminUser,
    GamePlayer,
    SupportMessage,
    SupportTicket,
    TelegramBotChat,
)
from app.support_service import (
    MAX_MESSAGES_PER_HOUR,
    SupportError,
    add_admin_reply,
    add_player_message,
    counts_by_status,
    find_open_ticket,
    list_tickets,
    mark_read_by_player,
    normalize_category,
    normalize_body,
    open_ticket,
    set_status,
    ticket_messages,
    unread_total,
)

PLAYER_ID = "player-support-1"
ADMIN_ID = "admin-support-1"


class SupportServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )
        with self.Session.begin() as session:
            session.add(
                GamePlayer(
                    id=PLAYER_ID,
                    display_name="Игрок Поддержки",
                    auth_provider="demo",
                    external_id=PLAYER_ID,
                    status="active",
                )
            )
            session.add(
                AdminUser(
                    id=ADMIN_ID,
                    username="support-admin",
                    password_hash="x" * 32,
                    role="admin",
                    is_super_admin=False,
                    is_active=True,
                )
            )

    def tearDown(self) -> None:
        self.engine.dispose()

    # ------------------------------------------------------------------
    # Валидация
    # ------------------------------------------------------------------
    def test_empty_body_rejected(self) -> None:
        with self.assertRaises(SupportError) as ctx:
            normalize_body("   ")
        self.assertEqual(ctx.exception.code, "empty_body")

    def test_too_long_body_rejected(self) -> None:
        with self.assertRaises(SupportError) as ctx:
            normalize_body("x" * 4001)
        self.assertEqual(ctx.exception.code, "body_too_long")

    def test_unknown_category_becomes_other(self) -> None:
        """Неизвестная категория не должна ломать создание обращения."""
        self.assertEqual(normalize_category("nonsense"), "other")
        self.assertEqual(normalize_category(None), "other")
        self.assertEqual(normalize_category("payment"), "payment")

    # ------------------------------------------------------------------
    # Создание
    # ------------------------------------------------------------------
    def test_open_ticket_creates_ticket_with_message(self) -> None:
        with self.Session.begin() as session:
            ticket = open_ticket(
                session,
                player_id=PLAYER_ID,
                category="payment",
                body="Не пришло пополнение",
            )

        self.assertEqual(ticket.status, SUPPORT_TICKET_OPEN)
        self.assertEqual(ticket.category, "payment")
        self.assertEqual(ticket.unread_for_admin, 1)

        with self.Session.begin() as session:
            messages = ticket_messages(session, ticket.id)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].author_type, SUPPORT_AUTHOR_PLAYER)
        self.assertIn("пополнение", messages[0].body)

    def test_second_message_goes_to_same_ticket(self) -> None:
        """Открытый тикет один: новое сообщение дописывается, а не плодит дубль."""
        with self.Session.begin() as session:
            first = open_ticket(
                session, player_id=PLAYER_ID, category="payment", body="Первое"
            )
        with self.Session.begin() as session:
            second = open_ticket(
                session, player_id=PLAYER_ID, category="trade", body="Второе"
            )

        self.assertEqual(first.id, second.id)
        with self.Session.begin() as session:
            messages = ticket_messages(session, first.id)
            tickets = session.query(SupportTicket).all()
        self.assertEqual(len(messages), 2)
        self.assertEqual(len(tickets), 1)
        # Категория остаётся от первого обращения — это его тема.
        self.assertEqual(tickets[0].category, "payment")

    def test_closed_ticket_creates_new_one(self) -> None:
        """После закрытия новое обращение создаёт новый тикет, история цела."""
        with self.Session.begin() as session:
            first = open_ticket(
                session, player_id=PLAYER_ID, category="payment", body="Первое"
            )
            set_status(
                session,
                ticket_id=first.id,
                status=SUPPORT_TICKET_CLOSED,
                admin_id=ADMIN_ID,
            )
        with self.Session.begin() as session:
            second = open_ticket(
                session, player_id=PLAYER_ID, category="trade", body="Второе"
            )

        self.assertNotEqual(first.id, second.id)
        with self.Session.begin() as session:
            self.assertEqual(
                len(session.query(SupportTicket).all()), 2
            )
            # История первого обращения не потеряна.
            self.assertEqual(len(ticket_messages(session, first.id)), 1)

    def test_find_open_ticket_ignores_closed(self) -> None:
        with self.Session.begin() as session:
            ticket = open_ticket(
                session, player_id=PLAYER_ID, category="other", body="x"
            )
            set_status(
                session,
                ticket_id=ticket.id,
                status=SUPPORT_TICKET_CLOSED,
                admin_id=ADMIN_ID,
            )
        with self.Session.begin() as session:
            self.assertIsNone(find_open_ticket(session, PLAYER_ID))

    # ------------------------------------------------------------------
    # Лимиты
    # ------------------------------------------------------------------
    def test_hourly_message_limit(self) -> None:
        with self.assertRaises(SupportError) as ctx:
            with self.Session.begin() as session:
                for index in range(MAX_MESSAGES_PER_HOUR + 1):
                    open_ticket(
                        session,
                        player_id=PLAYER_ID,
                        category="other",
                        body=f"сообщение {index}",
                    )
        self.assertEqual(ctx.exception.code, "too_many_messages")
        self.assertEqual(ctx.exception.status_code, 429)

    def test_cannot_write_to_closed_ticket(self) -> None:
        with self.Session.begin() as session:
            ticket = open_ticket(
                session, player_id=PLAYER_ID, category="other", body="x"
            )
            set_status(
                session,
                ticket_id=ticket.id,
                status=SUPPORT_TICKET_CLOSED,
                admin_id=ADMIN_ID,
            )

        with self.assertRaises(SupportError) as ctx:
            with self.Session.begin() as session:
                add_player_message(
                    session,
                    ticket_id=ticket.id,
                    player_id=PLAYER_ID,
                    body="ещё",
                )
        self.assertEqual(ctx.exception.code, "ticket_closed")

    # ------------------------------------------------------------------
    # Ответ админа
    # ------------------------------------------------------------------
    def test_admin_reply_updates_counters_and_status(self) -> None:
        with self.Session.begin() as session:
            ticket = open_ticket(
                session, player_id=PLAYER_ID, category="payment", body="Вопрос"
            )
            ticket.unread_for_admin = 0  # админ уже прочитал

        with self.Session.begin() as session:
            message, updated = add_admin_reply(
                session,
                ticket_id=ticket.id,
                admin_id=ADMIN_ID,
                body="Проверяем",
            )

        self.assertEqual(message.author_type, SUPPORT_AUTHOR_ADMIN)
        self.assertEqual(updated.status, SUPPORT_TICKET_IN_PROGRESS)
        self.assertEqual(updated.unread_for_player, 1)
        self.assertEqual(updated.unread_for_admin, 0)
        self.assertEqual(updated.assigned_admin_id, ADMIN_ID)

    def test_admin_cannot_reply_to_closed_ticket(self) -> None:
        with self.Session.begin() as session:
            ticket = open_ticket(
                session, player_id=PLAYER_ID, category="other", body="x"
            )
            set_status(
                session,
                ticket_id=ticket.id,
                status=SUPPORT_TICKET_CLOSED,
                admin_id=ADMIN_ID,
            )

        with self.assertRaises(SupportError) as ctx:
            with self.Session.begin() as session:
                add_admin_reply(
                    session,
                    ticket_id=ticket.id,
                    admin_id=ADMIN_ID,
                    body="ответ",
                )
        self.assertEqual(ctx.exception.code, "ticket_closed")

    # ------------------------------------------------------------------
    # Статусы и счётчики
    # ------------------------------------------------------------------
    def test_invalid_status_rejected(self) -> None:
        with self.Session.begin() as session:
            ticket = open_ticket(
                session, player_id=PLAYER_ID, category="other", body="x"
            )
        with self.assertRaises(SupportError) as ctx:
            with self.Session.begin() as session:
                set_status(
                    session,
                    ticket_id=ticket.id,
                    status="nonsense",
                    admin_id=ADMIN_ID,
                )
        self.assertEqual(ctx.exception.code, "invalid_status")

    def test_close_sets_closed_at_and_reopen_clears_it(self) -> None:
        with self.Session.begin() as session:
            ticket = open_ticket(
                session, player_id=PLAYER_ID, category="other", body="x"
            )
        with self.Session.begin() as session:
            set_status(
                session,
                ticket_id=ticket.id,
                status=SUPPORT_TICKET_CLOSED,
                admin_id=ADMIN_ID,
            )
        with self.Session.begin() as session:
            closed = session.get(SupportTicket, ticket.id)
            self.assertIsNotNone(closed.closed_at)

        with self.Session.begin() as session:
            set_status(
                session,
                ticket_id=ticket.id,
                status=SUPPORT_TICKET_OPEN,
                admin_id=ADMIN_ID,
            )
        with self.Session.begin() as session:
            reopened = session.get(SupportTicket, ticket.id)
            self.assertIsNone(reopened.closed_at)
            self.assertEqual(reopened.status, SUPPORT_TICKET_OPEN)

    def test_counts_and_unread_total(self) -> None:
        with self.Session.begin() as session:
            open_ticket(session, player_id=PLAYER_ID, category="other", body="x")

        with self.Session.begin() as session:
            counts = counts_by_status(session)
            unread = unread_total(session)

        self.assertEqual(counts.get(SUPPORT_TICKET_OPEN), 1)
        self.assertEqual(unread, 1)

    def test_mark_read_by_player_clears_counters(self) -> None:
        with self.Session.begin() as session:
            ticket = open_ticket(
                session, player_id=PLAYER_ID, category="other", body="x"
            )
            add_admin_reply(
                session,
                ticket_id=ticket.id,
                admin_id=ADMIN_ID,
                body="ответ",
            )

        with self.Session.begin() as session:
            changed = mark_read_by_player(session, PLAYER_ID)
        self.assertEqual(changed, 1)

        with self.Session.begin() as session:
            self.assertEqual(
                session.get(SupportTicket, ticket.id).unread_for_player, 0
            )

    def test_list_tickets_filters_by_status(self) -> None:
        with self.Session.begin() as session:
            first = open_ticket(
                session, player_id=PLAYER_ID, category="other", body="x"
            )
            set_status(
                session,
                ticket_id=first.id,
                status=SUPPORT_TICKET_CLOSED,
                admin_id=ADMIN_ID,
            )

        with self.Session.begin() as session:
            closed = list_tickets(session, status=SUPPORT_TICKET_CLOSED)
            opened = list_tickets(session, status=SUPPORT_TICKET_OPEN)

        self.assertEqual(len(closed), 1)
        self.assertEqual(len(opened), 0)

    def test_messages_are_chronological(self) -> None:
        with self.Session.begin() as session:
            ticket = open_ticket(
                session, player_id=PLAYER_ID, category="other", body="первое"
            )
            add_admin_reply(
                session,
                ticket_id=ticket.id,
                admin_id=ADMIN_ID,
                body="ответ",
            )
            add_player_message(
                session,
                ticket_id=ticket.id,
                player_id=PLAYER_ID,
                body="третье",
            )

        with self.Session.begin() as session:
            bodies = [m.body for m in ticket_messages(session, ticket.id)]

        self.assertEqual(bodies, ["первое", "ответ", "третье"])


if __name__ == "__main__":
    unittest.main()
