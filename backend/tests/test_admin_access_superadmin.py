"""Инвариант: супер-админ имеет ВСЕ права без выдачи.

Правило проекта (прямое требование владельца): супер-админ не должен
разрешать себе права поштучно — он получает любое право автоматически, без
записей в AdminUserPermission и даже если права нет в каталоге
AdminPermission.

Зачем отдельный тест: логика живёт в одной строке
(`if admin.is_super_admin: return DIRECT_EXECUTION_MODE`) внутри
`get_permission_execution_mode`. Легко «оптимизировать» её так, что
супер-админ начнёт зависеть от каталога прав — и тогда новая настройка
(например `support.manage` из миграции) окажется недоступной владельцу,
пока он не выдаст её себе руками. Именно такая ошибка уже была допущена в
инструкции по деплою, поэтому инвариант закреплён тестом.

Проверяем три утверждения:

  1. супер-админ получает DIRECT для любого кода, включая несуществующий;
  2. обычный админ без выдачи получает None (право не работает само);
  3. обычный админ с выдачей получает режим из выдачи (direct или approval).
"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import AdminPermission, AdminUser, AdminUserPermission

ADMIN_ID = "admin-perm-1"
SUPER_ID = "admin-perm-super"


class SuperAdminHasAllPermissionsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )

        # Логика доступа открывает свою сессию через SessionLocal модуля.
        from app import admin_access

        self.access = admin_access
        self._session_patch = patch.object(
            admin_access, "SessionLocal", self.Session
        )
        self._session_patch.start()

        with self.Session.begin() as session:
            session.add(
                AdminUser(
                    id=SUPER_ID,
                    username="owner",
                    password_hash="x" * 32,
                    role="super_admin",
                    is_super_admin=True,
                    is_active=True,
                )
            )
            session.add(
                AdminUser(
                    id=ADMIN_ID,
                    username="helper",
                    password_hash="x" * 32,
                    role="admin",
                    is_super_admin=False,
                    is_active=True,
                )
            )
            session.add(
                AdminPermission(
                    code="support.manage",
                    title="Поддержка игроков",
                    description="Тест",
                    category="players",
                    is_active=True,
                )
            )

    def tearDown(self) -> None:
        self._session_patch.stop()
        self.engine.dispose()

    def _mode(self, admin_id: str, code: str):
        with self.Session.begin() as session:
            admin = session.get(AdminUser, admin_id)
            return self.access.get_permission_execution_mode(admin, code)

    # ------------------------------------------------------------------
    # 1. Супер-админ: любое право без выдачи
    # ------------------------------------------------------------------
    def test_super_admin_gets_granted_permission_without_grant(self) -> None:
        """Право есть в каталоге, но не выдано — супер-админ всё равно может."""
        self.assertEqual(
            self._mode(SUPER_ID, "support.manage"),
            self.access.DIRECT_EXECUTION_MODE,
        )

    def test_super_admin_gets_permission_missing_from_catalog(self) -> None:
        """Права нет в каталоге вообще — супер-админ всё равно может.

        Именно этот случай ломается, если добавить проверку каталога в ветку
        супер-админа: новая миграция создаёт право, но пока его не выдали,
        владелец потерял бы доступ к своему же разделу.
        """
        self.assertEqual(
            self._mode(SUPER_ID, "brand.new.permission"),
            self.access.DIRECT_EXECUTION_MODE,
        )

    def test_super_admin_is_immune_to_deactivated_permission(self) -> None:
        """Выключенное в каталоге право супер-админа не блокирует."""
        with self.Session.begin() as session:
            session.get(AdminPermission, "support.manage").is_active = False

        self.assertEqual(
            self._mode(SUPER_ID, "support.manage"),
            self.access.DIRECT_EXECUTION_MODE,
        )

    def test_super_admin_is_immune_to_approval_mode_grant(self) -> None:
        """Даже выдача в режиме согласования не ограничивает супер-админа."""
        with self.Session.begin() as session:
            session.add(
                AdminUserPermission(
                    id="grant-super",
                    admin_user_id=SUPER_ID,
                    permission_code="support.manage",
                    execution_mode=self.access.APPROVAL_EXECUTION_MODE,
                    is_active=True,
                )
            )

        self.assertEqual(
            self._mode(SUPER_ID, "support.manage"),
            self.access.DIRECT_EXECUTION_MODE,
        )

    # ------------------------------------------------------------------
    # 2. Обычный админ без выдачи
    # ------------------------------------------------------------------
    def test_regular_admin_has_no_permission_without_grant(self) -> None:
        self.assertIsNone(self._mode(ADMIN_ID, "support.manage"))

    def test_regular_admin_gets_nothing_for_missing_permission(self) -> None:
        self.assertIsNone(self._mode(ADMIN_ID, "brand.new.permission"))

    # ------------------------------------------------------------------
    # 3. Обычный админ с выдачей
    # ------------------------------------------------------------------
    def test_regular_admin_direct_grant(self) -> None:
        with self.Session.begin() as session:
            session.add(
                AdminUserPermission(
                    id="grant-direct",
                    admin_user_id=ADMIN_ID,
                    permission_code="support.manage",
                    execution_mode=self.access.DIRECT_EXECUTION_MODE,
                    is_active=True,
                )
            )

        self.assertEqual(
            self._mode(ADMIN_ID, "support.manage"),
            self.access.DIRECT_EXECUTION_MODE,
        )

    def test_regular_admin_approval_grant_is_not_direct(self) -> None:
        """Выдача в режиме согласования не даёт прямых прав."""
        with self.Session.begin() as session:
            session.add(
                AdminUserPermission(
                    id="grant-approval",
                    admin_user_id=ADMIN_ID,
                    permission_code="support.manage",
                    execution_mode=self.access.APPROVAL_EXECUTION_MODE,
                    is_active=True,
                )
            )

        self.assertEqual(
            self._mode(ADMIN_ID, "support.manage"),
            self.access.APPROVAL_EXECUTION_MODE,
        )

    def test_inactive_grant_does_not_grant(self) -> None:
        with self.Session.begin() as session:
            session.add(
                AdminUserPermission(
                    id="grant-inactive",
                    admin_user_id=ADMIN_ID,
                    permission_code="support.manage",
                    execution_mode=self.access.DIRECT_EXECUTION_MODE,
                    is_active=False,
                )
            )

        self.assertIsNone(self._mode(ADMIN_ID, "support.manage"))

    def test_deactivated_catalog_permission_blocks_regular_admin(self) -> None:
        """Выключенное право не работает даже у того, кому выдано."""
        with self.Session.begin() as session:
            session.add(
                AdminUserPermission(
                    id="grant-x",
                    admin_user_id=ADMIN_ID,
                    permission_code="support.manage",
                    execution_mode=self.access.DIRECT_EXECUTION_MODE,
                    is_active=True,
                )
            )
            session.get(AdminPermission, "support.manage").is_active = False

        self.assertIsNone(self._mode(ADMIN_ID, "support.manage"))


if __name__ == "__main__":
    unittest.main()
