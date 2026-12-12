"""Уведомления админу о новых обращениях: привязка чата и отправка.

Проверяем без сети: Bot API подменяется заглушкой.

Что покрыто:

  * код привязки одноразовый — после использования не работает;
  * истёкший код не принимается и гасится;
  * неизвестный код не привязывает ничего;
  * деактивированный админ не привязывается;
  * отвязка забывает chat_id;
  * уведомление уходит только тем, кто подключил чат;
  * уведомление не отправляется, если не подключён никто (не ошибка);
  * сбой отправки одному админу не мешает остальным и не бросает наружу.
"""

from __future__ import annotations

import unittest
from datetime import timedelta
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import AdminUser
from app.support_service import (
    ADMIN_LINK_TTL_MINUTES,
    SupportError,
    _utcnow,
    admin_notification_chat_ids,
    create_admin_link_code,
    link_admin_chat,
    unlink_admin_chat,
)

ADMIN_ID = "admin-notify-1"
OTHER_ADMIN_ID = "admin-notify-2"
CHAT_ID = 777000111
OTHER_CHAT_ID = 777000222


class AdminLinkTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )
        with self.Session.begin() as session:
            for admin_id, username in (
                (ADMIN_ID, "owner"),
                (OTHER_ADMIN_ID, "helper"),
            ):
                session.add(
                    AdminUser(
                        id=admin_id,
                        username=username,
                        password_hash="x" * 32,
                        role="admin",
                        is_super_admin=False,
                        is_active=True,
                    )
                )

    def tearDown(self) -> None:
        self.engine.dispose()

    # ------------------------------------------------------------------
    # Код привязки
    # ------------------------------------------------------------------
    def test_code_links_chat(self) -> None:
        with self.Session.begin() as session:
            code, _ = create_admin_link_code(session, ADMIN_ID)

        with self.Session.begin() as session:
            admin = link_admin_chat(session, code=code, chat_id=CHAT_ID)

        self.assertIsNotNone(admin)
        self.assertEqual(admin.telegram_chat_id, CHAT_ID)
        # Код погашен: ссылка одноразовая.
        self.assertIsNone(admin.telegram_link_code)

    def test_code_is_single_use(self) -> None:
        with self.Session.begin() as session:
            code, _ = create_admin_link_code(session, ADMIN_ID)
        with self.Session.begin() as session:
            link_admin_chat(session, code=code, chat_id=CHAT_ID)

        with self.Session.begin() as session:
            second = link_admin_chat(session, code=code, chat_id=OTHER_CHAT_ID)

        self.assertIsNone(second)
        with self.Session.begin() as session:
            # Чат не перепривязался к другому адресу.
            self.assertEqual(
                session.get(AdminUser, ADMIN_ID).telegram_chat_id, CHAT_ID
            )

    def test_unknown_code_rejected(self) -> None:
        with self.Session.begin() as session:
            self.assertIsNone(
                link_admin_chat(session, code="nonsense", chat_id=CHAT_ID)
            )

    def test_empty_code_rejected(self) -> None:
        with self.Session.begin() as session:
            self.assertIsNone(link_admin_chat(session, code="", chat_id=CHAT_ID))

    def test_expired_code_rejected_and_cleared(self) -> None:
        with self.Session.begin() as session:
            code, _ = create_admin_link_code(session, ADMIN_ID)
            # Сдвигаем срок в прошлое.
            session.get(AdminUser, ADMIN_ID).telegram_link_expires_at = (
                _utcnow() - timedelta(minutes=1)
            )

        with self.Session.begin() as session:
            self.assertIsNone(
                link_admin_chat(session, code=code, chat_id=CHAT_ID)
            )

        with self.Session.begin() as session:
            admin = session.get(AdminUser, ADMIN_ID)
            self.assertIsNone(admin.telegram_link_code)
            self.assertIsNone(admin.telegram_chat_id)

    def test_inactive_admin_not_linked(self) -> None:
        """Выключенный админ не должен получать уведомления."""
        with self.Session.begin() as session:
            code, _ = create_admin_link_code(session, ADMIN_ID)
            session.get(AdminUser, ADMIN_ID).is_active = False

        with self.Session.begin() as session:
            self.assertIsNone(
                link_admin_chat(session, code=code, chat_id=CHAT_ID)
            )

    def test_deleted_admin_not_linked(self) -> None:
        with self.Session.begin() as session:
            code, _ = create_admin_link_code(session, ADMIN_ID)
            session.get(AdminUser, ADMIN_ID).is_deleted = True

        with self.Session.begin() as session:
            self.assertIsNone(
                link_admin_chat(session, code=code, chat_id=CHAT_ID)
            )

    def test_regenerating_code_replaces_previous(self) -> None:
        """Старая ссылка перестаёт работать после выпуска новой."""
        with self.Session.begin() as session:
            old_code, _ = create_admin_link_code(session, ADMIN_ID)
        with self.Session.begin() as session:
            new_code, _ = create_admin_link_code(session, ADMIN_ID)

        self.assertNotEqual(old_code, new_code)
        with self.Session.begin() as session:
            self.assertIsNone(
                link_admin_chat(session, code=old_code, chat_id=CHAT_ID)
            )
        with self.Session.begin() as session:
            self.assertIsNotNone(
                link_admin_chat(session, code=new_code, chat_id=CHAT_ID)
            )

    def test_ttl_is_positive_and_bounded(self) -> None:
        """Срок жизни кода: не мгновенный и не «навсегда»."""
        self.assertGreaterEqual(ADMIN_LINK_TTL_MINUTES, 5)
        self.assertLessEqual(ADMIN_LINK_TTL_MINUTES, 60)

    def test_create_code_for_missing_admin(self) -> None:
        with self.assertRaises(SupportError) as ctx:
            with self.Session.begin() as session:
                create_admin_link_code(session, "no-such-admin")
        self.assertEqual(ctx.exception.code, "admin_not_found")

    # ------------------------------------------------------------------
    # Отвязка
    # ------------------------------------------------------------------
    def test_unlink_forgets_chat(self) -> None:
        with self.Session.begin() as session:
            code, _ = create_admin_link_code(session, ADMIN_ID)
        with self.Session.begin() as session:
            link_admin_chat(session, code=code, chat_id=CHAT_ID)

        with self.Session.begin() as session:
            self.assertTrue(unlink_admin_chat(session, ADMIN_ID))

        with self.Session.begin() as session:
            self.assertIsNone(
                session.get(AdminUser, ADMIN_ID).telegram_chat_id
            )

    def test_unlink_without_link_returns_false(self) -> None:
        with self.Session.begin() as session:
            self.assertFalse(unlink_admin_chat(session, ADMIN_ID))

    # ------------------------------------------------------------------
    # Кому слать
    # ------------------------------------------------------------------
    def test_chat_ids_only_linked_active_admins(self) -> None:
        with self.Session.begin() as session:
            code, _ = create_admin_link_code(session, ADMIN_ID)
        with self.Session.begin() as session:
            link_admin_chat(session, code=code, chat_id=CHAT_ID)

        with self.Session.begin() as session:
            self.assertEqual(admin_notification_chat_ids(session), [CHAT_ID])

        # Выключили админа — чат больше не получает уведомлений.
        with self.Session.begin() as session:
            session.get(AdminUser, ADMIN_ID).is_active = False
        with self.Session.begin() as session:
            self.assertEqual(admin_notification_chat_ids(session), [])

    def test_no_linked_admins_returns_empty(self) -> None:
        with self.Session.begin() as session:
            self.assertEqual(admin_notification_chat_ids(session), [])


class NotifyAdminsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )
        with self.Session.begin() as session:
            session.add(
                AdminUser(
                    id=ADMIN_ID,
                    username="owner",
                    password_hash="x" * 32,
                    role="admin",
                    is_super_admin=True,
                    is_active=True,
                    telegram_chat_id=CHAT_ID,
                )
            )

        from app import telegram_notifications

        self.notifications = telegram_notifications
        self._session_patch = patch.object(
            telegram_notifications, "SessionLocal", self.Session
        )
        self._session_patch.start()

        self.sent: list[dict] = []
        self._send_patch = patch.object(
            telegram_notifications, "send_message", self._fake_send
        )
        self._send_patch.start()

    def tearDown(self) -> None:
        self._send_patch.stop()
        self._session_patch.stop()
        self.engine.dispose()

    def _fake_send(self, chat_id, body, **kwargs):
        self.sent.append({"chat_id": chat_id, "body": body})

    def _notify(self) -> int:
        return self.notifications.notify_admins_new_ticket(
            number="ABC123",
            category_title="Оплата и пополнение",
            player_name="Роман",
            body="Не пришло пополнение",
        )

    def test_notification_sent_to_linked_admin(self) -> None:
        delivered = self._notify()

        self.assertEqual(delivered, 1)
        self.assertEqual(self.sent[0]["chat_id"], CHAT_ID)
        body = self.sent[0]["body"]
        self.assertIn("ABC123", body)
        self.assertIn("Роман", body)
        self.assertIn("Не пришло пополнение", body)

    def test_no_linked_admins_is_not_an_error(self) -> None:
        """Никто не подключил уведомления — это норма, а не сбой."""
        with self.Session.begin() as session:
            session.get(AdminUser, ADMIN_ID).telegram_chat_id = None

        self.assertEqual(self._notify(), 0)
        self.assertEqual(self.sent, [])

    def test_failure_for_one_admin_does_not_stop_others(self) -> None:
        with self.Session.begin() as session:
            session.add(
                AdminUser(
                    id=OTHER_ADMIN_ID,
                    username="helper",
                    password_hash="x" * 32,
                    role="admin",
                    is_super_admin=False,
                    is_active=True,
                    telegram_chat_id=OTHER_CHAT_ID,
                )
            )

        calls = {"count": 0}

        def flaky(chat_id, body, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("Telegram недоступен")
            self.sent.append({"chat_id": chat_id, "body": body})

        self.notifications.send_message = flaky
        delivered = self._notify()

        # Один упал, второй получил — и наружу ничего не брошено.
        self.assertEqual(delivered, 1)
        self.assertEqual(len(self.sent), 1)


if __name__ == "__main__":
    unittest.main()
